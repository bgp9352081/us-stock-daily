#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
產出 20 年回測 HTML 報告（單檔自足：CSS 內嵌，圖表以 Base64 PNG 內嵌）。
讀取 outputs/backtest_20y_results.json 與三張 PNG，寫出 outputs/backtest_20y_report.html。
"""
import base64
import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE_DIR, "outputs")


def img_b64(path):
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")


def fmt(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}"


def main():
    with open(os.path.join(OUT_DIR, "backtest_20y_results.json"), encoding="utf-8") as f:
        d = json.load(f)
    res = d["results"]
    main_m = res["20年多因子 Top7（主）"]
    sp_m = res["S&P 500 合成 (SPY/VOO) Buy&Hold"]
    nq_m = res["Nasdaq 100 合成 (QQQ/QQQM) Buy&Hold"]
    ew_m = res["動態等權重基準"]
    ctrl_m = res["20年多因子 Top6（對照）"]
    stress = d["stress_test"]
    splice = d["splice"]

    eq_img = img_b64(os.path.join(OUT_DIR, "equity_curve_20y.png"))
    dd_img = img_b64(os.path.join(OUT_DIR, "drawdown_20y.png"))
    ann_img = img_b64(os.path.join(OUT_DIR, "annual_returns_20y.png"))

    def perf_row(name, m):
        return (f"<tr><td><b>{name}</b></td><td>{fmt(m['cagr_pct'], '%')}</td>"
                f"<td>{fmt(m['ann_vol_pct'], '%')}</td><td>{fmt(m['sharpe'])}</td>"
                f"<td>{fmt(m['sortino'])}</td><td>{fmt(m['mdd_pct'], '%')}</td>"
                f"<td>{fmt(m['calmar'])}</td><td>{fmt(m['monthly_win_rate_pct'], '%')}</td>"
                f"<td>{fmt(m.get('annual_turnover_pct'), '%')}</td>"
                f"<td>{fmt(m['final_value'])}x</td></tr>")

    stress_rows = ""
    for name, row in stress.items():
        s, b = row["strategy"], row["sp500_synth"]
        stress_rows += (f"<tr><td><b>{name}</b><br><span class='sub'>{row['period']}</span></td>"
                        f"<td>{fmt(s['period_return_pct'], '%')}</td><td>{fmt(s['mdd_pct'], '%')}</td>"
                        f"<td>{fmt(b['period_return_pct'], '%')}</td><td>{fmt(b['mdd_pct'], '%')}</td></tr>")

    ann = d["annual_returns"]
    years = [str(y) for y in range(2007, 2027)]
    ann_rows = ""
    for y in years:
        ann_rows += (f"<tr><td><b>{y}</b></td><td>{fmt(ann['strategy_top7'].get(y), '%')}</td>"
                     f"<td>{fmt(ann['sp500_synth'].get(y), '%')}</td>"
                     f"<td>{fmt(ann['nasdaq_synth'].get(y), '%')}</td></tr>")

    css = """
* { box-sizing: border-box; }
:root { --bg: #f4f5f7; --card: #ffffff; --text: #1c1c1e; --muted: #6b7280;
  --border: #e5e7eb; --accent: #2563eb; --green: #15803d; --red: #b91c1c; --amber-bg: #fef3c7; --amber-tx: #92400e; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #111827; --card: #1f2937; --text: #f3f4f6; --muted: #9ca3af;
    --border: #374151; --accent: #60a5fa; --green: #4ade80; --red: #f87171; --amber-bg: #451a03; --amber-tx: #fcd34d; }
}
body { margin: 0; padding: 24px 14px 56px; background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }
.wrap { max-width: 1020px; margin: 0 auto; }
h1 { font-size: 24px; margin: 0 0 6px; }
.meta { color: var(--muted); font-size: 13px; line-height: 1.8; margin-bottom: 20px; }
h2 { font-size: 18px; margin: 30px 0 12px; padding-bottom: 6px; border-bottom: 2px solid var(--border); }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.kpi { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }
.kpi .l { font-size: 13px; color: var(--muted); }
.kpi .v { font-size: 28px; font-weight: 800; margin: 6px 0 2px; }
.kpi .s { font-size: 12px; color: var(--muted); line-height: 1.6; }
.pos { color: var(--green); } .neg { color: var(--red); }
.card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px; margin: 12px 0; }
.card img { width: 100%; height: auto; display: block; border-radius: 8px; }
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
<h1>20 年中長線多因子策略回測報告</h1>
<div class="meta">策略實盤期：{d['strategy_start']} ～ {d['strategy_end']}（{main_m['n_days']} 個交易日）｜
資料下載：{d['data_start']} ～ {d['data_end']}（還原除權息價）｜
月度再平衡・單邊成本 0.1%・Sharpe／Sortino 以無風險利率 0 計算｜
主策略再平衡 {d['n_trades_main']} 次</div>

