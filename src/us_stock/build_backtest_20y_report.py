#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
產出 20 年回測 HTML 報告（Top-Down 結論優先・優先使用 Chart.js 輕量互動圖表，無 CSV 時退回 Base64 PNG）。
讀取 outputs/backtest_20y_results.json 與 equity_curves_20y.csv（或三張 PNG），寫出 outputs/backtest_20y_report.html。
"""
import argparse
import base64
import csv
import html as _html
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "outputs")
CHARTJS_CDN = "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"


def _esc(s):
    return _html.escape(str(s)) if s is not None else ""


def img_b64(path):
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")


def fmt(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}"


def load_downsampled_curves(csv_path, step=5):
    """將 5,000+ 日淨值序列以每 step 個交易日（週頻近似）＋最後一筆降採樣，保持曲線精確且體積 < 25 KB。"""
    if not os.path.exists(csv_path):
        return None
    dates, s7, sp, nq, ew = [], [], [], [], []
    dd7, ddsp = [], []
    max7, maxsp = 0.0, 0.0
    rows = []
    with open(csv_path, encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        for row in r:
            rows.append(row)
    if not rows:
        return None
    for idx, row in enumerate(rows):
        v7 = float(row["strategy_top7"])
        vsp = float(row["sp500_synth"])
        max7 = max(max7, v7)
        maxsp = max(maxsp, vsp)
        if idx % step == 0 or idx == len(rows) - 1:
            dates.append(row["date"])
            s7.append(round(v7, 4))
            sp.append(round(vsp, 4))
            nq.append(round(float(row["nasdaq_synth"]), 4))
            ew.append(round(float(row["equal_weight"]), 4))
            dd7.append(round((v7 / max7 - 1.0) * 100.0, 2))
            ddsp.append(round((vsp / maxsp - 1.0) * 100.0, 2))
    return {"date": dates, "s7": s7, "sp": sp, "nq": nq, "ew": ew, "dd7": dd7, "ddsp": ddsp}


def main(argv=None):
    ap = argparse.ArgumentParser(description="產出 20 年回測 Top-Down HTML 報告")
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    args = ap.parse_args(argv)
    out_dir = args.out_dir

    with open(os.path.join(out_dir, "backtest_20y_results.json"), encoding="utf-8") as f:
        d = json.load(f)
    res = d["results"]
    main_m = res["20年多因子 Top7（主）"]
    sp_m = res["S&P 500 合成 (SPY/VOO) Buy&Hold"]
    nq_m = res["Nasdaq 100 合成 (QQQ/QQQM) Buy&Hold"]
    ew_m = res["動態等權重基準"]
    ctrl_m = res["20年多因子 Top6（對照）"]
    stress = d["stress_test"]
    splice = d["splice"]
    ann = d["annual_returns"]
    years = [str(y) for y in range(2007, 2027)]

    curves = load_downsampled_curves(os.path.join(out_dir, "equity_curves_20y.csv"))
    use_interactive = curves is not None

    def perf_row(name, m, hl=False):
        cls = ' class="hl"' if hl else ""
        return (f"<tr{cls}><td><b>{_esc(name)}</b></td><td>{_esc(fmt(m['cagr_pct'], '%'))}</td>"
                f"<td>{_esc(fmt(m['ann_vol_pct'], '%'))}</td><td>{_esc(fmt(m['sharpe']))}</td>"
                f"<td>{_esc(fmt(m['sortino']))}</td><td>{_esc(fmt(m['mdd_pct'], '%'))}</td>"
                f"<td>{_esc(fmt(m['calmar']))}</td><td>{_esc(fmt(m['monthly_win_rate_pct'], '%'))}</td>"
                f"<td>{_esc(fmt(m.get('annual_turnover_pct'), '%'))}</td>"
                f"<td>{_esc(fmt(m['final_value']))}x</td></tr>")

    stress_rows = ""
    for name, row in stress.items():
        s, b = row["strategy"], row["sp500_synth"]
        stress_rows += (f"<tr><td><b>{_esc(name)}</b><br><span class='sub'>{_esc(row['period'])}</span></td>"
                        f"<td>{_esc(fmt(s['period_return_pct'], '%'))}</td><td>{_esc(fmt(s['mdd_pct'], '%'))}</td>"
                        f"<td>{_esc(fmt(b['period_return_pct'], '%'))}</td><td>{_esc(fmt(b['mdd_pct'], '%'))}</td></tr>")

    ann_rows = ""
    for y in years:
        ann_rows += (f"<tr><td><b>{_esc(y)}</b></td><td>{_esc(fmt(ann['strategy_top7'].get(y), '%'))}</td>"
                     f"<td>{_esc(fmt(ann['sp500_synth'].get(y), '%'))}</td>"
                     f"<td>{_esc(fmt(ann['nasdaq_synth'].get(y), '%'))}</td></tr>")

    if use_interactive:
        chart_payload = json.dumps({
            "curves": curves,
            "years": years,
            "ann_s7": [ann["strategy_top7"].get(y) for y in years],
            "ann_sp": [ann["sp500_synth"].get(y) for y in years],
            "ann_nq": [ann["nasdaq_synth"].get(y) for y in years],
        }, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        charts_html = f"""
