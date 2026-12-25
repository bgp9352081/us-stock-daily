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
    fetch_bfi82u, fetch_fear_greed, fetch_fugle_intraday_flow,
    fetch_funstx_chips, fetch_goodinfo_nav, fetch_histock_equity, fetch_margin, fetch_margin_stock,
    fetch_mis_realtime, fetch_moneydj_retail, fetch_odd_lot,
    fetch_odd_lot_history, fetch_stock_day_months, fetch_t86, fetch_taiex,
    fetch_us_markets, fmt_int, fmt_money_yi, is_trading_day,
)
from tw0050.render_html import (
    AMMO, build_index_links, chart_data, export_chart_json, render_embed,
    render_html, sections_to_html,
)
from tw0050.scoring import (
    STAGE_LABEL, band, compute_technicals, score_institutional,
    score_nsf_news, score_retail_ammo, score_technicals,
)
from tw0050.update_history import ctx_to_csv_row, upsert_history_row

OUT_DIR = os.path.join(REPO_ROOT, "outputs")
STATE_DIR = os.path.join(REPO_ROOT, "state")
CSV_PATH = os.path.join(REPO_ROOT, "data", "0050_history.csv")
SENTIMENT_PATH = os.path.join(REPO_ROOT, "data", "0050_sentiment.json")
PAGES_DIR = os.path.join(REPO_ROOT, "pages")

SESSION_LABEL = {"pre": "盤前", "intra": "盤中", "close": "收盤"}



SESSION_NUM = {"pre": "01-premarket", "intra": "02-intraday", "close": "03-postmarket"}



SESSION_MAP = {"premarket": "pre", "intraday": "intra", "postmarket": "close"}


def _trunc(txt, n=90):
    """評分表摘要截斷，避免過長文字撐壞表格。"""
    return txt if len(txt) <= n else txt[:n - 1] + "…"


def _lookup_on_or_before(hist: dict, target_date: dt.date, max_lag_days: int = 4):
    """在 hist（YYYY-MM-DD -> dict）中尋找 <= target_date 最近一筆，避免未來資訊穿越。"""
    if not hist:
        return None, None
    iso = target_date.isoformat()
    if iso in hist:
        return iso, hist[iso]
    floor = (target_date - dt.timedelta(days=max_lag_days)).isoformat()
    cands = [d for d in hist if floor <= d <= iso]
    if not cands:
        return None, None
    best = max(cands)
    return best, hist[best]


def upsert_sentiment_json(path: str, fg_res: dict, mdj_res: dict):
    """合併寫入 data/0050_sentiment.json（保存 CNN 恐懼貪婪與 MoneyDJ 散戶指標歷史）。"""
    store = {"fear_greed": {}, "moneydj_retail": {}, "updated_at": ""}
    if os.path.exists(path):
        try:
            loaded = json.load(open(path, encoding="utf-8"))
            if isinstance(loaded, dict):
                store["fear_greed"] = dict(loaded.get("fear_greed") or {})
                store["moneydj_retail"] = dict(loaded.get("moneydj_retail") or {})
        except Exception:
            pass
    if fg_res and fg_res.get("ok"):
        for d, rec in (fg_res.get("history") or {}).items():
            store["fear_greed"][d] = rec
        if fg_res.get("date") and fg_res.get("score") is not None:
            store["fear_greed"][fg_res["date"]] = {
                "score": fg_res["score"],
                "rating": fg_res.get("rating", ""),
            }
    if mdj_res and mdj_res.get("ok"):
        for d, rec in (mdj_res.get("history") or {}).items():
            store["moneydj_retail"][d] = rec
        if mdj_res.get("date") and mdj_res.get("buy_pct") is not None and mdj_res.get("sell_pct") is not None:
            prev_rec = store["moneydj_retail"].get(mdj_res["date"], {})
            prev_rec.update({
                "buy_pct": mdj_res["buy_pct"],
                "sell_pct": mdj_res["sell_pct"],
                "net_pct": mdj_res["net_pct"],
            })
            store["moneydj_retail"][mdj_res["date"]] = prev_rec
    store["fear_greed"] = {k: store["fear_greed"][k] for k in sorted(store["fear_greed"])}
    store["moneydj_retail"] = {k: store["moneydj_retail"][k] for k in sorted(store["moneydj_retail"])}
    store["updated_at"] = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
    return store


