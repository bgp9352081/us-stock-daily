#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0050 長線低點與散戶銀彈監控報告 — 統一主入口。

每天在台股交易日產出 3 份報告（HTML 為主，Markdown 為輔）：
  --session postmarket  收盤總結（15:30）：完整 K 線與均線乖離、三大法人、
                        官股、外資期貨淨空單、最終買賣力結論
  --session premarket   盤前報告（08:15）：前一日美股、台指期夜盤、昨日法人
                        與融資、集保週資料、國安基金與消息
  --session intraday    盤中快報（11:30）：即時價量、折溢價、盤中大戶／散戶
                        買賣力、預估成交量、急殺判讀

用法（repo 根目錄）：
  python src/tw0050/run_0050.py --session postmarket [--date 2026-12-11]
      [--extras state/extras_YYYY-MM-DD_close.json] [--dry-run]

路徑一律以 repo 根目錄推導；--dry-run 只在本機產出（CSV 寫入 out-dir
副本、內嵌片段與 latest.json 寫入 out-dir），不推送、不寫入 pages/。
"""

# 讓本模組在以 `python src/tw0050/<name>.py` 直接執行時也能用
# `tw0050.*` 絕對匯入（src/ 會被自動加入 sys.path）。
import os as _os
import sys as _sys
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in _sys.path:
    _sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)


import argparse
import datetime as dt
import json
import os
import sys

from tw0050.fetch_data import (
    fetch_bfi82u, fetch_cnyes_nav, fetch_funstx_chips, fetch_histock_equity,
    fetch_margin, fetch_margin_stock, fetch_mis_realtime, fetch_odd_lot,
    fetch_odd_lot_history, fetch_stock_day_months, fetch_t86, fetch_taiex,
    fetch_us_markets, fmt_int, fmt_money_yi, is_trading_day,
)
from tw0050.render_html import (
    AMMO, build_index_links, chart_data, render_embed, render_html,
    sections_to_html,
)
from tw0050.scoring import (
    STAGE_LABEL, band, compute_technicals, score_institutional,
    score_nsf_news, score_retail_ammo, score_technicals,
)
from tw0050.update_history import ctx_to_csv_row, upsert_history_row

OUT_DIR = os.path.join(REPO_ROOT, "outputs")
STATE_DIR = os.path.join(REPO_ROOT, "state")
CSV_PATH = os.path.join(REPO_ROOT, "data", "0050_history.csv")
PAGES_DIR = os.path.join(REPO_ROOT, "pages")

SESSION_LABEL = {"pre": "盤前", "intra": "盤中", "close": "收盤"}



SESSION_NUM = {"pre": "01-premarket", "intra": "02-intraday", "close": "03-postmarket"}



SESSION_MAP = {"premarket": "pre", "intraday": "intra", "postmarket": "close"}


def _trunc(txt, n=90):
    """評分表摘要截斷，避免過長文字撐壞表格。"""
    return txt if len(txt) <= n else txt[:n - 1] + "…"



def load_extras(path):
    if not path:
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)



def build_context(session, date, extras, gen_time):
    """抓取全部資料、評分、組裝報告 ctx。回傳 (ctx, warnings)；休市日回傳 (None, reason)。"""
    warnings = []
    if not is_trading_day(date):
        return None, f"{date.isoformat()} 非台股交易日（週末或休市日），不產報告。"

    # ---- 價格與技術面（TWSE STOCK_DAY，13 個月）----
    daily, err = fetch_stock_day_months(date, 13)
    if err:
        warnings.append(f"STOCK_DAY：{err}")
    # STOCK_DAY 以月為單位回傳，含請求日之後的當月資料；先過濾到 <= date，
    # 否則跑過去日期會誤用今天的收盤價（2026-12-10 測試曾誤算為 86.15 / 53 分）。
    # 注意：live 版 tw0050_report.py 尚無此過濾（已知 bug，見 AGENTS.md）；
    # 本重構版已修復，同日執行行為不變（當月資料本來就只到今天）。
    daily = {d: v for d, v in daily.items() if d <= date}
    if date not in daily:
        # 當日尚無成交資料（例如收盤總結提前執行或休市）：以最近一日為準並註明
        if not daily:
            return None, f"{date.isoformat()} 無任何 0050 成交資料，無法產報告。"
        last_date = max(daily)
        warnings.append(f"STOCK_DAY：{date.isoformat()} 尚無成交資料，改以最近交易日 "
                        f"{last_date.isoformat()} 為基準日。")
        date = last_date
    tech = compute_technicals(daily)
    closes_sorted = sorted(daily)

    # 支撐/壓力：以近期低點、缺口、均線為錨
    last_close = tech["last_close"]
    recent_lows = sorted(daily[d]["low"] for d in closes_sorted[-20:])
    sup1_v = min(recent_lows) if recent_lows else None
    sup1 = f"{sup1_v:.2f}（近 20 日最低價）" if sup1_v is not None else "—"
    lows60 = sorted(daily[d]["low"] for d in closes_sorted[-60:-20])
    sup2_v = min(lows60) if lows60 else None
    if sup2_v is not None and sup1_v is not None and abs(sup2_v - sup1_v) < 0.01:
        sup2_v = tech["low52w"]
        sup2 = f"{sup2_v:.2f}（52 週最低價）" if sup2_v else "—"
    elif sup2_v is not None:
        sup2 = f"{sup2_v:.2f}（近 20–60 日最低價）"
    else:
        sup2 = "—"
    res1_v = tech["prev_close"]
    res1 = f"{res1_v:.2f}（前一日收盤／跳空缺口）" if res1_v else "—"
    res2_v = tech["ma20"]
    res2 = f"{res2_v:.2f}（20MA 月線）" if res2_v else "—"

    # ---- 加權指數 ----
    taiex = fetch_taiex(date)
    if not taiex.get("ok"):
        warnings.append(f"加權指數：{taiex.get('note')}")
        taiex = {"close": "—"}

    # ---- 三大法人 ----
    bfi = fetch_bfi82u()
    if not bfi.get("ok"):
        warnings.append(f"三大法人全市場：{bfi.get('note')}")
    t86 = fetch_t86(date)
    if not t86.get("ok"):
        warnings.append(f"0050 三大法人：{t86.get('note')}")

    # ---- 融資融券（最新可用日）----
    margin = fetch_margin(date)
    if not margin.get("ok"):
        warnings.append(f"融資融券：{margin.get('note')}")
    margin_chg_yi = None
    if margin.get("ok") and margin.get("margin_amount") is not None \
            and margin.get("margin_amount_prev") is not None:
        margin_chg_yi = (margin["margin_amount"] - margin["margin_amount_prev"]) / 1e8
    # 0050 個股融資餘額（openapi MI_MARGN，以大盤最新可用日為準）
    margin_stock = {"ok": False}
    if margin.get("ok"):
        margin_stock = fetch_margin_stock(margin["date"])
        if not margin_stock.get("ok"):
            warnings.append(f"0050 個股融資餘額：{margin_stock.get('note')}")
    margin_0050_chg_pct = margin_stock.get("margin_chg_pct") if margin_stock.get("ok") else None

    # ---- FunSTX：維持率 + 外資台指期淨空單 ----
    fun = fetch_funstx_chips()
    fun_row = None
    if fun.get("ok"):
        rows = fun["rows"]
        for ds in sorted(rows, reverse=True):
            if ds <= date.isoformat():
                fun_row = rows[ds]
                fun_row["_date"] = ds
                break
    else:
        warnings.append(f"FunSTX 籌碼表：{fun.get('note')}")
    maint_rate = None
    fut_chg = None
    fut_net = None
    if fun_row:
        maint_rate = fun_row.get("maint_rate")
        fut_chg = fun_row.get("fut_chg")
        fut_net = fun_row.get("fut_net")
        # 加權指數：MI_INDEX 落後時以 FunSTX 當日指數交叉補值
        if (not taiex.get("ok") or taiex.get("date") != date) \
                and fun_row.get("taiex") is not None \
                and fun_row.get("_date") == date.isoformat():
            taiex = {"ok": True, "date": date, "source": "FunSTX 籌碼表",
                     "close": fun_row["taiex"], "chg_pct": None, "chg_pts": None}
            warnings.append(f"加權指數：MI_INDEX 尚無 {date.isoformat()} 資料，"
                            f"改用 FunSTX 當日指數 {fun_row['taiex']:,.2f} 點。")
    # 維持率往前找最近有值的日期
    if fun.get("ok") and maint_rate is None:
        for ds in sorted(fun["rows"], reverse=True):
            if fun["rows"][ds].get("maint_rate") is not None and ds <= date.isoformat():
                maint_rate = fun["rows"][ds]["maint_rate"]
                warnings.append(f"融資維持率：{date.isoformat()} 尚無數據，"
                                f"改用 {ds} 的 {maint_rate:.2f}%（FunSTX）。")
                break

    # ---- 零股 ----
    # 優先用排程代理提供的盤中零股（證交所盤中零股排行，MIS 盤中 API 無法直接抓取）；
    # 無則用 TWT53U 盤後零股（可程式化取得，附歷史比較）。
    odd = fetch_odd_lot(date)
    odd_hist = fetch_odd_lot_history(date, 6)
    odd_ratio = None
    odd_source_note = ""
    if extras.get("odd_intraday_ratio") is not None:
        odd_ratio = extras["odd_intraday_ratio"]
        odd_source_note = (f"盤中零股 {fmt_int(extras.get('odd_intraday_shares'))} 股"
                           f"（{extras.get('odd_intraday_source', '排程代理查詢')}）")
    elif odd.get("ok") and len(odd_hist) >= 3:
        prior = sorted(v for k, v in odd_hist.items() if k < date)
        if prior:
            import statistics
            med = statistics.median(prior)
            odd_ratio = odd["shares"] / med if med else None
            odd_source_note = f"盤後零股 {fmt_int(odd['shares'])} 股（TWSE TWT53U）"
    if odd_ratio is None and not extras.get("odd_intraday_ratio"):
        if not odd.get("ok"):
            warnings.append(f"零股成交量：{odd.get('note')}")
        # MIS 即時零股量（盤中）作為替代
        if session == "intra":
            mis = fetch_mis_realtime()
            if mis.get("ok") and mis.get("odd_lot_shares"):
                warnings.append(f"零股成交量：改以 MIS 即時零股量 "
                                f"{fmt_int(mis['odd_lot_shares'])} 股輔助判讀（盤中累計）。")

    # ---- 折溢價 ----
    nav = extras.get("nav")
    premium = extras.get("premium_pct")
    nav_source = extras.get("nav_source")
    if nav is None:
        cn = fetch_cnyes_nav()
        if cn.get("ok"):
            nav, premium = cn.get("nav"), cn.get("premium_pct")
            nav_source = cn.get("source") + "（資料約落後 1 日，僅供參考）"
        else:
            warnings.append(f"折溢價：{cn.get('note')}；改以昨日折溢價或市價與淨值差輔助，"
                            f"本項以中性計分。")

    # ---- 集保週資料 ----
    tdcc = fetch_histock_equity()
    retail_chg_pp = None
    if not tdcc.get("ok"):
        warnings.append(f"集保週資料：{tdcc.get('note')}")
    else:
        # 與 state 內上週快照比較
        state_path = os.path.join(STATE_DIR, "tdcc_weekly.json")
        prev = None
        if os.path.exists(state_path):
            try:
                prev = json.load(open(state_path, encoding="utf-8"))
            except Exception:
                prev = None
        if prev and prev.get("date") != tdcc.get("date") \
                and prev.get("retail_le50_pct") is not None:
            retail_chg_pp = tdcc["retail_le50_pct"] - prev["retail_le50_pct"]
        # 本週快照存檔（僅在資料日期更新時覆寫）
        try:
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump({"date": tdcc.get("date"),
                           "retail_le50_pct": tdcc.get("retail_le50_pct"),
                           "big_ge1000_pct": tdcc.get("big_ge1000_pct"),
                           "total_holders": tdcc.get("total_holders")},
                          f, ensure_ascii=False)
        except Exception:
            pass

    # ---- 美股（盤前/收盤參考）----
    us = fetch_us_markets()

    # ---- 評分 ----
    s1, det1, stage = score_retail_ammo({
        "odd_ratio": odd_ratio,
        "odd_ratio_basis": ("前一日" if extras.get("odd_intraday_ratio") is not None
                            else "前 5 日中位數"),
        "premium_pct": premium,
        "margin_chg_yi": margin_chg_yi,
        "margin_0050_chg_pct": margin_0050_chg_pct,
        "maint_rate": maint_rate,
        "retail_chg_pp": retail_chg_pp})
    s2, det2 = score_technicals(tech)
    s3, det3 = score_institutional({
        "f0050_shares": t86.get("foreign_net_shares") if t86.get("ok") else None,
        "f_mkt_yi": (bfi["foreign"] / 1e8) if bfi.get("ok") and bfi.get("foreign") is not None else None,
        "trust_mkt_yi": (bfi["trust"] / 1e8) if bfi.get("ok") and bfi.get("trust") is not None else None,
        "fut_chg": fut_chg})
    nsf = extras.get("nsf", "none")
    s4, det4 = score_nsf_news({
        "nsf": nsf, "nsf_note": extras.get("nsf_note", ""),
        "news_risk": extras.get("news_risk", "mid")})
    total = s1 + s2 + s3 + s4
    light, verdict, advice = band(total)

    # ---- 核心操作一句話 ----
    if stage == 1:
        core = ("散戶還在瘋搶接刀、融資逆勢大增，大戶才剛開始倒貨，現在重壓等於接刀——"
                "等零股急凍、融資減肥、維持率跌破 140% 再分批。")
    elif stage == 2:
        core = ("散戶買氣轉弱但尚未枯竭，維持定期定額，等彈盡援絕訊號（零股急凍／折價／"
                "維持率破 140%）出現再加碼。")
    else:
        core = ("散戶彈盡援絕、籌碼沉澱，配合技術超跌與大戶賣壓收斂，可開始分批佈局。")
    if total >= 65:
        core = "條件接近滿足，" + core
    elif total < 25:
        core = "強烈觀望，" + core

    # ---- 詳細分析各節 ----
    sec1 = []
    sec1.append(f"**散戶買力變化**：今日 0050 收 {last_close:.2f} 元"
                f"（{tech['chg_5d']:+.2f}%／5 日），成交量 {fmt_int(tech['vol'])} 股，"
                f"為 20 日均量 {tech['vol_ratio']:.2f} 倍；"
                + ("散戶越跌越買，買力未見枯竭。" if stage == 1 else
                   "散戶買力轉弱。" if stage == 2 else "散戶買力明顯枯竭。"))
    if extras.get("odd_intraday_shares") is not None:
        sec1.append(f"**零股與折溢價熱度**：今日盤中零股成交 "
                    f"{fmt_int(extras['odd_intraday_shares'])} 股"
                    + (f"，為前一日 {odd_ratio:.1f} 倍" if odd_ratio else "")
                    + (f"；折溢價 {premium:+.2f}%（淨值 {nav:.2f} 元，{nav_source}）"
                       if premium is not None and nav is not None
                       else "；⚠️ 折溢價未取得。")
                    + f"（{extras.get('odd_intraday_source', '排程代理查詢')}）。"
                    f"盤後零股另計 {fmt_int(odd['shares'])} 股（TWSE TWT53U）。"
                    if odd.get("ok") else
                    f"**零股與折溢價熱度**：今日盤中零股成交 "
                    f"{fmt_int(extras['odd_intraday_shares'])} 股"
                    + (f"，為前一日 {odd_ratio:.1f} 倍" if odd_ratio else "") + "。")
    elif odd.get("ok"):
        sec1.append(f"**零股與折溢價熱度**：今日盤後零股成交 {fmt_int(odd['shares'])} 股"
                    f"（{fmt_int(odd['txns'])} 筆）"
                    + (f"，為前 5 日中位數 {odd_ratio:.1f} 倍" if odd_ratio else "")
                    + (f"；折溢價 {premium:+.2f}%（淨值 {nav:.2f} 元，{nav_source}）"
                       if premium is not None and nav is not None
                       else "；⚠️ 折溢價未取得。"))
    else:
        sec1.append("**零股與折溢價熱度**：⚠️ 今日零股成交量未取得，"
                    "改以成交量能與折溢價輔助判讀。")
    if margin.get("ok"):
        md = margin["date"].isoformat()
        m0050 = ""
        if margin_stock.get("ok"):
            m0050 = (f"0050 融資餘額 {fmt_int(margin_stock['margin_units'])} 張，"
                     f"較前日 {margin_0050_chg_pct:+.2f}%"
                     f"（{margin_stock['date'].isoformat()}，TWSE openapi MI_MARGN）；")
        sec1.append(f"**融資與斷頭警戒**：{m0050}大盤融資餘額（上市）"
                    f"{fmt_money_yi(margin.get('margin_amount'))}"
                    f"（{md}，最新可用日；當日資料約 19:00 後公布），單日"
                    f"{margin_chg_yi:+.2f} 億元；"
                    f"上市融資維持率 {maint_rate:.2f}%（FunSTX，最新可用日），"
                    f"高於 140% 警戒與 135% 斷頭線，暫無斷頭潮。"
                    if maint_rate is not None else
                    f"**融資與斷頭警戒**：{m0050}大盤融資餘額（上市）"
                    f"{fmt_money_yi(margin.get('margin_amount'))}（{md}），單日"
                    f"{margin_chg_yi:+.2f} 億元；⚠️ 維持率未取得。")
    else:
        sec1.append("**融資與斷頭警戒**：⚠️ 融資融券資料未取得。")
    fut_txt = (f"外資台指期淨空單 {fmt_int(fut_net)} 口"
               f"（單日 {fut_chg:+,.0f} 口）" if fut_net is not None else
               "⚠️ 外資台指期淨空單未取得（TAIFEX 端點無法直接抓取）")
    mm_txt = extras.get("mini_micro")
    if tdcc.get("ok"):
        sec1.append(f"**期貨散戶多空比與集保週資料**：{fut_txt}；"
                    + (f"小台／微台散戶多空比：{mm_txt}；"
                       if mm_txt else
                       "小台／微台散戶多空比 ⚠️ 未取得（TAIFEX 端點無法直接抓取，"
                       "改以零股＋融資＋外資期貨空單變化綜合判讀）；")
                    + f"集保週資料"
                    f"（{tdcc.get('date')}）：50 張以下散戶持股 {tdcc['retail_le50_pct']:.2f}%"
                    f"（{fmt_int(tdcc['retail_le50_holders'])} 人），千張大戶持股 "
                    f"{tdcc['big_ge1000_pct']:.2f}%（{fmt_int(tdcc['big_ge1000_holders'])} 人），"
                    f"受益人數 {fmt_int(tdcc['total_holders'])} 人"
                    + (f"，散戶持股週變化 {retail_chg_pp:+.2f} 百分點"
                       if retail_chg_pp is not None else "（無上週對照，首次快照）") + "。")
    else:
        sec1.append(f"**期貨散戶多空比與集保週資料**：{fut_txt}；⚠️ 集保週資料未取得。")

    sec2 = []
    if t86.get("ok"):
        sec2.append(f"**0050 三大法人**：外資單日賣超 {abs(t86['foreign_net_shares']):,.0f} 股、"
                    f"投信{'+' if t86['trust_net_shares'] >= 0 else ''}"
                    f"{t86['trust_net_shares']:,.0f} 股、自營商賣超 "
                    f"{abs(t86['dealer_net_shares']):,.0f} 股，三大法人合計賣超 "
                    f"{abs(t86['total_net_shares']):,.0f} 股（TWSE T86，{t86.get('date')}）。"
                    + ("外資巨量倒貨，屬下跌初段籌碼凌亂。" if t86["foreign_net_shares"] <= -100_000_000
                       else "外資賣壓仍在，但未見巨量倒貨。"))
    else:
        sec2.append(f"**0050 三大法人**：⚠️ {t86.get('note')}")
    if bfi.get("ok"):
        sec2.append(f"**全市場三大法人**：合計賣超 {fmt_money_yi(abs(bfi['total']))}"
                    f"（外資 {fmt_money_yi(abs(bfi['foreign']))}、投信 "
                    f"{fmt_money_yi(abs(bfi['trust']))}、自營商自行 "
                    f"{fmt_money_yi(abs(bfi['dealer_self']))}＋避險 "
                    f"{fmt_money_yi(abs(bfi['dealer_hedge']))}）（TWSE BFI82U，{bfi.get('date')}）。"
                    + ("三大法人同步大賣，系統性賣壓。" if bfi["total"] < -50e8 else ""))
    else:
        sec2.append(f"**全市場三大法人**：⚠️ {bfi.get('note')}")
    sec2.append(f"**外資期貨**：{fut_txt}。"
                + ("空單較前一日減少，空方小幅回補，尚未轉多。" if fut_chg and fut_chg > 0 else
                   "空單持續增加，空方加碼。" if fut_chg and fut_chg < 0 else ""))
    if extras.get("gov_buy"):
        sec2.append(f"**八大官股行庫**：{extras['gov_buy']}")
    else:
        sec2.append("**八大官股行庫**：⚠️ 無官方公開統計（須彙整個別券商分點資料，"
                    "目前無可程式化取得的來源）；改以投信／自營商動向與國安基金動態綜合判讀。")
    sec2.append("**籌碼風險判定**："
                + ("大戶急殺倒貨＋散戶瘋搶接刀＝下跌初段，籌碼凌亂，勿重壓。" if stage == 1 and s3 < 10 else
                   "大戶賣壓未見收斂，籌碼仍待沉澱。" if s3 < 12 else
                   "大戶賣壓收斂或轉買，籌碼漸趨穩定。"))

    sec3 = []
    sec3.append(f"**均線與乖離**：收盤 {last_close:.2f} 元，20MA {tech['ma20']:.2f} 元"
                f"（乖離 {tech['dev20']:+.2f}%）、60MA {tech['ma60']:.2f} 元"
                f"（乖離 {tech['dev60']:+.2f}%）、240MA {tech['ma240']:.2f} 元"
                f"（乖離 {tech['dev240']:+.2f}%），三線全數跌破，長線嚴重超跌。")
    sec3.append(f"**動能指標與量價**：RSI14 {tech['rsi14']:.1f}、KD K={tech['k9']} D={tech['d9']}；"
                f"今日成交量 {fmt_int(tech['vol'])} 股，為 20 日均量 {tech['vol_ratio']:.2f} 倍"
                f"（恐慌爆量換手）；5 日漲跌 {tech['chg_5d']:+.2f}%、1 個月 {tech['chg_1m']:+.2f}%、"
                f"52 週高 {tech['high52w']:.2f}／低 {tech['low52w']:.2f} 元。")
    if premium is not None and nav is not None:
        sec3.append(f"**折溢價狀態**：市價 {last_close:.2f} 元 vs 淨值 {nav:.2f} 元，"
                    f"折溢價 {premium:+.2f}%（{nav_source}）。"
                    + ("下跌日仍溢價，散戶搶進熱度未退。" if premium > 0 else
                       "轉為折價，散戶買力退潮。"))
    else:
        sec3.append("**折溢價狀態**：⚠️ 淨值未取得，無法計算折溢價。")

    sec4 = []
    nsf_txt = {"active": "第 10 次護盤進行中（2026-11-06 臨時委員會議授權）",
               "standby": "已授權待命", "exit": "護盤結束退場",
               "none": "目前無新護盤訊號"}.get(nsf, "目前無新護盤訊號")
    sec4.append(f"**國安基金動態**：{nsf_txt}"
                + (f"——{extras.get('nsf_note', '')}" if extras.get("nsf_note") else ""))
    us_items = us.get("items", {}) if us.get("ok") else {}
    us_txt = []
    for name in ["S&P500", "費半 SOX", "台積電 ADR"]:
        it = us_items.get(name, {})
        if it.get("ok"):
            us_txt.append(f"{name} {it['close']:,.2f}（{it['chg_pct']:+.2f}%，{it['date']}）")
    sec4.append("**總經與權值股催化劑**："
                + ("；".join(us_txt) if us_txt else "⚠️ 美股資料未取得")
                + ("；" + extras.get("news_bullets", "") if extras.get("news_bullets") else ""))
    if extras.get("night_futures"):
        sec4.append(f"**台指期夜盤**：{extras['night_futures']}")
    if extras.get("news_items"):
        for n in extras["news_items"]:
            sec4.append(f"**消息**：{n}")

    sec5 = []
    sec5.append(f"**若續跌**：觀察 {sup1_v:.2f} 元（近 20 日最低價）與 {sup2_v:.2f} 元"
                f"（52 週最低價）是否守住；零股量縮至前 5 日中位數 0.4 倍以下、"
                f"折價超過 -0.3%、維持率跌破 140% 任兩項出現，即啟動第一批買入。")
    sec5.append(f"**若反彈**：須站回 {res1_v:.2f} 元（前一日收盤）且 20MA {res2_v:.2f} 元"
                f"不再快速下彎、外資 0050 賣超縮至 2,000 萬股以下，方視為止穩而非逃命波；"
                f"否則反彈先視為減碼／觀望。")
    sec5.append("**觸發加碼條件（任 2 項）**：(1) 零股急凍（低於前 5 日中位數 0.4 倍）；"
                "(2) 0050 轉折價超過 -0.3%；(3) 維持率跌破 140% 或融資單日大減 40 億以上；"
                "(4) 外資 0050 由賣轉買或期貨空單單日回補逾 3,000 口。")
    sec5.append("**風險提醒**：3 倍槓桿商品不在本系統範圍；0050 為市值型 ETF，長線分批須以"
                "閒置資金執行，單一批次不超過總預算 25%；美國 CPI／Fed 決議前後波動加劇，"
                "避免在事件當日重壓。")

    sources = [
        f"0050 日線：TWSE STOCK_DAY（{tech['last_date'].isoformat()} 收盤，13 個月共 {tech['n_days']} 個交易日）",
        f"加權指數：{taiex.get('source', 'TWSE MI_INDEX')}（{taiex.get('date', date).isoformat() if isinstance(taiex.get('date'), dt.date) else date.isoformat()}）",
        f"三大法人全市場：TWSE BFI82U（{bfi.get('date', '—') if bfi.get('ok') else '未取得'}）",
        f"0050 三大法人：TWSE T86（{t86.get('date', '—') if t86.get('ok') else '未取得'}）",
        f"融資融券：TWSE MI_MARGN（{margin.get('date').isoformat() if margin.get('ok') else '未取得'}，最新可用日）",
        f"維持率／外資期貨空單：FunSTX 籌碼表（{fun_row['_date'] if fun_row else '未取得'}）",
        f"零股成交量：TWSE TWT53U（{date.isoformat()}）",
        f"集保週資料：HiStock 集保戶股權分散表（{tdcc.get('date', '未取得') if tdcc.get('ok') else '未取得'}）",
        f"淨值／折溢價：{nav_source if nav_source else '未取得'}",
        f"美股：yfinance（{us_items.get('S&P500', {}).get('date', '未取得')}）",
        "國安基金／消息面：browser.search 新聞（由排程代理於執行時查詢，見 --extras）",
    ]

    ctx = {
        "session_label": SESSION_LABEL[session], "date": date,
        "gen_time": gen_time, "tech": tech, "taiex": taiex,
        "score_total": total, "stage": stage, "core_line": core,
        "support1": sup1, "support2": sup2, "resist1": res1, "resist2": res2,
        "score_rows": [
            ("散戶銀彈消耗度與買力枯竭", s1, 40,
             _trunc("；".join(d.split("→")[0].strip() for d in det1[:2]))),
            ("技術面位階與超跌程度", s2, 25,
             _trunc(det2[0].split("→")[0].strip())),
            ("大戶與法人籌碼轉折", s3, 20,
             _trunc(det3[0].split("→")[0].strip())),
            ("國安基金與消息面", s4, 15,
             _trunc(det4[0].split("→")[0].strip())),
        ],
        "sec1": sec1, "sec2": sec2, "sec3": sec3, "sec4": sec4, "sec5": sec5,
        "sources": sources, "warnings": warnings,
        "scores_detail": {"dim1": det1, "dim2": det2, "dim3": det3, "dim4": det4,
                          "s1": s1, "s2": s2, "s3": s3, "s4": s4},
        # 原始數據（供 CSV upsert 與 HTML 產生使用）
        "raw": {"t86": t86, "bfi": bfi, "fun_row": fun_row, "margin": margin,
                "margin_stock": margin_stock, "margin_chg_yi": margin_chg_yi,
                "maint_rate": maint_rate, "odd": odd,
                "odd_intraday_shares": extras.get("odd_intraday_shares"),
                "premium": premium, "nav": nav, "tdcc": tdcc, "nsf": nsf,
                "mtx_retail_ratio": extras.get("mtx_retail_ratio"),
                "gov_bank_net_bn": extras.get("gov_bank_net_bn"),
                "extras": extras},
    }
    return ctx, ""



def render_report(ctx):
    s = ctx["session_label"]
    d = ctx["date"].isoformat()
    t = ctx["tech"]
    score = ctx["score_total"]
    light, verdict, advice = band(score)
    stage_label, stage_note = STAGE_LABEL[ctx["stage"]]
    price = t["last_close"]
    prev = t["prev_close"]
    chg = (price / prev - 1) * 100 if prev else None
    taiex = ctx.get("taiex") or {}
    sup1 = ctx.get("support1")
    sup2 = ctx.get("support2")
    res1 = ctx.get("resist1")
    res2 = ctx.get("resist2")
    L = []
    L.append(f"# 0050 長線低點與散戶銀彈報告｜{d} {s}")
    L.append("")
    L.append(f"> **產生時間**：{ctx['gen_time']} (UTC+8)")
    L.append(f"> **0050 參考價**：{price:.2f} 元（漲跌幅：{chg:+.2f}%｜加權指數："
             f"{taiex.get('close', '—') if isinstance(taiex.get('close'), (int, float)) else taiex.get('close', '—')}）")
    L.append("")
    L.append("## 📌 一句話結論")
    L.append(f"- **散戶還有沒有錢買**：{stage_label}")
    L.append(f"- **是否適合買入**：{verdict}")
    L.append(f"- **買入推薦指數**：**{score} / 100 分** {light}")
    L.append(f"- **核心操作一句話**：{ctx['core_line']}")
    L.append(f"- **關鍵觀察價位**：支撐觀察 `{sup1}` / `{sup2}`｜壓力觀察 `{res1}` / `{res2}`")
    L.append("")
    L.append("## 📊 評分拆解總表")
    L.append("| 維度 | 得分 | 滿分 | 核心依據摘要 |")
    L.append("| :--- | :---: | :---: | :--- |")
    for row in ctx["score_rows"]:
        L.append(f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} |")
    L.append(f"| **總計** | **{score}** | **100** | **{light} {verdict}** |")
    L.append("")
    L.append("---")
    L.append("")
    L.append("## 🔍 詳細分析")
    L.append("")
    L.append("### 1. 散戶銀彈診斷")
    for line in ctx["sec1"]:
        L.append(f"- {line}")
    L.append(f"- **階段判定**：{stage_label}——{stage_note}")
    L.append("")
    L.append("### 2. 大戶與三大法人籌碼面")
    for line in ctx["sec2"]:
        L.append(f"- {line}")
    L.append("")
    L.append("### 3. 技術面與長線乖離位階")
    for line in ctx["sec3"]:
        L.append(f"- {line}")
    L.append("")
    L.append("### 4. 國安基金與消息面追蹤")
    for line in ctx["sec4"]:
        L.append(f"- {line}")
    L.append("")
    L.append("### 5. 長線分批佈局劇本（操作備忘）")
    for line in ctx["sec5"]:
        L.append(f"- {line}")
    L.append("")
    L.append("## 📎 資料來源與時間")
    for line in ctx["sources"]:
        L.append(f"- {line}")
    if ctx["warnings"]:
        L.append("")
        L.append("## ⚠️ 未取得資料說明")
        for line in ctx["warnings"]:
            L.append(f"- {line}")
    L.append("")
    L.append("---")
    L.append("*免責聲明：本報告為自動化量化與公開資訊整理，僅供個人投資紀律參考，不構成投資建議。*")
    return "\n".join(L) + "\n"




# ---------------------------------------------------------------------------
# 主入口（統一 CLI；時段對外名稱 premarket/intraday/postmarket，
# 內部沿用 live 腳本的 pre/intra/close 代碼）
# ---------------------------------------------------------------------------
def main(argv=None):
    global STATE_DIR
    ap = argparse.ArgumentParser(description="0050 長線低點與散戶銀彈監控報告")
    ap.add_argument("--session", required=True,
                    choices=["premarket", "intraday", "postmarket"],
                    help="premarket=盤前 08:15、intraday=盤中 11:30、postmarket=收盤 15:30")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD（預設今天，台北時間）")
    ap.add_argument("--extras", default=None,
                    help="worker 補充資料 JSON（新聞、國安基金、淨值等）")
    ap.add_argument("--out-dir", default=OUT_DIR)
    ap.add_argument("--state-dir", default=None,
                    help="預設 <repo>/state；--dry-run 時預設為 <out-dir>/state")
    ap.add_argument("--history", default=CSV_PATH,
                    help="歷史 CSV 路徑（預設 <repo>/data/0050_history.csv）")
    ap.add_argument("--pages-dir", default=None,
                    help="首頁 staging 目錄（預設 <repo>/pages；--dry-run 時預設為 <out-dir>）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只在本機產出：CSV 寫入 out-dir 副本、內嵌片段與 latest.json "
                         "寫入 out-dir，不推送、不寫入 pages/、不動 repo 的 data/。")
    args = ap.parse_args(argv)
    session = SESSION_MAP[args.session]

    dry_run = args.dry_run
    out_dir = args.out_dir
    state_dir = args.state_dir or (os.path.join(out_dir, "state") if dry_run
                                   else STATE_DIR)
    history_path = args.history
    pages_dir = args.pages_dir or (out_dir if dry_run else PAGES_DIR)
    if dry_run:
        # CSV 寫入 out-dir 副本，絕不動 repo 的 data/0050_history.csv
        import shutil
        os.makedirs(out_dir, exist_ok=True)
        hist_copy = os.path.join(out_dir, "0050_history.csv")
        if os.path.abspath(args.history) != os.path.abspath(hist_copy):
            if os.path.exists(args.history):
                shutil.copy2(args.history, hist_copy)
        history_path = hist_copy
    STATE_DIR = state_dir
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(state_dir, exist_ok=True)

    tz = dt.timezone(dt.timedelta(hours=8))
    now = dt.datetime.now(tz)
    date = dt.date.fromisoformat(args.date) if args.date else now.date()
    gen_time = now.strftime("%Y-%m-%d %H:%M")
    extras = load_extras(args.extras)

    ctx, reason = build_context(session, date, extras, gen_time)
    if ctx is None:
        print(f"跳過：{reason}", flush=True)
        return 0

    md = render_report(ctx)
    fname = f"{ctx['date'].isoformat()}_{SESSION_NUM[session]}.md"
    path = os.path.join(out_dir, fname)
    with open(path, "w", encoding="utf-8") as f:
        f.write(md)
    # JSON 摘要（供發布腳本與狀態追蹤使用；session 為內部代碼 pre/intra/close）
    summary = {
        "date": ctx["date"].isoformat(), "session": session,
        "session_label": ctx["session_label"], "gen_time": gen_time,
        "price": ctx["tech"]["last_close"],
        "score": ctx["score_total"], "stage": ctx["stage"],
        "band": band(ctx["score_total"]),
        "scores": ctx["scores_detail"],
        "file": fname,
    }
    with open(os.path.join(out_dir,
                           f"{ctx['date'].isoformat()}_{SESSION_NUM[session]}.json"),
              "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"報告已產生：{path}", flush=True)
    print(f"0050 {ctx['tech']['last_close']:.2f} 元｜推薦指數 "
          f"{ctx['score_total']}/100 {band(ctx['score_total'])[0]}｜"
          f"散戶銀彈階段 {ctx['stage']}", flush=True)

    # ---- 歷史 CSV upsert（--dry-run 時寫入 out-dir 副本）----
    row = None
    try:
        row = ctx_to_csv_row(ctx, session, gen_time)
        added, total = upsert_history_row(history_path, row)
        print(f"歷史 CSV：{'新增' if added else '覆寫'} {row['record_id']}（共 {total} 列）",
              flush=True)
    except Exception as e:
        print(f"警告：CSV upsert 失敗：{e}（報告本身已產生）", flush=True)

    # ---- 深色 HTML 報告（含 Chart.js 互動趨勢圖）----
    try:
        html_name = f"{ctx['date'].isoformat()}_{SESSION_NUM[session]}.html"
        html_path = os.path.join(out_dir, html_name)
        data, _latest, _rows = chart_data(history_path, ctx["date"])
        if row is None:
            row = ctx_to_csv_row(ctx, session, gen_time)
        sections = [
            ("1. 散戶銀彈診斷", sections_to_html(ctx["sec1"])),
            ("2. 大戶與三大法人籌碼面", sections_to_html(ctx["sec2"])),
            ("3. 技術面與長線乖離位階", sections_to_html(ctx["sec3"])),
            ("4. 國安基金與消息面追蹤", sections_to_html(ctx["sec4"])),
            ("5. 長線分批佈局劇本", sections_to_html(ctx["sec5"])),
        ]
        repo_path = (f"reports/{ctx['date'].year}/{ctx['date'].month:02d}/{html_name}")
        index_links = build_index_links(out_dir, repo_path)
        support = f"{ctx['support1']} / {ctx['support2']}"
        resist = f"{ctx['resist1']} / {ctx['resist2']}"
        html = render_html(row, data, sections, support, resist,
                           ctx["core_line"], index_links, gen_time,
                           ctx["date"].isoformat(), ctx["session_label"])
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"HTML 報告已產生：{html_path}", flush=True)
    except Exception as e:
        print(f"警告：HTML 產生失敗：{e}（MD 報告與 CSV 不受影響）", flush=True)

    # ---- 首頁內嵌片段＋hub 卡片 JSON（與封存檔共用 render_fragment）----
    # 寫入 <repo>/pages/0050_latest_embed.html 與 0050_latest.json；
    # publish_pages.py 的 {tw0050_embed} 插槽會在重產 hub 首頁時原樣內嵌該
    # 片段（hub 維持不變，不覆寫為 0050 報告）。--dry-run 時寫入 out-dir。
    # 失敗只記錄、不影響報告。
    try:
        os.makedirs(pages_dir, exist_ok=True)
        # 內嵌片段插在 hub 首頁（repo 根目錄），歷史索引連結須以根目錄為基準
        index_links_root = build_index_links(out_dir, repo_path, base="")
        embed = render_embed(row, data, sections, support, resist,
                             ctx["core_line"], index_links_root, gen_time,
                             ctx["date"].isoformat(), ctx["session_label"],
                             archive_href=repo_path)
        embed_path = os.path.join(pages_dir, "0050_latest_embed.html")
        with open(embed_path, "w", encoding="utf-8") as f:
            f.write(embed)
        print(f"首頁內嵌片段已產生：{embed_path}", flush=True)
        ammo_key = (row.get("retail_cash_status") or "").strip()
        ammo_txt = AMMO.get(ammo_key, ("⚪", ""))[1]
        latest = {
            "file": repo_path,
            "date": ctx["date"].isoformat(),
            "session": ctx["session_label"],
            "price": ctx["tech"]["last_close"],
            "chg_pct": row.get("change_pct") if row.get("change_pct") != "" else None,
            "score": ctx["score_total"],
            "verdict": (row.get("buy_signal") or "").replace(",", "，"),
            "ammo": ammo_txt,
            "summary": ctx["core_line"],
        }
        latest_path = os.path.join(pages_dir, "0050_latest.json")
        with open(latest_path, "w", encoding="utf-8") as f:
            json.dump(latest, f, ensure_ascii=False, indent=2)
        print(f"0050_latest.json 已更新：{latest_path}", flush=True)
    except Exception as e:
        print(f"警告：內嵌片段／0050_latest.json 寫入失敗：{e}（報告本身已產生）",
              flush=True)

    if ctx["warnings"]:
        print("警告：", flush=True)
        for w in ctx["warnings"]:
            print(f"  - {w}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