<h2>20 年累積淨值曲線（對數座標・支援時間區間縮放）</h2>
<div class="bt-controls">
  <button type="button" class="active" data-bt="all">全部20年</button>
  <button type="button" data-bt="2008">2008 金融海嘯</button>
  <button type="button" data-bt="2020">2020 疫情崩盤</button>
  <button type="button" data-bt="2022">2022 升息熊市</button>
  <button type="button" data-bt="5y">近5年</button>
  <button type="button" id="btZoomIn">＋ 放大</button>
  <button type="button" id="btZoomOut">－ 縮小</button>
  <button type="button" id="btReset">重置</button>
  <span id="btRangeTxt" style="margin-left:auto;font-size:12px;color:var(--muted)"></span>
</div>
<div class="card"><div class="chart-wrap" id="btEqWrap"><canvas id="btEq" role="img" aria-label="20 年累積淨值曲線"></canvas></div>
<div class="cap">起始淨值 1.0，對數座標（支援水平拖曳框選放大，雙擊重置；點擊圖例可隱藏/顯示任一基準）。</div></div>

<h2>20 年歷史回撤（水下圖）</h2>
<div class="card"><div class="chart-wrap" id="btDdWrap" style="height:260px"><canvas id="btDd" role="img" aria-label="20 年歷史回撤水下圖"></canvas></div>
<div class="cap">主策略最大回撤 {_esc(fmt(main_m['mdd_pct'], '%'))}，約為 S&amp;P 500 合成（{_esc(fmt(sp_m['mdd_pct'], '%'))}）的一半；關鍵在於空頭時期 200MA 濾網將倉位降至 50% 並轉入防禦池。</div></div>