<div class="kpis">
<div class="kpi"><div class="l">20 年 CAGR（Top7 主策略）</div><div class="v">{fmt(main_m['cagr_pct'], '%')}</div>
<div class="s">S&P 500 合成 {fmt(sp_m['cagr_pct'], '%')}｜Nasdaq 合成 {fmt(nq_m['cagr_pct'], '%')}</div></div>
<div class="kpi"><div class="l">Sharpe Ratio</div><div class="v">{fmt(main_m['sharpe'])}</div>
<div class="s">S&P 500 合成 {fmt(sp_m['sharpe'])}｜Nasdaq 合成 {fmt(nq_m['sharpe'])}</div></div>
<div class="kpi"><div class="l">最大回撤（MDD）</div><div class="v">{fmt(main_m['mdd_pct'], '%')}</div>
<div class="s">S&P 500 合成 {fmt(sp_m['mdd_pct'], '%')}｜Nasdaq 合成 {fmt(nq_m['mdd_pct'], '%')}</div></div>
<div class="kpi"><div class="l">相對大盤超額報酬（CAGR 差值）</div><div class="v pos">+{fmt(d['excess_cagr_vs_sp500_pct'])} 個百分點</div>
<div class="s">Top7 CAGR {fmt(main_m['cagr_pct'], '%')} − S&P 500 合成 {fmt(sp_m['cagr_pct'], '%')}</div></div>
<div class="kpi"><div class="l">期末淨值（起始 1.0）</div><div class="v">{fmt(main_m['final_value'])}x</div>
<div class="s">S&P 500 合成 {fmt(sp_m['final_value'])}x｜動態等權重 {fmt(ew_m['final_value'])}x</div></div>
<div class="kpi"><div class="l">Calmar Ratio／月勝率</div><div class="v">{fmt(main_m['calmar'])}</div>
<div class="s">月勝率 {fmt(main_m['monthly_win_rate_pct'], '%')}｜年均換手率 {fmt(main_m.get('annual_turnover_pct'), '%')}</div></div>
</div>

<h2>20 年累積淨值曲線（對數座標）</h2>
<div class="card"><img src="{eq_img}" alt="20 年累積淨值曲線（對數座標）">
<div class="cap">起始淨值 1.0，對數座標。主策略 Top7（藍）長期領先 S&P 500 合成（綠），但在 2020–2021 年間曾落後 Nasdaq 合成（橘）；動態等權重（紫）絕對報酬最高，但波動與回撤也最大（見下表）。</div></div>

<h2>20 年歷史回撤（水下圖）</h2>
<div class="card"><img src="{dd_img}" alt="20 年歷史回撤水下圖">
<div class="cap">主策略最大回撤 {fmt(main_m['mdd_pct'], '%')}，約為 S&P 500 合成（{fmt(sp_m['mdd_pct'], '%')}）的一半；關鍵在於 2008 年金融海嘯期間的大盤濾網與防禦池停泊（見壓力測試表）。</div></div>

<h2>年度報酬率對比（2007–2026）</h2>
<div class="card"><img src="{ann_img}" alt="年度報酬率對比長條圖">
<div class="cap">2006 年為策略首年（2006-01-03 首次建倉），未列入本圖。策略在 2008（{fmt(ann['strategy_top7'].get('2008'), '%')}）、2022（{fmt(ann['strategy_top7'].get('2022'), '%')}）等空頭年跌幅小於大盤，2020（{fmt(ann['strategy_top7'].get('2020'), '%')}）則大幅領先。</div></div>

<h2>績效總表</h2>
<div class="tbl"><table>
<tr><th>策略</th><th>CAGR</th><th>年化波動</th><th>Sharpe</th><th>Sortino</th><th>MDD</th><th>Calmar</th><th>月勝率</th><th>年均換手率</th><th>期末淨值</th></tr>
{perf_row('20年多因子 Top7（主）', main_m)}
{perf_row('20年多因子 Top6（對照）', ctrl_m)}
{perf_row('S&P 500 合成 (SPY/VOO)', sp_m)}
{perf_row('Nasdaq 100 合成 (QQQ/QQQM)', nq_m)}
{perf_row('動態等權重基準', ew_m)}
</table></div>
<p class="note">動態等權重基準定義：{d['equal_weight_definition']}</p>

