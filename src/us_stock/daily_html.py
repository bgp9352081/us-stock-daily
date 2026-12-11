#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日美股盤後報告 HTML 儀表板生成模組（單檔自足：CSS/JS 全內嵌）。
由 daily_us_stock_report.py 呼叫；不改動資料計算邏輯，只負責呈現。
"""
import html as _html


def _fmt(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}"


def _pct(v):
    if v is None:
        return "—"
    cls = "neg" if v < 0 else "pos"
    return f'<span class="{cls}">{v}%</span>'


def _badge(g):
    cls = {"★": "star", "▲": "hot", "▼": "bad"}.get(g, "na")
    return f'<span class="badge {cls}">{g}</span>'


def _grade_rank(g):
    return {"★": 0, "▲": 1, "－": 2, "▼": 3}.get(g, 4)


def _esc(s):
    return _html.escape(str(s)) if s is not None else ""


def _risks(r, exposure_pct):
    """依數據自動產生主要風險文字（不編造數據以外的事實）。"""
    risks = []
    peg = r.get("peg")
    if peg is not None and peg > 10:
        risks.append(f"PEG {peg} 極高，估值對未來成長假設非常敏感")
    elif peg is not None and peg > 3:
        risks.append(f"PEG {peg} 偏高，成長預期已部分反映在股價")
    roe = r.get("roe_pct")
    if roe is not None and roe < 10:
        risks.append(f"ROE {roe}% 偏低，獲利能力待觀察")
    rev = r.get("revenue_yoy_pct")
    if rev is not None and rev < 0:
        risks.append(f"營收年增 {rev}%，基本面動能轉弱")
    elif rev is not None and rev > 50:
        risks.append(f"營收年增 {rev}% 雖高，但基期可能偏低，留意成長持續性")
    tpe = r.get("trailing_pe")
    if tpe is not None and tpe > 50:
        risks.append(f"Trailing P/E {tpe} 偏高，過去獲利基期偏低")
    dd = r.get("dd_52w_pct")
    if dd is not None and dd < -10:
        risks.append(f"距 52 週高點回撤 {dd}%，趨勢尚未完全轉強")
    if exposure_pct == 50:
        risks.append("大盤處於轉弱防禦水位，整體股票倉位宜控制在 50%")
    if not risks:
        risks.append("大盤與個股皆可能受總體經濟與消息面影響，分批佈局、勿單筆重壓")
    return risks


def _regime(market):
    """大盤狀態判定（規則寫明於報告中）：
    轉弱防禦：VOO 跌破 200MA；多頭回檔：VOO 站上 200MA 但 QQQM 跌破 200MA
    或 VOO 距 52 週高點回撤逾 10%；多頭續強：VOO 與 QQQM 皆站上 200MA
    且 VOO 距高點回撤在 10% 以內。"""
    voo = market["VOO"]
    qqqm = market["QQQM"]
    voo_above = voo.get("above_ma200") is True
    qqqm_above = qqqm.get("above_ma200") is True
    voo_dd = voo.get("dd_52w_pct")
    if not voo_above:
        return ("轉弱防禦", "warn",
                "VOO 跌破 200MA，大盤轉弱，股票總水位降至 50%，其餘資金停泊 SGOV。")
    if (not qqqm_above) or (voo_dd is not None and voo_dd < -10):
        return ("多頭回檔", "caution",
                "VOO 站上 200MA，但 QQQM 跌破 200MA 或 VOO 距高點回撤逾 10%，多頭動能降溫，僅分批佈局達標標的。")
    return ("多頭續強", "ok",
            "VOO 與 QQQM 皆站上 200MA，且 VOO 距高點回撤在 10% 以內，大盤趨勢健康，可維持 100% 股票水位。")


CSS = """
* { box-sizing: border-box; }
:root { --bg: #f4f5f7; --card: #ffffff; --text: #1c1c1e; --muted: #6b7280;
  --border: #e5e7eb; --accent: #2563eb; --green: #15803d; --red: #b91c1c; --amber: #92400e; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111827; --card: #1f2937; --text: #f3f4f6; --muted: #9ca3af;
    --border: #374151; --accent: #60a5fa; --green: #4ade80; --red: #f87171; --amber: #fcd34d; }
}
body { margin: 0; padding: 20px 12px 48px; background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }
.wrap { max-width: 1020px; margin: 0 auto; }
h1 { font-size: 22px; margin: 0 0 4px; }
.meta { color: var(--muted); font-size: 13px; margin-bottom: 16px; line-height: 1.7; }
h2 { font-size: 17px; margin: 28px 0 10px; padding-bottom: 6px; border-bottom: 2px solid var(--border); }
.banner { border-radius: 12px; padding: 16px 18px; margin: 12px 0; line-height: 1.7; }
.banner .st { font-size: 19px; font-weight: 800; }
.banner.warn { background: #fef3c7; color: #92400e; border: 1px solid #f59e0b; }
.banner.caution { background: #ffedd5; color: #9a3412; border: 1px solid #fb923c; }
.banner.ok { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
@media (prefers-color-scheme: dark) {
  .banner.warn { background: #451a03; color: #fcd34d; }
  .banner.caution { background: #431407; color: #fdba74; }
  .banner.ok { background: #052e16; color: #86efac; }
}
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; }
.card .t { font-weight: 700; font-size: 15px; }
.card .p { font-size: 20px; font-weight: 700; margin: 4px 0; }
.card .s { font-size: 12px; color: var(--muted); line-height: 1.7; }
.up { color: var(--green); } .down { color: var(--red); }
.pos { color: var(--green); } .neg { color: var(--red); }
.pick { background: var(--card); border: 1px solid var(--border); border-left: 5px solid #16a34a;
  border-radius: 12px; padding: 14px 16px; margin: 10px 0; }
.pick h3 { margin: 0 0 8px; font-size: 17px; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.tag { background: rgba(37,99,235,0.1); color: var(--accent); border: 1px solid var(--accent);
  border-radius: 999px; padding: 3px 10px; font-size: 12px; font-weight: 600; }
.pick p { margin: 5px 0; font-size: 14px; line-height: 1.8; }
.pick .lbl { font-weight: 700; }
.toolbar { display: flex; gap: 10px; margin: 12px 0; flex-wrap: wrap; }
.toolbar input { flex: 1; min-width: 200px; padding: 9px 12px; font-size: 14px;
  border: 1px solid var(--border); border-radius: 9px; background: var(--card); color: var(--text); }
.toolbar .hint { font-size: 12px; color: var(--muted); align-self: center; }
.tbl { overflow-x: auto; background: var(--card); border: 1px solid var(--border); border-radius: 12px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th { background: #111827; color: #fff; padding: 8px; text-align: right; white-space: nowrap; cursor: pointer; }
th:first-child, td:first-child { text-align: left; }
td { padding: 7px 8px; border-top: 1px solid var(--border); text-align: right; white-space: nowrap; }
tr:nth-child(even) td { background: rgba(128,128,128,0.06); }
tr.star-row td { background: #f0fdf4; }
@media (prefers-color-scheme: dark) { tr.star-row td { background: #052e16; } }
.badge { display: inline-block; min-width: 22px; text-align: center; padding: 2px 8px; border-radius: 999px; font-weight: 700; }
.badge.star { background: #dcfce7; color: #166534; }
.badge.hot { background: #fef3c7; color: #92400e; }
.badge.bad { background: #fee2e2; color: #991b1b; }
.badge.na { background: #e5e7eb; color: #374151; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; margin: 8px 0; }
.chip { background: var(--card); border: 1px solid #fecaca; color: #991b1b; border-radius: 999px; padding: 5px 12px; font-size: 13px; }
.note { color: var(--muted); font-size: 13px; line-height: 1.9; }
ul { line-height: 1.9; font-size: 14px; }
"""

JS = """
function sortTable(table, colIdx) {
  var tbody = table.tBodies[0];
  var rows = Array.prototype.slice.call(tbody.rows);
  var asc = table.dataset.sortCol != String(colIdx) || table.dataset.sortDir !== 'asc';
  rows.sort(function(a, b) {
    var av = a.cells[colIdx].getAttribute('data-v');
    var bv = b.cells[colIdx].getAttribute('data-v');
    if (av === null) av = a.cells[colIdx].textContent.trim();
    if (bv === null) bv = b.cells[colIdx].textContent.trim();
    var an = parseFloat(av), bn = parseFloat(bv);
    if (!isNaN(an) && !isNaN(bn)) return asc ? an - bn : bn - an;
    return asc ? String(av).localeCompare(String(bv)) : String(bv).localeCompare(String(av));
  });
  rows.forEach(function(r) { tbody.appendChild(r); });
  table.dataset.sortCol = colIdx;
  table.dataset.sortDir = asc ? 'asc' : 'desc';
}
function filterTables(q) {
  q = q.trim().toLowerCase();
  document.querySelectorAll('table.scan tbody tr').forEach(function(tr) {
    tr.style.display = tr.textContent.toLowerCase().indexOf(q) !== -1 ? '' : 'none';
  });
}
"""


def _mkt_card(t, market):
    m = market[t]
    pos = m["above_ma200"]
    cls = "up" if pos else ("down" if pos is False else "")
    pos_txt = "站上 200MA" if pos else ("跌破 200MA" if pos is False else "無 200MA 資料")
    return (f'<div class="card"><div class="t">{t}</div>'
            f'<div class="p">{_fmt(m["price"])}</div>'
            f'<div class="s">單日 {_pct(m["chg_1d_pct"])}<br>'
            f'距 200MA {_pct(m["ma200_dev_pct"])}（<span class="{cls}">{pos_txt}</span>）<br>'
            f'距 52 週高點 {_pct(m["dd_52w_pct"])}<br>1Y Sharpe {_fmt(m["sharpe_1y"])}</div></div>')


def _num_cell(v, is_pct=False):
    if v is None:
        return "<td>—</td>"
    txt = f"{v}%" if is_pct else str(v)
    return f'<td data-v="{v}">{txt}</td>'


def _scan_table(rows, pool, title):
    items = [rows[t] for t in pool if "error" not in rows[t]]
    def sort_key(r):
        s = r.get("composite_score")
        if s is not None:
            return -s
        sh = r.get("sharpe_1y")
        return -(sh if sh is not None else -99)
    items.sort(key=sort_key)
    headers = ["標的", "訊號", "收盤價", "單日%", "1Y Sharpe", "距200MA%", "距52W高%",
               "RSI14", "綜合評分", "Trailing P/E", "Forward P/E", "PEG",
               "Fwd vs Trail%", "ROE%", "營收YoY%", "判定理由"]
    h = [f"<h2>{title}</h2>", '<div class="tbl"><table class="scan">', "<thead><tr>"]
    for i, col in enumerate(headers):
        h.append(f'<th onclick="sortTable(this.closest(\'table\'), {i})">{col} ↕</th>')
    h.append("</tr></thead><tbody>")
    for r in items:
        cls = ' class="star-row"' if r["grade"] == "★" else ""
        h.append(f'<tr{cls}>'
                 f'<td data-v="{r["ticker"]}"><b>{r["ticker"]}</b></td>'
                 f'<td data-v="{_grade_rank(r["grade"])}">{_badge(r["grade"])}</td>'
                 + _num_cell(r["price"])
                 + _num_cell(r["chg_1d_pct"], True)
                 + _num_cell(r.get("sharpe_1y"))
                 + _num_cell(r.get("ma200_dev_pct"), True)
                 + _num_cell(r.get("dd_52w_pct"), True)
                 + _num_cell(r.get("rsi14"))
                 + _num_cell(r.get("composite_score"))
                 + _num_cell(r.get("trailing_pe"))
                 + _num_cell(r.get("forward_pe"))
                 + _num_cell(r.get("peg"))
                 + _num_cell(r.get("fwd_vs_trail_pct"), True)
                 + _num_cell(r.get("roe_pct"), True)
                 + _num_cell(r.get("revenue_yoy_pct"), True)
                 + f'<td style="text-align:left">{_esc(r["grade_reason"])}</td></tr>')
    for t in pool:
        if "error" in rows[t]:
            h.append(f'<tr><td><b>{t}</b></td><td data-v="4">{_badge("－")}</td>'
                     f'<td colspan="14" style="text-align:left">資料缺失：{_esc(rows[t]["error"])}</td></tr>')
    h.append("</tbody></table></div>")
    return "\n".join(h)


def build_dashboard_html(data_date, today, market, rows, pool_a, pool_b, pool_c, pool_d,
                         stars, avoid, delay_note, failed_info):
    regime, rcls, rdesc = _regime(market)
    exp = market["equity_exposure_pct"]
    parts = [
        "<!DOCTYPE html>", '<html lang="zh-Hant">', "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>美股盤後分析報告（數據截至 {data_date} 收盤）</title>",
        f"<style>{CSS}</style>", "</head>", "<body>", '<div class="wrap">',
        "<h1>美股盤後分析報告</h1>",
        f'<div class="meta">數據截至 {data_date} 收盤｜產生日 {today}（台北時間）｜標的 40 檔（A 池 9、B 池 23、C 池 5、D 池 3）｜價格為還原除權息收盤價</div>',
        f'<div class="banner {rcls}"><div class="st">大盤狀態：{regime}｜建議股票總水位 {exp}%</div>{_esc(rdesc)}</div>',
        '<div class="cards">' + "".join(_mkt_card(t, market) for t in ["VOO", "QQQM", "SGOV", "TLT"]) + "</div>",
        '<div class="note">大盤狀態判定規則：轉弱防禦＝VOO 跌破 200MA；多頭回檔＝VOO 站上 200MA 但 QQQM 跌破 200MA 或 VOO 距 52 週高點回撤逾 10%；多頭續強＝VOO 與 QQQM 皆站上 200MA 且 VOO 距高點回撤在 10% 以內。股票水位依回測規則：VOO 跌破 200MA 時 50%，其餘轉 SGOV。</div>',
    ]
    # ---- Top 推薦卡片 ----
    parts.append("<h2>今日最推薦分批購入（★）</h2>")
    if not stars:
        parts.append("<p>今日無符合 ★ 全部條件之標的，未硬湊推薦。</p>")
    for r in stars[:5]:
        tags = (f'<span class="tag">Sharpe {r.get("sharpe_1y")}</span>'
                f'<span class="tag">RSI {r.get("rsi14")}</span>')
        if r["ticker"] in pool_b:
            tags += (f'<span class="tag">Forward P/E {r.get("forward_pe")}</span>'
                     f'<span class="tag">PEG {r.get("peg")}</span>')
        fund = ""
        if r["ticker"] in pool_b:
            fund = (f"<p>Trailing P/E {_fmt(r.get('trailing_pe'))}、Forward P/E {_fmt(r.get('forward_pe'))}"
                    f"（{_fmt(r.get('fwd_vs_trail_pct'), '%')}）、PEG {_fmt(r.get('peg'))}、"
                    f"ROE {_fmt(r.get('roe_pct'), '%')}、營收 YoY {_fmt(r.get('revenue_yoy_pct'), '%')}</p>")
        risks = _risks(r, exp)
        parts.append(
            f'<div class="pick"><h3>★ {r["ticker"]} — 收 {r["price"]}</h3>'
            f'<div class="tags">{tags}</div>'
            f"<p><span class='lbl'>推薦理由：</span>{_esc(r['grade_reason'])}｜1Y Sharpe {_fmt(r.get('sharpe_1y'))}，"
            f"距 200MA {_fmt(r.get('ma200_dev_pct'), '%')}，距 52 週高點 {_fmt(r.get('dd_52w_pct'), '%')}，RSI {_fmt(r.get('rsi14'))}</p>"
            f"{fund}"
            f"<p><span class='lbl'>主要風險：</span>{'；'.join(_esc(x) for x in risks)}</p>"
            "<p><span class='lbl'>分批進場節奏：</span>分 2–3 批佈局、每批間隔 1–2 週或逢回測 200MA／月線加碼，單一標的勿超過總倉位 15%。</p></div>")
    # ---- 掃描表（可排序／搜尋） ----
    parts.append("<h2>完整 40 檔量化掃描表</h2>")
    parts.append('<div class="toolbar"><input type="text" placeholder="關鍵字搜尋（例如 PFE、半導體）…" '
                 'oninput="filterTables(this.value)"><span class="hint">點欄位標題可排序</span></div>')
    parts.append(_scan_table(rows, pool_a, "A 池：核心原型 ETF（依綜合評分排序）"))
    parts.append(_scan_table(rows, pool_b, "B 池：主流原型個股（依綜合評分排序）"))
    parts.append(_scan_table(rows, pool_d, "D 池：防禦避風港"))
    parts.append(_scan_table(rows, pool_c, "C 池：高波動／衛星觀察池（不適用 P/E，獨立評估）"))
    # ---- C 池快評 ----
    parts.append("<h2>C 池衛星標的快評（總倉位上限 15%）</h2><ul>")
    for t in pool_c:
        r = rows[t]
        if "error" in r:
            parts.append(f"<li><b>{t}</b>：資料缺失（{_esc(r['error'])}）。</li>")
            continue
        parts.append(f"<li><b>{t}</b>：收 {r['price']}，單日 {_fmt(r['chg_1d_pct'], '%')}，1Y Sharpe {_fmt(r.get('sharpe_1y'))}，"
                     f"距 200MA {_fmt(r.get('ma200_dev_pct'), '%')}，距 52 週高點 {_fmt(r.get('dd_52w_pct'), '%')}，RSI {_fmt(r.get('rsi14'))}，"
                     f"60 日年化波動 {_fmt(r.get('vol60_ann_pct'), '%')}。{_esc(r['grade_reason'])}</li>")
    parts.append("</ul>")
    # ---- 避開名單 ----
    parts.append("<h2>今日應避開或觀望名單（▼）</h2>")
    if not avoid:
        parts.append("<p>今日無 ▼ 標的。</p>")
    else:
        parts.append('<div class="chips">' + "".join(f'<span class="chip">{r["ticker"]}</span>' for r in avoid) + "</div><ul>")
        for r in avoid:
            parts.append(f"<li><b>{r['ticker']}</b>：{_esc(r['grade_reason'])}（收 {r['price']}，1Y Sharpe {_fmt(r.get('sharpe_1y'))}，距 200MA {_fmt(r.get('ma200_dev_pct'), '%')}，RSI {_fmt(r.get('rsi14'))}）。</li>")
        parts.append("</ul>")
    # ---- 方法說明 ----
    parts.append("<h2>資料與方法說明</h2>")
    parts.append(f'<p class="note">數據日期：{data_date} 收盤；基本面為 yfinance 當下最新值，僅供當日判讀，<b>不</b>用於歷史回測。{_esc(delay_note)}<br>'
                 f"基本面完全抓不到的標的：{failed_info if failed_info else '無'}。<br>"
                 "★／▲／▼ 規則見腳本 daily_us_stock_report.py；Sharpe 以無風險利率 0 計算。<br>"
                 "本報告為量化掃描結果，非投資建議；槓桿 ETF 已全數排除。</p>")
    parts.append(f"<script>{JS}</script>")
    parts.append("</div></body></html>")
    return "\n".join(parts)