<h2>年度報酬率對比（2007–2026）</h2>
<div class="card"><div class="chart-wrap" style="height:280px"><canvas id="btAnn" role="img" aria-label="年度報酬率對比長條圖"></canvas></div>
<div class="cap">策略在 2008（{_esc(fmt(ann['strategy_top7'].get('2008'), '%'))}）、2022（{_esc(fmt(ann['strategy_top7'].get('2022'), '%'))}）等空頭年跌幅明顯小於大盤，2020（{_esc(fmt(ann['strategy_top7'].get('2020'), '%'))}）則大幅領先。</div></div>
<script src="{CHARTJS_CDN}" crossorigin="anonymous" referrerpolicy="no-referrer"></script>
<script>
(function(){{
  if (typeof Chart === "undefined") return;
  const D = {chart_payload};
  const isDark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  Chart.defaults.color = isDark ? '#94a3b8' : '#475569';
  Chart.defaults.borderColor = isDark ? 'rgba(148,163,184,0.14)' : 'rgba(15,23,42,0.08)';
  const common = {{ responsive: true, maintainAspectRatio: false, animation: {{ duration: 160 }}, interaction: {{ mode: 'index', intersect: false }} }};
  let curS = 0, curE = D.curves.date.length - 1;
  const xTicks = {{
    maxTicksLimit: 9, autoSkip: true, maxRotation: 0,
    callback: function(v) {{
      const l = this.getLabelForValue(v) || '';
      const span = Math.round((new Date(D.curves.date[curE]) - new Date(D.curves.date[curS])) / 86400000);
      return span > 365 ? l.slice(0, 7) : l.slice(2, 10);
    }}
  }};
  const cEq = new Chart(document.getElementById('btEq'), {{
    type: 'line',
    data: {{
      labels: D.curves.date,
      datasets: [
        {{ label: '多因子 Top7 (主)', data: D.curves.s7, borderColor: '#3b82f6', borderWidth: 2, pointRadius: 0 }},
        {{ label: 'S&P 500 合成 (SPY/VOO)', data: D.curves.sp, borderColor: '#10b981', borderWidth: 1.7, pointRadius: 0 }},
        {{ label: 'Nasdaq 100 合成 (QQQ/QQQM)', data: D.curves.nq, borderColor: '#f59e0b', borderWidth: 1.5, pointRadius: 0 }},
        {{ label: '動態等權重基準', data: D.curves.ew, borderColor: '#a855f7', borderWidth: 1.3, pointRadius: 0, borderDash: [4,3] }}
      ]
    }},
    options: Object.assign({{}}, common, {{ scales: {{ x: {{ ticks: xTicks }}, y: {{ type: 'logarithmic', title: {{ display: true, text: '淨值 (Log)' }} }} }} }})
  }});
  const cDd = new Chart(document.getElementById('btDd'), {{
    type: 'line',
    data: {{
      labels: D.curves.date,
      datasets: [
        {{ label: '策略 Top7 回撤 %', data: D.curves.dd7, borderColor: '#3b82f6', backgroundColor: 'rgba(59,130,246,0.22)', fill: true, borderWidth: 1.5, pointRadius: 0 }},
        {{ label: 'S&P 500 合成回撤 %', data: D.curves.ddsp, borderColor: '#ef4444', backgroundColor: 'rgba(239,68,68,0.12)', fill: true, borderWidth: 1.3, pointRadius: 0 }}
      ]
    }},
    options: Object.assign({{}}, common, {{ scales: {{ x: {{ ticks: xTicks }}, y: {{ max: 0, title: {{ display: true, text: '回撤 %' }} }} }} }})
  }});
  new Chart(document.getElementById('btAnn'), {{
    type: 'bar',
    data: {{
      labels: D.years,
      datasets: [
        {{ label: '策略 Top7 %', data: D.ann_s7, backgroundColor: '#3b82f6' }},
        {{ label: 'S&P 500 合成 %', data: D.ann_sp, backgroundColor: '#10b981' }},
        {{ label: 'Nasdaq 100 合成 %', data: D.ann_nq, backgroundColor: '#f59e0b' }}
      ]
    }},
    options: Object.assign({{}}, common, {{ scales: {{ y: {{ title: {{ display: true, text: '報酬率 %' }} }} }} }})
  }});
  function applyBtRange(s, e) {{
    curS = Math.max(0, s); curE = Math.min(D.curves.date.length - 1, e);
    if (curE - curS < 4) return;
    const sl = (arr) => arr.slice(curS, curE + 1);
    cEq.data.labels = sl(D.curves.date);
    cEq.data.datasets[0].data = sl(D.curves.s7);
    cEq.data.datasets[1].data = sl(D.curves.sp);
    cEq.data.datasets[2].data = sl(D.curves.nq);
    cEq.data.datasets[3].data = sl(D.curves.ew);
    cEq.update();
    cDd.data.labels = sl(D.curves.date);
    cDd.data.datasets[0].data = sl(D.curves.dd7);
    cDd.data.datasets[1].data = sl(D.curves.ddsp);
    cDd.update();
    const txt = document.getElementById('btRangeTxt');
    if (txt) txt.textContent = D.curves.date[curS] + ' ～ ' + D.curves.date[curE];
  }}
  function sliceDates(d0, d1) {{
    const ds = D.curves.date;
    let i0 = ds.findIndex(d => d >= d0); if (i0 < 0) i0 = 0;
    let i1 = ds.length - 1;
    while (i1 > i0 && ds[i1] > d1) i1--;
    applyBtRange(i0, i1);
  }}
  document.querySelectorAll('.bt-controls button[data-bt]').forEach(btn => {{
    btn.addEventListener('click', () => {{
      document.querySelectorAll('.bt-controls button[data-bt]').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const k = btn.dataset.bt, lastD = D.curves.date[D.curves.date.length - 1];
      if (k === 'all') applyBtRange(0, D.curves.date.length - 1);
      else if (k === '2008') sliceDates('2007-06-01', '2009-12-31');
      else if (k === '2020') sliceDates('2020-01-01', '2020-12-31');
      else if (k === '2022') sliceDates('2021-11-01', '2023-03-31');
      else if (k === '5y') {{
        const y5 = (parseInt(lastD.slice(0, 4), 10) - 5) + lastD.slice(4);
        sliceDates(y5, lastD);
      }}
    }});
  }});
  document.getElementById('btZoomIn').addEventListener('click', () => {{
    const len = curE - curS + 1, nlen = Math.max(8, Math.round(len * 0.6)), mid = (curS + curE) / 2;
    applyBtRange(Math.round(mid - nlen / 2), Math.round(mid + nlen / 2));
  }});
  document.getElementById('btZoomOut').addEventListener('click', () => {{
    const len = curE - curS + 1, nlen = Math.min(D.curves.date.length, Math.round(len * 1.7)), mid = (curS + curE) / 2;
    applyBtRange(Math.round(mid - nlen / 2), Math.round(mid + nlen / 2));
  }});
  document.getElementById('btReset').addEventListener('click', () => applyBtRange(0, D.curves.date.length - 1));
  [ ['btEqWrap', cEq], ['btDdWrap', cDd] ].forEach(([wid, ch]) => {{
    const wrap = document.getElementById(wid), cv = ch.canvas;
    const box = document.createElement('div'); box.className = 'drag-box'; wrap.appendChild(box);
    let sx = null;
    cv.addEventListener('pointerdown', e => {{
      if (!ch.chartArea) return;
      const r = cv.getBoundingClientRect(), x = e.clientX - r.left;
      if (x < ch.chartArea.left || x > ch.chartArea.right) return;
      sx = x; box.style.left = x + 'px'; box.style.width = '0px'; box.style.display = 'block';
      cv.setPointerCapture(e.pointerId);
    }});
    cv.addEventListener('pointermove', e => {{
      if (sx === null) return;
      const r = cv.getBoundingClientRect(), x = Math.max(ch.chartArea.left, Math.min(ch.chartArea.right, e.clientX - r.left));
      box.style.left = Math.min(sx, x) + 'px'; box.style.width = Math.abs(x - sx) + 'px';
    }});
    cv.addEventListener('pointerup', e => {{
      if (sx === null) return;
      const r = cv.getBoundingClientRect(), x2 = Math.max(ch.chartArea.left, Math.min(ch.chartArea.right, e.clientX - r.left));
      const x1 = sx; sx = null; box.style.display = 'none';
      if (Math.abs(x2 - x1) < 12) return;
      const a = Math.max(0, Math.round(ch.scales.x.getValueForPixel(Math.min(x1, x2))));
      const b = Math.min(curE - curS, Math.round(ch.scales.x.getValueForPixel(Math.max(x1, x2))));
      if (b - a >= 3) applyBtRange(curS + a, curS + b);
    }});
    cv.addEventListener('dblclick', () => applyBtRange(0, D.curves.date.length - 1));
  }});
  applyBtRange(0, D.curves.date.length - 1);
}})();
</script>
"""
    else:
        eq_img = img_b64(os.path.join(out_dir, "equity_curve_20y.png"))
        dd_img = img_b64(os.path.join(out_dir, "drawdown_20y.png"))
        ann_img = img_b64(os.path.join(out_dir, "annual_returns_20y.png"))
        charts_html = f"""