<h2>年度報酬率明細（2007–2026）</h2>
<div class="tbl"><table>
<tr><th>年份</th><th>策略 Top7</th><th>S&P 500 合成</th><th>Nasdaq 100 合成</th></tr>
{ann_rows}
</table></div>

<h2>歷次重大股災壓力測試</h2>
<div class="tbl"><table>
<tr><th>股災期間</th><th>策略區間報酬</th><th>策略區間內最大回撤</th><th>S&P 500 合成區間報酬</th><th>S&P 500 合成區間內最大回撤</th></tr>
{stress_rows}
</table></div>
<p class="note">區間定義：2008 金融海嘯取 S&P 500 前高至谷底（2007-10-09～2009-03-09）；2020 疫情崩盤取前高至谷底（2020-02-19～2020-03-23）；2022 升息熊市取年初至當年低點（2022-01-03～2022-10-12）。區間報酬以區間首個交易日收盤至末個交易日收盤計算；區間內最大回撤以區間內淨值高點起算。</p>

<h2>倖存者偏差風險提示</h2>
<div class="warn">
<h3>⚠ 倖存者偏差（Survivorship Bias）說明</h3>
本回測以 2026 年現有自選清單（A 池 9 檔 ETF＋B 池 23 檔個股）回推 20 年，<b>必然存在倖存者偏差</b>：清單中的標的是「活到今天」的公司與 ETF，那些在 20 年間下市、破產、被併購或長期落後而被剔除的標的並未納入；同時，NVDA、AAPL、TSLA、META 等今日贏家在歷史上的權重是「事後才知道」的。因此本回測的<b>絕對年化報酬（CAGR）會被高估</b>，不宜直接當作未來可複製的預期報酬。<br>
判讀重點應放在<b>風險調整指標與空頭回撤控制能力</b>：Sharpe、Sortino、Calmar，以及三次股災期間策略相對大盤的回撤縮小幅度（例如 2008 年策略區間回撤 -26.86%，約為大盤 -55.19% 的一半）。這些「在空頭少賠」的能力，比絕對報酬數字更值得參考。任何策略的歷史績效都不代表未來表現。
</div>

<h2>方法說明</h2>
<ul>
<li><b>候選範圍</b>：A 池＋B 池共 32 檔；每檔須上市滿 252 個交易日（具備完整 1 年計算視窗）才可加入當期候選池，動態判定，未滿者自動排除。</li>
<li><b>多因子評分</b>：1 年滾動 Sharpe（45%）＋12-1 個月動能（35%）＋60 日低波動（20%），橫斷面 Z-score 標準化加總；僅買入收盤價站上 200MA 者，每月選評分前 7 檔（主策略）／前 6 檔（對照組），波動率倒數加權。</li>
<li><b>大盤濾網</b>：合成 S&P 500 基準（SPY/VOO）跌破 200MA 時，股票總曝險降至 50%，其餘轉入防禦池（SHY/SGOV 合成序列）；若當月無任何標的站上 200MA，全數資金停泊防禦池。</li>
<li><b>執行方式</b>：每月最後交易日收盤後決定權重，次月第一個交易日收盤價執行；單邊成本 0.1%（按換手率計）。買在收盤價、不吃當日漲跌，無前視偏差。</li>
<li><b>Proxy 拼接</b>：以日報酬無縫拼接成連續序列——{splice['sp500']['note']}；{splice['nasdaq']['note']}；{splice['defensive']['note']}</li>
<li><b>防弊原則</b>：回測僅用歷史量價與風險調整因子，絕未使用當下 P/E 回測過去（yfinance 僅提供當下最新 P/E，不可用於歷史選股）。</li>
<li><b>資料</b>：yfinance 還原除權息收盤價，資料最後日期 {d['data_end']}；完全無資料標的：{d['missing_tickers'] if d['missing_tickers'] else '無'}。本報告為量化回測結果，非投資建議；槓桿 ETF 已全數排除。</li>
</ul>

</div>
</body>
</html>"""

    out_path = os.path.join(OUT_DIR, "backtest_20y_report.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML：{out_path}（{os.path.getsize(out_path)} bytes）")


if __name__ == "__main__":
    main()