def _f(v, fmt=".2f", suffix=""):
    """安全浮點格式化，避免 None 值觸發 TypeError。"""
    return f"{v:{fmt}}{suffix}" if v is not None else "—"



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

    tz = dt.timezone(dt.timedelta(hours=8))
    today_tw = dt.datetime.now(tz).date()
    is_historical_rerun = date < today_tw
    report_date = date

    # ---- 價格與技術面（TWSE STOCK_DAY，13 個月＋歷史月快取）----
    cache_dir = os.path.join(STATE_DIR, "stock_day_cache")
    daily, err = fetch_stock_day_months(date, 13, cache_dir=cache_dir)
    if err:
        warnings.append(f"STOCK_DAY：{err}")
    # STOCK_DAY 以月為單位回傳，含請求日之後的當月資料；先過濾到 <= date
    daily = {d: v for d, v in daily.items() if d <= date}
    # 0050 2025-06-18 1拆4分割還原（確保跨分割月線計算正確）
    from tw0050.backfill_history import adjust_split
    for d, v in daily.items():
        for fld in ("open", "high", "low", "close"):
            if v.get(fld) is not None:
                v[fld] = round(adjust_split(d, v[fld]), 2)

    # ---- Fugle 盤中／當日逐筆大戶與散戶買賣力（僅於非歷史重跑之盤中／收盤呼叫）----
    fugle = {"ok": False}
    if session in ("intra", "close") and not is_historical_rerun:
        fugle_cand = fetch_fugle_intraday_flow("0050")
        if fugle_cand.get("ok"):
            if fugle_cand.get("date") == date.isoformat():
                fugle = fugle_cand
            else:
                warnings.append(f"Fugle 盤中逐筆：資料日期 {fugle_cand.get('date')} 與目標日 {date.isoformat()} 不符，已忽略。")
        elif fugle_cand.get("note") and session == "intra":
            warnings.append(f"Fugle 盤中逐筆：{fugle_cand.get('note')}")

    mis_used = False
    if session == "intra" and date not in daily and not is_historical_rerun:
        mis = fetch_mis_realtime()
        if mis.get("ok") and mis.get("price"):
            daily[date] = {
                "open": mis.get("open") or mis["price"],
                "high": mis.get("high") or mis["price"],
                "low": mis.get("low") or mis["price"],
                "close": mis["price"],
                "volume": (mis.get("volume") or 0) * 1000,
                "value": None, "txn": None,
            }
            mis_used = True
        elif fugle.get("ok") and fugle.get("price"):
            daily[date] = {
                "open": fugle.get("open") or fugle["price"],
                "high": fugle.get("high") or fugle["price"],
                "low": fugle.get("low") or fugle["price"],
                "close": fugle["price"],
                "volume": (fugle.get("volume_lots") or 0) * 1000,
                "value": None, "txn": None,
            }
            mis_used = True
    if date not in daily:
        # 當日尚無成交資料（例如盤前 08:15 尚未開盤）：以最近一日為準並註明
        if not daily:
            return None, f"{date.isoformat()} 無任何 0050 成交資料，無法產報告。"
        last_date = max(daily)
        if session == "pre" and not is_historical_rerun:
            # 盤前報告日期維持今日，價格與籌碼以最近交易日收盤為基準
            warnings.append(f"盤前基準：{date.isoformat()} 尚未開盤，價格與籌碼以最近交易日 "
                            f"{last_date.isoformat()} 收盤為基準。")
        else:
            warnings.append(f"STOCK_DAY：{date.isoformat()} 尚無成交資料，改以最近交易日 "
                            f"{last_date.isoformat()} 為基準日。")
            report_date = last_date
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
    bfi = fetch_bfi82u(date)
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
    odd_intraday_shares = extras.get("odd_intraday_shares")
    odd_intraday_source = extras.get("odd_intraday_source", "排程代理查詢")
    if odd_intraday_shares is None and session == "intra" and fugle.get("ok") and fugle.get("oddlot_shares") is not None:
        odd_intraday_shares = fugle["oddlot_shares"]
        odd_intraday_source = "Fugle 盤中即時零股"

    if extras.get("odd_intraday_ratio") is not None:
        odd_ratio = extras["odd_intraday_ratio"]
        odd_source_note = (f"盤中零股 {fmt_int(odd_intraday_shares)} 股"
                           f"（{odd_intraday_source}）")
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
        if session == "intra" and odd_intraday_shares is None:
            mis = fetch_mis_realtime()
            if mis.get("ok") and mis.get("odd_lot_shares"):
                odd_intraday_shares = mis["odd_lot_shares"]
                odd_intraday_source = "TWSE MIS 即時零股"
                warnings.append(f"零股成交量：改以 MIS 即時零股量 "
                                f"{fmt_int(mis['odd_lot_shares'])} 股輔助判讀（盤中累計）。")

    # ---- 折溢價（來源統一 Goodinfo 當日淨值，2026-12-16 決定）----
    # 優先序：extras（排程帶入 Goodinfo）→ 程式自抓 Goodinfo → ⚠️ 中性計分。
    # 鉅亨網落後一日淨值已停用，避免同日分數因來源跳動（實測差 6 分）。
    nav = extras.get("nav")
    premium = extras.get("premium_pct")
    nav_source = extras.get("nav_source")
    if nav is None:
        if is_historical_rerun:
            warnings.append("折溢價：歷史日期重跑且 extras 無折溢價，Goodinfo 端點僅回傳最新值，本項以中性計分（防時間穿越）。")
        else:
            gi = fetch_goodinfo_nav()
            if gi.get("ok"):
                nav, premium = gi.get("nav"), gi.get("premium_pct")
                nav_source = gi.get("source") + (
                    f"（淨值日期 {gi['date']}）" if gi.get("date") else "（當日淨值）")
            else:
                warnings.append(f"折溢價：{gi.get('note')}；本項以中性計分"
                                f"（不以落後一日淨值替代）。")

    # ---- 集保週資料 ----
    tdcc = fetch_histock_equity()
    if is_historical_rerun and tdcc.get("ok") and tdcc.get("date") and tdcc["date"] > date.isoformat():
        warnings.append(f"集保週資料：HiStock 最新日期 {tdcc['date']} 晚於目標日 {date.isoformat()}，改以中性計分（防時間穿越）。")
        tdcc = {"ok": False, "note": "歷史日期防時間穿越忽略"}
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
    us = fetch_us_markets(as_of=report_date)

    # ---- MoneyDJ 大盤散戶指標 & CNN Fear & Greed Index ----
    mdj_raw = fetch_moneydj_retail()
    fg_raw = fetch_fear_greed()
    mdj_date, mdj_rec = (None, None)
    if mdj_raw.get("ok"):
        mdj_date, mdj_rec = _lookup_on_or_before(mdj_raw.get("history") or {}, date, max_lag_days=3)
        if mdj_rec is None and not is_historical_rerun and mdj_raw.get("date") and mdj_raw["date"] <= date.isoformat():
            mdj_date = mdj_raw["date"]
            mdj_rec = {"buy_pct": mdj_raw["buy_pct"], "sell_pct": mdj_raw["sell_pct"], "net_pct": mdj_raw["net_pct"]}
    else:
        warnings.append(f"MoneyDJ 散戶指標：{mdj_raw.get('note')}")

    fg_date, fg_rec = (None, None)
    if fg_raw.get("ok"):
        fg_date, fg_rec = _lookup_on_or_before(fg_raw.get("history") or {}, date, max_lag_days=4)
        if fg_rec is None and not is_historical_rerun and fg_raw.get("date") and fg_raw["date"] <= date.isoformat():
            fg_date = fg_raw["date"]
            fg_rec = {"score": fg_raw["score"], "rating": fg_raw.get("rating", "")}
    else:
        warnings.append(f"CNN 恐懼貪婪：{fg_raw.get('note')}")

    mdj_net = extras.get("mdj_retail_net") if extras.get("mdj_retail_net") is not None else (mdj_rec or {}).get("net_pct")
    fg_score = extras.get("fear_greed") if extras.get("fear_greed") is not None else (fg_rec or {}).get("score")

    # ---- 評分 ----
    s1, det1, stage = score_retail_ammo({
        "odd_ratio": odd_ratio,
        "odd_ratio_basis": ("前一日" if extras.get("odd_intraday_ratio") is not None
                            else "前 5 日中位數"),
        "premium_pct": premium,
        "margin_chg_yi": margin_chg_yi,
        "margin_0050_chg_pct": margin_0050_chg_pct,
        "maint_rate": maint_rate,
        "retail_chg_pp": retail_chg_pp,
        "mdj_retail_net": mdj_net})
    s2, det2 = score_technicals(tech)
    s3, det3 = score_institutional({
        "f0050_shares": t86.get("foreign_net_shares") if t86.get("ok") else None,
        "intraday_whale_lots": fugle.get("whale_net_lots") if (session == "intra" and fugle.get("ok")) else None,
        "f_mkt_yi": (bfi["foreign"] / 1e8) if bfi.get("ok") and bfi.get("foreign") is not None else None,
        "trust_mkt_yi": (bfi["trust"] / 1e8) if bfi.get("ok") and bfi.get("trust") is not None else None,
        "fut_chg": fut_chg})
    nsf = extras.get("nsf", "none")
    s4, det4 = score_nsf_news({
        "fear_greed": fg_score,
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
    px_tag = "即時" if mis_used else ("參考價" if session == "pre" else "收盤")
    sec1.append(f"**散戶買力變化**：0050 {px_tag} {_f(last_close)} 元"
                f"（{_f(tech.get('chg_5d'), '+.2f', '%')}／5 日），成交量 {fmt_int(tech.get('vol'))} 股，"
                f"為 20 日均量 {_f(tech.get('vol_ratio'))} 倍；"
                + ("散戶越跌越買，買力未見枯竭。" if stage == 1 else
                   "散戶買力轉弱。" if stage == 2 else "散戶買力明顯枯竭。"))
    if odd_intraday_shares is not None:
        sec1.append(f"**零股與折溢價熱度**：今日盤中零股成交 "
                    f"{fmt_int(odd_intraday_shares)} 股"
                    + (f"，為前一日 {odd_ratio:.1f} 倍" if odd_ratio else "")
                    + (f"；折溢價 {premium:+.2f}%（淨值 {nav:.2f} 元，{nav_source}）"
                       if premium is not None and nav is not None
                       else "；⚠️ 折溢價未取得。")
                    + f"（{odd_intraday_source}）。"
                    + (f"盤後零股另計 {fmt_int(odd['shares'])} 股（TWSE TWT53U）。"
                       if odd.get("ok") else ""))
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
    if mdj_rec is not None:
        sec1.append(
            f"**MoneyDJ 大盤散戶指標**：買進指標 **{mdj_rec['buy_pct']:.2f}%** vs 賣出指標 "
            f"**{mdj_rec['sell_pct']:.2f}%**，買賣淨差 **{mdj_rec['net_pct']:+.2f}%**"
            f"（{mdj_date}，MoneyDJ ZBM；負值愈大代表散戶賣壓沉重、長線反向機會升溫）。"
        )
    else:
        sec1.append("**MoneyDJ 大盤散戶指標**：⚠️ 未取得或目標日不在近期 90 日視窗內。")
    if fugle.get("ok"):
        r_avg = f"{fugle['retail_avg_price']:.2f} 元" if fugle.get("retail_avg_price") else "—"
        o_txt = f"全盤外盤比 {fugle['outer_ratio_pct']:.1f}%（外 {fugle['outer_lots']:,}／內 {fugle['inner_lots']:,} 張）" if fugle.get("outer_ratio_pct") is not None else ""
        b_txt = f"，五檔委買/委賣 {fugle['bid5_lots']:,}/{fugle['ask5_lots']:,} 張" if fugle.get("bid5_lots") is not None else ""
        sec1.append(
            f"**盤中散戶買賣力與內外盤（Fugle 逐筆 ≤{fugle['retail_max_lots_threshold']} 張）**："
            f"散戶外盤買 {fugle['retail_buy_lots']:,} 張 vs 內盤賣 {fugle['retail_sell_lots']:,} 張，"
            f"淨買賣超 **{fugle['retail_net_lots']:+,} 張**（散戶均價 {r_avg}，佔總成交量 {fugle['retail_share_pct']}%）；"
            f"{o_txt}{b_txt}。"
        )

    sec2 = []
    if fugle.get("ok"):
        w_avg = f"{fugle['whale_avg_price']:.2f} 元" if fugle.get("whale_avg_price") else "—"
        sec2.append(
            f"**大戶累積買賣力（Fugle 逐筆 ≥{fugle['whale_lots_threshold']} 張，共 {fugle['valid_ticks']:,} 筆）**："
            f"大戶主動外盤買 {fugle['whale_buy_lots']:,} 張 vs 內盤賣 {fugle['whale_sell_lots']:,} 張，"
            f"累積淨買賣超 **{fugle['whale_net_lots']:+,} 張**（大戶成交均價 {w_avg}，佔總成交量 {fugle['whale_share_pct']}%）。"
        )
    bs = lambda v: "買超" if v >= 0 else "賣超"  # 方向詞依正負號，不寫死
    if t86.get("ok"):
        sec2.append(f"**0050 三大法人**：外資單日{bs(t86['foreign_net_shares'])} {abs(t86['foreign_net_shares']):,.0f} 股、"
                    f"投信{bs(t86['trust_net_shares'])} {abs(t86['trust_net_shares']):,.0f} 股、"
                    f"自營商{bs(t86['dealer_net_shares'])} {abs(t86['dealer_net_shares']):,.0f} 股，"
                    f"三大法人合計{bs(t86['total_net_shares'])} {abs(t86['total_net_shares']):,.0f} 股"
                    f"（TWSE T86，{t86.get('date')}）。"
                    + ("外資巨量倒貨，屬下跌初段籌碼凌亂。" if t86["foreign_net_shares"] <= -100_000_000
                       else "外資賣壓仍在，但未見巨量倒貨。" if t86["foreign_net_shares"] < 0 else ""))
    else:
        sec2.append(f"**0050 三大法人**：⚠️ {t86.get('note')}")
    if bfi.get("ok"):
        sec2.append(f"**全市場三大法人**：合計{bs(bfi['total'])} {fmt_money_yi(abs(bfi['total']))}"
                    f"（外資{bs(bfi['foreign'])} {fmt_money_yi(abs(bfi['foreign']))}、"
                    f"投信{bs(bfi['trust'])} {fmt_money_yi(abs(bfi['trust']))}、"
                    f"自營商自行{bs(bfi['dealer_self'])} {fmt_money_yi(abs(bfi['dealer_self']))}＋"
                    f"避險{bs(bfi['dealer_hedge'])} {fmt_money_yi(abs(bfi['dealer_hedge']))}）"
                    f"（TWSE BFI82U，{bfi.get('date')}）。"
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
    broken_cnt = sum(1 for k in ("dev20", "dev60", "dev240")
                     if tech.get(k) is not None and tech[k] < 0)
    if tech.get("dev240") is None:
        ma_comment = "部分長天期均線尚在累積資料。"
    elif broken_cnt == 3:
        avg_d = (tech["dev20"] + tech["dev60"] + tech["dev240"]) / 3
        ma_comment = "三線全數跌破，長線嚴重超跌。" if avg_d <= -8 else "三線全數跌破，技術面偏弱。"
    elif broken_cnt == 2:
        ma_comment = "跌破兩條均線，中短線整理格局。"
    elif broken_cnt == 1:
        ma_comment = "僅短線回測均線，中長線結構仍守穩。"
    else:
        ma_comment = "三線全數站上，呈多頭排列。"

    vr = tech.get("vol_ratio")
    if vr is None:
        vol_comment = "量能基準不足"
    elif vr >= 1.5:
        vol_comment = "恐慌／積極爆量換手" if (tech.get("chg_5d") or 0) < 0 else "帶量攻擊換手"
    elif vr >= 1.2:
        vol_comment = "溫和放量"
    elif vr < 0.8:
        vol_comment = "量縮沉澱觀望"
    else:
        vol_comment = "量能正常"

    sec3.append(f"**均線與乖離**：{px_tag} {_f(last_close)} 元，20MA {_f(tech.get('ma20'))} 元"
                f"（乖離 {_f(tech.get('dev20'), '+.2f', '%')}）、60MA {_f(tech.get('ma60'))} 元"
                f"（乖離 {_f(tech.get('dev60'), '+.2f', '%')}）、240MA {_f(tech.get('ma240'))} 元"
                f"（乖離 {_f(tech.get('dev240'), '+.2f', '%')}），{ma_comment}")
    sec3.append(f"**動能指標與量價**：RSI14 {_f(tech.get('rsi14'), '.1f')}、KD K={tech.get('k9') or '—'} D={tech.get('d9') or '—'}；"
                f"成交量 {fmt_int(tech.get('vol'))} 股，為 20 日均量 {_f(vr)} 倍"
                f"（{vol_comment}）；5 日漲跌 {_f(tech.get('chg_5d'), '+.2f', '%')}、1 個月 {_f(tech.get('chg_1m'), '+.2f', '%')}、"
                f"52 週高 {_f(tech.get('high52w'))}／低 {_f(tech.get('low52w'))} 元。")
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
    if fg_rec is not None:
        fg_rt = f"（{fg_rec['rating']}）" if fg_rec.get("rating") else ""
        sec4.append(
            f"**CNN 恐懼貪婪指數**：**{fg_rec['score']:.1f} / 100**{fg_rt}"
            f"（{fg_date}，CNN Fear & Greed；≤25 極度恐懼常對應長線買點，≥75 須防追高）。"
        )
    else:
        sec4.append("**CNN 恐懼貪婪指數**：⚠️ 未取得。")
    if extras.get("news_items"):
        for n in extras["news_items"]:
            sec4.append(f"**消息**：{n}")

    sec5 = []
    sec5.append(f"**若續跌**：觀察 {sup1} 與 {sup2} 是否守住；零股量縮至前 5 日中位數 0.4 倍以下、"
                f"折價超過 -0.3%、維持率跌破 140% 任兩項出現，即啟動第一批買入。")
    sec5.append(f"**若反彈**：須站回 {res1} 且 {res2} "
                f"不再快速下彎、外資 0050 賣超縮至 2,000 萬股以下，方視為止穩而非逃命波；"
                f"否則反彈先視為減碼／觀望。")
    sec5.append("**觸發加碼條件（任 2 項）**：(1) 零股急凍（低於前 5 日中位數 0.4 倍）；"
                "(2) 0050 轉折價超過 -0.3%；(3) 維持率跌破 140% 或融資單日大減 40 億以上；"
                "(4) 外資 0050 由賣轉買或期貨空單單日回補逾 3,000 口。")
    sec5.append("**風險提醒**：3 倍槓桿商品不在本系統範圍；0050 為市值型 ETF，長線分批須以"
                "閒置資金執行，單一批次不超過總預算 25%；美國 CPI／Fed 決議前後波動加劇，"
                "避免在事件當日重壓。")

    sources = [
        f"0050 日線：TWSE {'MIS 即時報價＋' if mis_used else ''}STOCK_DAY（{tech['last_date'].isoformat()}，13 個月共 {tech['n_days']} 個交易日，已分割還原）",
        f"加權指數：{taiex.get('source', 'TWSE MI_INDEX')}（{taiex.get('date', date).isoformat() if isinstance(taiex.get('date'), dt.date) else date.isoformat()}）",
        f"三大法人全市場：TWSE BFI82U（{bfi.get('date', '—') if bfi.get('ok') else '未取得'}）",
        f"0050 三大法人：TWSE T86（{t86.get('date', '—') if t86.get('ok') else '未取得'}）",
        f"融資融券：TWSE MI_MARGN（{margin.get('date').isoformat() if margin.get('ok') else '未取得'}，最新可用日）",
        f"維持率／外資期貨空單：FunSTX 籌碼表（{fun_row['_date'] if fun_row else '未取得'}）",
        f"零股成交量：TWSE TWT53U（{date.isoformat()}）",
        f"集保週資料：HiStock 集保戶股權分散表（{tdcc.get('date', '未取得') if tdcc.get('ok') else '未取得'}）",
        f"淨值／折溢價：{nav_source if nav_source else '未取得'}",
        f"美股：yfinance（{us_items.get('S&P500', {}).get('date', '未取得')}）",
        f"CNN 恐懼貪婪指數：{fg_raw.get('source', 'CNN Fear & Greed')}（{fg_date or '未取得'}）",
        f"MoneyDJ 散戶指標：{mdj_raw.get('source', 'MoneyDJ ZBM')}（{mdj_date or '未取得'}）",
        f"盤中逐筆大戶／散戶買賣力：{fugle.get('source')}（{fugle.get('date')}，{fugle.get('valid_ticks'):,} 筆）" if fugle.get("ok") else f"盤中逐筆大戶／散戶買賣力：{fugle.get('note', '未啟用')}",
        "國安基金／消息面：browser.search 新聞（由排程代理於執行時查詢，見 --extras）",
    ]

    ctx = {
        "session_label": SESSION_LABEL[session], "date": report_date,
        "gen_time": gen_time, "tech": tech, "taiex": taiex,
        "score_total": total, "stage": stage, "core_line": core,
        "support1": sup1, "support2": sup2, "resist1": res1, "resist2": res2,
        "score_rows": [
            ("散戶銀彈消耗度與買力枯竭", s1, 40,
             _trunc("；".join(d.split("→")[0].strip() for d in det1[:2]))),
            ("技術面位階與超跌程度（強化乖離）", s2, 25,
             _trunc(det2[0].split("→")[0].strip())),
            ("大戶與法人籌碼轉折", s3, 15,
             _trunc(det3[0].split("→")[0].strip())),
            ("恐懼貪婪與國安消息", s4, 20,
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
                "odd_intraday_shares": odd_intraday_shares,
                "premium": premium, "nav": nav, "tdcc": tdcc, "nsf": nsf,
                "mtx_retail_ratio": extras.get("mtx_retail_ratio"),
                "gov_bank_net_bn": extras.get("gov_bank_net_bn"),
                "fg_raw": fg_raw, "mdj_raw": mdj_raw,
                "fg_score": fg_score, "mdj_rec": mdj_rec,
                "fugle": fugle,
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

    # ---- 歷史 CSV & 情緒 sidecar JSON upsert（--dry-run 時寫入 out-dir 副本）----
    sentiment_path = (os.path.join(out_dir, "0050_sentiment.json")
                      if dry_run else SENTIMENT_PATH)
    try:
        upsert_sentiment_json(
            sentiment_path,
            ctx["raw"].get("fg_raw"),
            ctx["raw"].get("mdj_raw"),
        )
    except Exception as e:
        print(f"警告：sentiment JSON 寫入失敗：{e}", flush=True)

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
        chart_json_out = (os.path.join(out_dir, "0050_chart.json")
                          if dry_run else os.path.join(REPO_ROOT, "data", "0050_chart.json"))
        export_chart_json(history_path, chart_json_out, ctx["date"])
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