<h2>20 年累積淨值曲線（對數座標）</h2>
<div class="card"><img src="{eq_img}" alt="20 年累積淨值曲線（對數座標）">
<div class="cap">起始淨值 1.0，對數座標。主策略 Top7（藍）長期領先 S&amp;P 500 合成（綠）。</div></div>

<h2>20 年歷史回撤（水下圖）</h2>
<div class="card"><img src="{dd_img}" alt="20 年歷史回撤水下圖">
<div class="cap">主策略最大回撤 {_esc(fmt(main_m['mdd_pct'], '%'))}，約為 S&amp;P 500 合成（{_esc(fmt(sp_m['mdd_pct'], '%'))}）的一半。</div></div>

<h2>年度報酬率對比（2007–2026）</h2>
<div class="card"><img src="{ann_img}" alt="年度報酬率對比長條圖">
<div class="cap">策略在 2008、2022 等空頭年跌幅明顯小於大盤。</div></div>
"""

    css = """
* { box-sizing: border-box; }
:root { --bg: #f4f5f7; --card: #ffffff; --text: #1c1c1e; --muted: #6b7280;
  --border: #e5e7eb; --accent: #2563eb; --green: #15803d; --red: #b91c1c; --amber-bg: #fef3c7; --amber-tx: #92400e; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #0b1120; --card: #161f33; --text: #f1f5f9; --muted: #94a3b8;
    --border: #26334d; --accent: #60a5fa; --green: #4ade80; --red: #f87171; --amber-bg: #451a03; --amber-tx: #fcd34d; }
}
body { margin: 0; padding: 20px 14px 56px; background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }
.wrap { max-width: 1040px; margin: 0 auto; }
.topnav { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
  background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 10px 14px; margin-bottom: 16px; font-size: 13.5px; }
.topnav a { color: var(--accent); text-decoration: none; font-weight: 600; }
.topnav a:hover { text-decoration: underline; }
h1 { font-size: 24px; margin: 0 0 6px; }
.meta { color: var(--muted); font-size: 13px; line-height: 1.8; margin-bottom: 16px; }
h2 { font-size: 18px; margin: 30px 0 12px; padding-bottom: 6px; border-bottom: 2px solid var(--border); }
.exec-box { background: var(--card); border: 1px solid var(--border); border-left: 5px solid var(--accent);
  border-radius: 14px; padding: 16px 18px; margin-bottom: 18px; line-height: 1.75; }
.exec-box h2 { margin: 0 0 8px; padding: 0; border: 0; font-size: 17px; color: var(--accent); }
.exec-box ul { margin: 0; padding-left: 20px; font-size: 14px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.kpi { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
.kpi .l { font-size: 13px; color: var(--muted); }
.kpi .v { font-size: 26px; font-weight: 800; margin: 6px 0 2px; }
.kpi .s { font-size: 12px; color: var(--muted); line-height: 1.6; }
.pos { color: var(--green); } .neg { color: var(--red); }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px; margin: 12px 0; }
.card img { width: 100%; height: auto; display: block; border-radius: 8px; }
.card .chart-wrap { position: relative; height: 320px; user-select: none; cursor: crosshair; }
.drag-box { position: absolute; top: 0; bottom: 0; background: rgba(59, 130, 246, 0.22);
  border-left: 1px solid #60a5fa; border-right: 1px solid #60a5fa; pointer-events: none; display: none; z-index: 4; }
.bt-controls { display: flex; flex-wrap: wrap; gap: 7px; align-items: center; margin: 10px 0 4px; }
.bt-controls button { background: var(--card); color: var(--text); border: 1px solid var(--border); border-radius: 999px;
  padding: 5px 12px; font-size: 12.5px; font-weight: 600; cursor: pointer; }
.bt-controls button.active { background: var(--accent); border-color: var(--accent); color: #fff; }
.bt-controls button:hover { border-color: var(--accent); }
.card .cap { font-size: 13px; color: var(--muted); margin-top: 10px; line-height: 1.7; }
.tbl { overflow-x: auto; background: var(--card); border: 1px solid var(--border); border-radius: 12px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th { background: #111827; color: #fff; padding: 9px; text-align: right; white-space: nowrap; }
th:first-child, td:first-child { text-align: left; }
td { padding: 8px 9px; border-top: 1px solid var(--border); text-align: right; white-space: nowrap; }
tr:nth-child(even) td { background: rgba(128,128,128,0.06); }
tr.hl td { background: #eff6ff; font-weight: 600; }
@media (prefers-color-scheme: dark) { tr.hl td { background: #1e3a5f; } }
.sub { font-size: 12px; color: var(--muted); }
.warn { background: var(--amber-bg); color: var(--amber-tx); border: 1px solid #f59e0b;
  border-radius: 12px; padding: 16px 18px; line-height: 1.9; font-size: 14px; }
.warn h3 { margin: 0 0 8px; font-size: 16px; }
.note { color: var(--muted); font-size: 13px; line-height: 1.9; }
ul { line-height: 1.9; font-size: 14px; }
"""

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>20 年中長線多因子策略回測報告（2006–2026）</title>
<style>{css}</style>
</head>
<body>
<div class="wrap">
<nav class="topnav" aria-label="頁面導覽">
  <a href="index.html">← 回台美股總覽首頁</a>
  <span class="sub">20 年策略壓力驗證與風險報酬拆解</span>
</nav>
<h1>📈 20 年中長線多因子策略回測報告（Top-Down 結論優先）</h1>
<div class="meta">策略實盤期：{_esc(d['strategy_start'])} ～ {_esc(d['strategy_end'])}（{_esc(main_m['n_days'])} 個交易日）｜
資料下載：{_esc(d['data_start'])} ～ {_esc(d['data_end'])}（還原除權息價）｜
月度再平衡・單邊成本 0.1%｜主策略再平衡 {_esc(d['n_trades_main'])} 次</div>

<div class="exec-box">
  <h2>📌 核心結論總覽（Executive Summary）</h2>
  <ul>
    <li><strong>長期風險調整報酬顯著勝出</strong>：主策略 Top7 20 年 CAGR <b>{_esc(fmt(main_m['cagr_pct'], '%'))}</b>（超額 S&amp;P 500 <b>+{_esc(fmt(d['excess_cagr_vs_sp500_pct']))}</b> 個百分點），Sharpe <b>{_esc(fmt(main_m['sharpe']))}</b>、Calmar <b>{_esc(fmt(main_m['calmar']))}</b>。</li>
    <li><strong>空頭減震能力驗證（最大核心價值）</strong>：20 年最大回撤僅 <b>{_esc(fmt(main_m['mdd_pct'], '%'))}</b>（約為 S&amp;P 500 {_esc(fmt(sp_m['mdd_pct'], '%'))} 的一半）；2008 金融海嘯與 2022 升息熊市藉 200MA 降倉至 50%＋防禦池停泊大幅降低虧損。</li>
    <li><strong>投資紀律提醒</strong>：本回測受限於「現存清單反推 20 年」的<b>倖存者偏差</b>，請勿將絕對 CAGR 當作未來保證報酬，而應借鏡其「順勢＋低波＋200MA 降槓桿」的抗跌框架。</li>
  </ul>
</div>

<div class="kpis">
<div class="kpi"><div class="l">20 年 CAGR（Top7 主策略）</div><div class="v">{_esc(fmt(main_m['cagr_pct'], '%'))}</div>
<div class="s">S&amp;P 500 合成 {_esc(fmt(sp_m['cagr_pct'], '%'))}｜Nasdaq 合成 {_esc(fmt(nq_m['cagr_pct'], '%'))}</div></div>
<div class="kpi"><div class="l">Sharpe Ratio</div><div class="v">{_esc(fmt(main_m['sharpe']))}</div>
<div class="s">S&amp;P 500 合成 {_esc(fmt(sp_m['sharpe']))}｜Nasdaq 合成 {_esc(fmt(nq_m['sharpe']))}</div></div>
<div class="kpi"><div class="l">最大回撤（MDD）</div><div class="v">{_esc(fmt(main_m['mdd_pct'], '%'))}</div>
<div class="s">S&amp;P 500 合成 {_esc(fmt(sp_m['mdd_pct'], '%'))}｜Nasdaq 合成 {_esc(fmt(nq_m['mdd_pct'], '%'))}</div></div>
<div class="kpi"><div class="l">相對大盤超額報酬（CAGR 差值）</div><div class="v pos">+{_esc(fmt(d['excess_cagr_vs_sp500_pct']))} pp</div>
<div class="s">Top7 {_esc(fmt(main_m['cagr_pct'], '%'))} − S&amp;P 500 {_esc(fmt(sp_m['cagr_pct'], '%'))}</div></div>
<div class="kpi"><div class="l">期末淨值（起始 1.0）</div><div class="v">{_esc(fmt(main_m['final_value']))}x</div>
<div class="s">S&amp;P 500 合成 {_esc(fmt(sp_m['final_value']))}x｜等權重 {_esc(fmt(ew_m['final_value']))}x</div></div>
<div class="kpi"><div class="l">Calmar Ratio／月勝率</div><div class="v">{_esc(fmt(main_m['calmar']))}</div>
<div class="s">月勝率 {_esc(fmt(main_m['monthly_win_rate_pct'], '%'))}｜年均換手 {_esc(fmt(main_m.get('annual_turnover_pct'), '%'))}</div></div>
</div>

{charts_html}

<h2>績效總表</h2>
<div class="tbl"><table>
<tr><th>策略</th><th>CAGR</th><th>年化波動</th><th>Sharpe</th><th>Sortino</th><th>MDD</th><th>Calmar</th><th>月勝率</th><th>年均換手率</th><th>期末淨值</th></tr>
{perf_row('20年多因子 Top7（主）', main_m, hl=True)}
{perf_row('20年多因子 Top6（對照）', ctrl_m)}
{perf_row('S&P 500 合成 (SPY/VOO)', sp_m)}
{perf_row('Nasdaq 100 合成 (QQQ/QQQM)', nq_m)}
{perf_row('動態等權重基準', ew_m)}
</table></div>
<p class="note">動態等權重基準定義：{_esc(d['equal_weight_definition'])}</p>

<h2>歷次重大股災壓力測試</h2>
<div class="tbl"><table>
<tr><th>股災期間</th><th>策略區間報酬</th><th>策略區間內最大回撤</th><th>S&amp;P 500 合成區間報酬</th><th>S&amp;P 500 合成區間內最大回撤</th></tr>
{stress_rows}
</table></div>
<p class="note">區間定義：2008 金融海嘯取 S&amp;P 500 前高至谷底（2007-10-09～2009-03-09）；2020 疫情崩盤（2020-02-19～2020-03-23）；2022 升息熊市（2022-01-03～2022-10-12）。</p>

<h2>年度報酬率明細（2007–2026）</h2>
<div class="tbl"><table>
<tr><th>年份</th><th>策略 Top7</th><th>S&amp;P 500 合成</th><th>Nasdaq 100 合成</th></tr>
{ann_rows}
</table></div>

<h2>倖存者偏差風險提示</h2>
<div class="warn">
<h3>⚠ 倖存者偏差（Survivorship Bias）說明</h3>
本回測以 2026 年現有自選清單（A 池 9 檔 ETF＋B 池 23 檔個股）回推 20 年，<b>必然存在倖存者偏差</b>：歷史上下市、破產、被併購或長期落後的公司未被納入，因此<b>絕對年化報酬（CAGR）會被高估</b>，不宜直接當作未來可複製的預期報酬。<br>
判讀重點應放在<b>風險調整指標與空頭回撤控制能力</b>（Sharpe、Sortino、Calmar 與三次股災的回撤縮小幅度）。任何策略的歷史績效都不代表未來表現。
</div>

<h2>方法說明</h2>
<ul>
<li><b>候選範圍</b>：A 池＋B 池共 32 檔；每檔須上市滿 252 個交易日（具備完整 1 年計算視窗）才可加入當期候選池。</li>
<li><b>多因子評分</b>：1 年滾動 Sharpe（45%）＋12-1 個月動能（35%）＋60 日低波動（20%），橫斷面 Z-score 標準化加總；僅買入站上 200MA 者，每月選前 7 檔（主策略）／前 6 檔（對照組），波動率倒數加權。</li>
<li><b>大盤濾網</b>：合成 S&amp;P 500 基準（SPY/VOO）跌破 200MA 時，股票總曝險降至 50%，其餘轉入防禦池（SHY/SGOV 合成序列）。</li>
<li><b>執行方式</b>：每月最後交易日收盤後決定權重，次月第一個交易日收盤價執行；單邊成本 0.1%；無前視偏差。</li>
<li><b>Proxy 拼接</b>：{_esc(splice['sp500']['note'])}；{_esc(splice['nasdaq']['note'])}；{_esc(splice['defensive']['note'])}</li>
<li><b>防弊與利率</b>：{_esc(d.get('risk_free_note', 'Sharpe/Sortino 依無風險利率計算'))}；回測絕未使用當下 P/E 選股；槓桿 ETF 已全數排除。</li>
</ul>

</div>
</body>
</html>"""

    out_path = os.path.join(out_dir, "backtest_20y_report.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML：{out_path}（{os.path.getsize(out_path)} bytes，interactive={use_interactive}）")
    return 0


if __name__ == "__main__":
    main()
