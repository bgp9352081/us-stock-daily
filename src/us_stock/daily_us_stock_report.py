#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日美股日盤收盤基本面＋技術面掃描（獨立可重複執行）
=====================================================
抓取 40 檔標的最新收盤價與基本面，計算量價／風險／估值指標並自動分級。
- 價格來源：yfinance 還原除權息收盤價（BTC/ETH 用 BTC-USD、ETH-USD）。
- 基本面（B 池個股）：Trailing P/E、Forward P/E、PEG、Forward vs Trailing 變化、
  ROE、營收 YoY；抓不到留 NaN，絕不編造。
- 無風險利率：優先採 ^IRX（美國 13 週國庫券殖利率，年化 % / 交易日數）扣除計算超額 Sharpe；
  若 ^IRX 抓不到則回退 0.0 並於報告註明。
- 計算紀律：逐檔先 dropna() 再計算 pct_change()，避免 7×24 加密貨幣週末列產生 NaN 吃掉美股週一報酬；
  加密貨幣並以 365 日年化（美股／ETF 以 252 日年化）。
- 分級（中長線買點篩選）：
  ★ 優先推薦分批佈局：站上 200MA + 1Y Sharpe > 0.8 +（個股 Forward P/E < Trailing P/E
     且估值未極端泡沫：Trailing P/E <= 80 且 Forward P/E <= 70）
     + 短線拉回（RSI(14) < 50 或自 52 週高點回撤 5%～15%）
  ▲ 趨勢強勢觀察：站上 200MA、Sharpe > 0.8、基本面無重大疑慮，但 RSI > 65 偏熱
  ▼ 暫時觀望／避開：跌破 200MA、Sharpe < 0.3 或估值過高
  － 觀察：其餘（或基本面數據缺失無法判定者）
- 大盤水位：依 VOO 是否站上 200MA 決定股票總曝險（100% 或 50%＋SGOV），與回測一致。
輸出：outputs/daily_report.json、outputs/daily_report_<今日日期>.md、outputs/daily_report_<今日日期>.html（HTML 為主要閱讀版本）
"""
import argparse
import json
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import yfinance as yf

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
DEFAULT_OUT_DIR = os.path.join(BASE_DIR, "outputs")
OUT_DIR = DEFAULT_OUT_DIR

try:
    from zoneinfo import ZoneInfo
    TODAY = datetime.now(ZoneInfo("Asia/Taipei")).date()
except Exception:  # noqa: BLE001
    TODAY = datetime.now(timezone.utc).date()

POOL_A = ["VOO", "VTI", "VT", "VXUS", "QQQM", "MGK", "SMH", "SOXX", "UFO"]
POOL_B = ["AAPL", "AMD", "AMZN", "AVGO", "FISV", "GOOGL", "GRAB", "MELI", "META",
          "MSFT", "MU", "NVDA", "PFE", "PLTR", "PYPL", "QCOM", "SNPS", "SOFI",
          "SONY", "TSLA", "TSM", "UI", "V"]
POOL_C = ["SPCX", "ONDS", "RCAT", "BTC", "ETH"]
POOL_D = ["SGOV", "BOXX", "TLT"]
CRYPTO_MAP = {"BTC": "BTC-USD", "ETH": "ETH-USD"}
IRX_TICKER = "^IRX"
ALL_TICKERS = POOL_A + POOL_B + POOL_C + POOL_D
YF_TICKERS = [CRYPTO_MAP.get(t, t) for t in ALL_TICKERS]
DOWNLOAD_TICKERS = YF_TICKERS + [IRX_TICKER]

START = "2023-01-01"   # 3 年，足夠算 200MA、1Y Sharpe、52 週高點
END = None              # 抓到最新

SHARPE_MIN = 0.8
SHARPE_LOW = 0.3
PE_TRAIL_EXTREME = 80.0
PE_FWD_EXTREME = 70.0


def rsi_wilder(close: pd.Series, period: int = 14) -> float:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - 100 / (1 + rs)
    v = rsi.iloc[-1]
    return float(v) if pd.notna(v) else float("nan")


def zscore(s: pd.Series) -> pd.Series:
    s = s.dropna()
    if len(s) < 3 or s.std(ddof=1) == 0 or np.isnan(s.std(ddof=1)):
        return pd.Series(0.0, index=s.index)
    return (s - s.mean()) / s.std(ddof=1)


def fetch_info(ticker: str):
    """抓單一標的 info；失敗回傳空 dict（不中斷）。"""
    for _ in range(2):
        try:
            info = yf.Ticker(ticker).info
            if isinstance(info, dict) and info:
                return ticker, info
        except Exception:  # noqa: BLE001
            pass
    return ticker, {}


def main(argv=None):
    global OUT_DIR
    ap = argparse.ArgumentParser(description="每日美股日盤收盤基本面＋技術面掃描")
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR,
                    help="輸出目錄（預設 src/us_stock/outputs）")
    args = ap.parse_args(argv)
    OUT_DIR = args.out_dir
    os.makedirs(OUT_DIR, exist_ok=True)

    print(f"執行日（台北）：{TODAY}", flush=True)
    # ---- 1. 價格下載 ----
    df = None
    for attempt in (1, 2):
        try:
            raw = yf.download(DOWNLOAD_TICKERS, start=START, end=END, auto_adjust=True,
                              progress=False, threads=True)
            if raw is None or raw.empty:
                raise ValueError("empty download")
            df = raw["Close"] if "Close" in raw.columns else raw
            if isinstance(df, pd.Series):
                df = df.to_frame()
            break
        except Exception as e:  # noqa: BLE001
            print(f"價格下載第 {attempt} 次失敗：{e}", flush=True)
            if attempt == 2:
                print("價格下載失敗，無法產出報告。", flush=True)
                sys.exit(1)

    def fill_missing(d):
        """批次下載漏掉的標的（yfinance 缺欄不報錯），個別重抓補齊。"""
        def missing(x):
            return [t for t in DOWNLOAD_TICKERS if t not in x.columns or x[t].dropna().empty]
        miss = missing(d)
        for attempt in (1, 2):
            if not miss:
                break
            print(f"缺失標的 {miss}，個別重抓第 {attempt} 次…", flush=True)
            try:
                raw2 = yf.download(miss, start=START, end=END, auto_adjust=True,
                                   progress=False, threads=True)
                d2 = raw2["Close"] if "Close" in raw2.columns else raw2
                if isinstance(d2, pd.Series):
                    d2 = d2.to_frame()
                d = d.combine_first(d2)
            except Exception as e:  # noqa: BLE001
                print(f"個別重抓失敗：{e}", flush=True)
            miss = missing(d)
        if miss:
            print(f"警告：以下標的仍無價格資料，將標示為資料缺失：{miss}", flush=True)
        return d
    df = fill_missing(df)
    df = df.sort_index()
    df.index = pd.to_datetime(df.index)
    # 資料日期：以 VOO（美股參考標的）最後一個「有效收盤價」為準。
    # 注意：yfinance 有時會先放出最新交易日的量、但 OHLC 仍為 NaN（資料尚未發布完成），
    # 且加密貨幣為 7×24 交易會拉長聯集 index，不可用 df.index[-1] 當作美股收盤日。
    def last_valid_date(sym: str):
        s = df[sym].dropna() if sym in df.columns else pd.Series(dtype=float)
        return s.index[-1].date() if len(s) else None
    data_date = last_valid_date("VOO")
    if data_date is None:
        valid_dates = [d for d in (last_valid_date(CRYPTO_MAP.get(t, t)) for t in POOL_A + POOL_B + POOL_D) if d]
        data_date = max(valid_dates) if valid_dates else df.index[-1].date()
    # 新鮮度探針：若單檔查詢的最新有效收盤日晚於批次下載，代表批次資料落後，重抓一次
    try:
        probe = yf.Ticker("VOO").history(period="5d", auto_adjust=True)["Close"].dropna()
        probe_date = probe.index[-1].date() if len(probe) else None
        if probe_date and probe_date > data_date:
            print(f"探針顯示 VOO 最新收盤 {probe_date} 晚於批次資料 {data_date}，重抓一次…", flush=True)
            raw = yf.download(DOWNLOAD_TICKERS, start=START, end=END, auto_adjust=True,
                              progress=False, threads=True)
            df2 = raw["Close"] if "Close" in raw.columns else raw
            df2 = df2.sort_index()
            df2.index = pd.to_datetime(df2.index)
            if "VOO" in df2.columns and len(df2["VOO"].dropna()):
                df = df2
                df = fill_missing(df)
                data_date = df["VOO"].dropna().index[-1].date()
    except Exception as e:  # noqa: BLE001
        print(f"新鮮度探針失敗（忽略）：{e}", flush=True)
    print(f"最新有效收盤日（VOO）：{data_date}，共 {len(df)} 個交易日（含加密貨幣週末報價）", flush=True)

    # 無風險利率（^IRX 美國 13 週國庫券年化殖利率 %，失敗時回退 0.0）
    rf_ann_pct = 0.0
    rf_note = "無風險利率 ^IRX 未取得，Sharpe 暫以 0.00% 計算"
    if IRX_TICKER in df.columns:
        irx_s = df[IRX_TICKER].dropna()
        if len(irx_s):
            rf_ann_pct = round(float(irx_s.iloc[-1]), 3)
            rf_note = f"無風險利率採 ^IRX 最新殖利率 {rf_ann_pct:.2f}% 年化（美股以 252 日、加密貨幣以 365 日折算）"
    print(rf_note, flush=True)

    # ---- 2. 基本面（B 池個股）----
    fundamentals = {}
    failed_info = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(fetch_info, t): t for t in POOL_B}
        for fut in as_completed(futs):
            t, info = fut.result()
            fundamentals[t] = info
            keys = ("trailingPE", "forwardPE", "pegRatio", "returnOnEquity", "revenueGrowth")
            if not any(k in info and info[k] is not None for k in keys):
                failed_info.append(t)
    print(f"基本面抓取完成；完全無數據：{failed_info}", flush=True)

    # ---- 3. 技術指標 ----
    # 重要：必須逐檔先 dropna() 再算 pct_change()，否則 7×24 加密貨幣的週末列會讓美股週一報酬變成 NaN
    rows = {}
    for disp in ALL_TICKERS:
        yf_sym = CRYPTO_MAP.get(disp, disp)
        if yf_sym not in df.columns:
            rows[disp] = {"error": "無價格資料"}
            continue
        p = df[yf_sym].dropna()
        is_crypto = disp in CRYPTO_MAP
        ann_days = 365 if is_crypto else 252
        skip_1m = 31 if is_crypto else 22
        lookback_1y = 366 if is_crypto else 253
        if len(p) < 30:
            rows[disp] = {"error": f"歷史資料僅 {len(p)} 日，不足計算"}
            continue
        last = float(p.iloc[-1])
        prev = float(p.iloc[-2]) if len(p) >= 2 else float("nan")
        chg_1d = (last / prev - 1) * 100 if prev else float("nan")
        r = p.pct_change().dropna()
        r_1y = r.iloc[-ann_days:]
        rf_daily = (rf_ann_pct / 100.0) / ann_days
        sharpe = (float((r_1y.mean() - rf_daily) / r_1y.std(ddof=1) * math.sqrt(ann_days))
                  if len(r_1y) >= int(ann_days * 0.8) and r_1y.std(ddof=1) > 0 else float("nan"))
        ma200 = float(p.iloc[-200:].mean()) if len(p) >= 200 else float("nan")
        ma_dev = (last / ma200 - 1) * 100 if ma200 and not np.isnan(ma200) else float("nan")
        high52 = float(p.iloc[-ann_days:].max()) if len(p) >= 50 else float(p.max())
        dd52 = (last / high52 - 1) * 100 if high52 else float("nan")
        rsi = rsi_wilder(p)
        # 12-1 動能（供綜合評分）
        mom = float(p.iloc[-skip_1m] / p.iloc[-lookback_1y] - 1) if len(p) >= lookback_1y else float("nan")
        vol60 = float(r.iloc[-60:].std(ddof=1) * math.sqrt(ann_days)) if len(r) >= 60 else float("nan")
        row = {
            "ticker": disp, "yf_symbol": yf_sym,
            "price": round(last, 4), "chg_1d_pct": round(chg_1d, 2),
            "sharpe_1y": round(sharpe, 3) if not np.isnan(sharpe) else None,
            "ma200": round(ma200, 4) if not np.isnan(ma200) else None,
            "ma200_dev_pct": round(ma_dev, 2) if not np.isnan(ma_dev) else None,
            "above_ma200": bool(last > ma200) if not np.isnan(ma200) else None,
            "high_52w": round(high52, 4),
            "dd_52w_pct": round(dd52, 2),
            "rsi14": round(rsi, 1) if not np.isnan(rsi) else None,
            "mom_12_1_pct": round(mom * 100, 2) if not np.isnan(mom) else None,
            "vol60_ann_pct": round(vol60 * 100, 2) if not np.isnan(vol60) else None,
            "n_days": int(len(p)),
            "first_date": str(p.index[0].date()),
        }
        if disp in POOL_B:
            info = fundamentals.get(disp, {})
            tpe = info.get("trailingPE")
            fpe = info.get("forwardPE")
            peg = info.get("pegRatio")
            roe = info.get("returnOnEquity")
            rg = info.get("revenueGrowth")
            row.update({
                "trailing_pe": round(float(tpe), 2) if tpe else None,
                "forward_pe": round(float(fpe), 2) if fpe else None,
                "peg": round(float(peg), 2) if peg else None,
                "roe_pct": round(float(roe) * 100, 2) if roe else None,
                "revenue_yoy_pct": round(float(rg) * 100, 2) if rg else None,
                "fwd_vs_trail_pct": round((float(fpe) / float(tpe) - 1) * 100, 2)
                if tpe and fpe else None,
            })
        rows[disp] = row

    # ---- 4. 綜合評分（A+B 池，沿用回測因子：Sharpe 45%、12-1 動能 35%、低波動 20%）----
    score_df = pd.DataFrame([
        {"ticker": t, "sharpe": r.get("sharpe_1y"), "mom": r.get("mom_12_1_pct"),
         "inv_vol": (100.0 / r["vol60_ann_pct"]) if r.get("vol60_ann_pct") else None}
        for t, r in rows.items() if t in POOL_A + POOL_B and "error" not in r
    ]).set_index("ticker")
    for c in ["sharpe", "mom", "inv_vol"]:
        score_df[f"z_{c}"] = zscore(score_df[c].astype(float))
    score_df["score"] = 0.45 * score_df["z_sharpe"] + 0.35 * score_df["z_mom"] + 0.20 * score_df["z_inv_vol"]
    for t, s in score_df["score"].items():
        rows[t]["composite_score"] = round(float(s), 3)

    # ---- 5. 分級 ----
    # D 池為防禦配置，不參與買點評分；C 池歷史不足者標「資料不足」而非 ▼
    for disp, r in rows.items():
        if "error" in r:
            r["grade"] = "－"
            r["grade_reason"] = r["error"]
            continue
        if disp in POOL_D:
            r["grade"] = "－"
            r["grade_reason"] = "防禦池標的：依大盤水位配置，不參與買點評分"
            continue
        above = r.get("above_ma200")
        sh = r.get("sharpe_1y")
        rsi = r.get("rsi14")
        dd = r.get("dd_52w_pct")
        pullback = -dd if dd is not None else None
        tpe, fpe = r.get("trailing_pe"), r.get("forward_pe")
        extreme = bool((tpe and tpe > PE_TRAIL_EXTREME) or (fpe and fpe > PE_FWD_EXTREME))
        reasons = []
        if above is False:
            reasons.append("跌破 200MA")
        if disp in POOL_C and (sh is None or above is None):
            r["grade"] = "－"
            r["grade_reason"] = "歷史資料不足（上市未滿 1 年或無 200MA），不適用傳統評分"
            continue
        if sh is None:
            reasons.append("Sharpe 資料不足")
        elif sh < SHARPE_LOW:
            reasons.append(f"Sharpe 僅 {sh}")
        if extreme:
            reasons.append(f"估值極端（Trailing P/E {tpe}／Forward P/E {fpe}）")
        if reasons:
            r["grade"] = "▼"
            r["grade_reason"] = "；".join(reasons)
            continue
        if disp in POOL_B:
            pe_ok = (tpe is not None and fpe is not None and fpe < tpe)
            pe_missing = (tpe is None or fpe is None)
        else:
            pe_ok, pe_missing = True, False  # ETF 不以 P/E 評估
        # ▲ 偏熱優先於 ★（RSI > 65）；B 池個股基本面缺失者不給 ▲
        if (sh is not None and sh > SHARPE_MIN and above and rsi is not None and rsi > 65
                and not extreme and not (disp in POOL_B and pe_missing)):
            r["grade"] = "▲"
            r["grade_reason"] = f"趨勢強、Sharpe {sh}，但 RSI {rsi} 偏熱，等回測均線"
            continue
        pullback_ok = (rsi is not None and rsi < 50) or (pullback is not None and 5 <= pullback <= 15)
        if (above and sh is not None and sh > SHARPE_MIN and not extreme
                and pullback_ok and (pe_ok or pe_missing is False and disp not in POOL_B)):
            r["grade"] = "★"
            r["grade_reason"] = "站上 200MA＋Sharpe 佳＋短線拉回" + ("＋Forward P/E < Trailing P/E" if pe_ok and disp in POOL_B else "")
            continue
        if disp in POOL_B and pe_missing:
            r["grade"] = "－"
            r["grade_reason"] = "基本面數據缺失，無法確認 Forward P/E < Trailing P/E"
            continue
        if disp in POOL_B and not pe_ok:
            r["grade"] = "－"
            r["grade_reason"] = "Forward P/E 未低於 Trailing P/E（市場未預期獲利加速）"
            continue
        r["grade"] = "－"
        r["grade_reason"] = "趨勢／動能未達優先條件，持續觀察"

    # ---- 6. 大盤水位 ----
    def mkt(t):
        r = rows.get(t, {})
        return {"price": r.get("price"), "above_ma200": r.get("above_ma200"),
                "ma200_dev_pct": r.get("ma200_dev_pct"), "chg_1d_pct": r.get("chg_1d_pct"),
                "sharpe_1y": r.get("sharpe_1y"), "dd_52w_pct": r.get("dd_52w_pct")}
    voo = mkt("VOO")
    market = {
        "VOO": voo, "QQQM": mkt("QQQM"),
        "SGOV": mkt("SGOV"), "BOXX": mkt("BOXX"), "TLT": mkt("TLT"),
        "equity_exposure_pct": 50 if voo.get("above_ma200") is False else 100,
        "equity_exposure_note": ("VOO 跌破 200MA → 股票曝險 50%，其餘轉 SGOV（與回測規則一致）"
                                 if voo.get("above_ma200") is False
                                 else "VOO 站上 200MA → 維持 100% 股票曝險"),
    }

    index_max = df.index[-1].date()
    delay_note = ""
    if index_max > data_date:
        delay_note = (f"注意：yfinance 於 {index_max} 已有報價列，但美股 OHLC 尚未發布（該日僅有成交量、收盤價為空值），"
                      f"故本報告以 {data_date} 收盤價為準。")
    report = {
        "generated_at_taipei": str(TODAY),
        "data_date": str(data_date),
        "data_note": f"最新完整收盤日為 {data_date}（美股 {data_date} 收盤）。{delay_note}",
        "risk_free_rate_pct": rf_ann_pct,
        "risk_free_note": rf_note,
        "market": market,
        "fundamentals_failed": failed_info,
        "tickers": rows,
    }
    with open(os.path.join(OUT_DIR, "daily_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # ---- 7. Markdown 草稿 ----
    def fmt(v, suffix=""):
        return "—" if v is None else f"{v}{suffix}"

    md = []
    md.append(f"# 美股盤後分析報告（數據截至 {data_date} 收盤）\n")
    md.append(f"產生日：{TODAY}（台北時間）｜標的 40 檔（A 池 9、 B 池 23、 C 池 5、 D 池 3）｜價格為還原除權息收盤價\n")
    md.append("## 一、大盤水位與防禦訊號\n")
    for t in ["VOO", "QQQM", "SGOV", "BOXX", "TLT"]:
        m = market[t]
        pos = "站上 200MA" if m["above_ma200"] else ("跌破 200MA" if m["above_ma200"] is False else "無 200MA 資料")
        md.append(f"- **{t}**：收 {fmt(m['price'])}，單日 {fmt(m['chg_1d_pct'], '%')}，距 200MA {fmt(m['ma200_dev_pct'], '%')}（{pos}），"
                  f"距 52 週高點 {fmt(m['dd_52w_pct'], '%')}，1Y Sharpe {fmt(m['sharpe_1y'])}")
    md.append(f"\n**股票總倉位水位：{market['equity_exposure_pct']}%** — {market['equity_exposure_note']}\n")

    def table(pool, title):
        md.append(f"## {title}\n")
        md.append("| 標的 | 訊號 | 收盤價 | 單日% | 1Y Sharpe | 距200MA% | 距52W高% | RSI14 | 綜合評分 | Trailing P/E | Forward P/E | PEG | Fwd vs Trail% | ROE% | 營收YoY% | 判定理由 |")
        md.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        items = [rows[t] for t in pool if "error" not in rows[t]]
        # A/B 池依綜合評分，C/D 池依 1Y Sharpe 排序
        def sort_key(r):
            s = r.get("composite_score")
            if s is not None:
                return -s
            sh = r.get("sharpe_1y")
            return -(sh if sh is not None else -99)
        items.sort(key=sort_key)
        for r in items:
            md.append(f"| {r['ticker']} | {r['grade']} | {fmt(r['price'])} | {fmt(r['chg_1d_pct'])} | {fmt(r.get('sharpe_1y'))} | "
                      f"{fmt(r.get('ma200_dev_pct'))} | {fmt(r.get('dd_52w_pct'))} | {fmt(r.get('rsi14'))} | "
                      f"{fmt(r.get('composite_score'))} | {fmt(r.get('trailing_pe'))} | {fmt(r.get('forward_pe'))} | "
                      f"{fmt(r.get('peg'))} | {fmt(r.get('fwd_vs_trail_pct'))} | {fmt(r.get('roe_pct'))} | "
                      f"{fmt(r.get('revenue_yoy_pct'))} | {r['grade_reason']} |")
        for t in pool:
            if "error" in rows[t]:
                md.append(f"| {t} | － | 資料缺失：{rows[t]['error']} |")
        md.append("")
    table(POOL_A, "二、數據總表 — A 池：核心原型 ETF（依綜合評分排序）")
    table(POOL_B, "三、數據總表 — B 池：主流原型個股（依綜合評分排序）")
    table(POOL_D, "四、數據總表 — D 池：防禦避風港")
    table(POOL_C, "五、數據總表 — C 池：高波動／衛星觀察池（不適用 P/E，獨立評估）")

    stars = [r for t, r in rows.items() if r.get("grade") == "★"]
    stars.sort(key=lambda r: -(r.get("composite_score") or -99))
    md.append("## 六、今日最推薦購入標的（★，依綜合評分排序）\n")
    if not stars:
        md.append("今日無符合 ★ 全部條件之標的。\n")
    for r in stars[:5]:
        md.append(f"- **{r['ticker']}**（收 {r['price']}，{r['grade_reason']}）："
                  f"1Y Sharpe {fmt(r.get('sharpe_1y'))}，距 200MA {fmt(r.get('ma200_dev_pct'), '%')}，"
                  f"距 52 週高點 {fmt(r.get('dd_52w_pct'), '%')}，RSI {fmt(r.get('rsi14'))}；"
                  + (f"Trailing P/E {fmt(r.get('trailing_pe'))}、Forward P/E {fmt(r.get('forward_pe'))}（{fmt(r.get('fwd_vs_trail_pct'), '%')}）、"
                     f"PEG {fmt(r.get('peg'))}、ROE {fmt(r.get('roe_pct'), '%')}、營收 YoY {fmt(r.get('revenue_yoy_pct'), '%')}；" if r["ticker"] in POOL_B else "")
                  + "建議分 2–3 批佈局、每批間隔 1–2 週或逢回測 200MA／月線加碼，單一標的勿超過總倉位 15%。")
    md.append("")
    md.append("## 七、C 池衛星標的快評（總倉位上限 15%）\n")
    for t in POOL_C:
        r = rows[t]
        if "error" in r:
            md.append(f"- **{t}**：資料缺失（{r['error']}）。")
            continue
        md.append(f"- **{t}**：收 {r['price']}，單日 {fmt(r['chg_1d_pct'], '%')}，1Y Sharpe {fmt(r.get('sharpe_1y'))}，"
                  f"距 200MA {fmt(r.get('ma200_dev_pct'), '%')}，距 52 週高點 {fmt(r.get('dd_52w_pct'), '%')}，RSI {fmt(r.get('rsi14'))}，"
                  f"60 日年化波動 {fmt(r.get('vol60_ann_pct'), '%')}。{r['grade_reason']}")
    md.append("")
    avoid = [r for t, r in rows.items() if r.get("grade") == "▼"]
    md.append("## 八、今日應避開或觀望名單（▼）\n")
    if not avoid:
        md.append("今日無 ▼ 標的。\n")
    for r in avoid:
        md.append(f"- **{r['ticker']}**：{r['grade_reason']}（收 {r['price']}，1Y Sharpe {fmt(r.get('sharpe_1y'))}，距 200MA {fmt(r.get('ma200_dev_pct'), '%')}，RSI {fmt(r.get('rsi14'))}）。")
    md.append("")
    md.append("## 九、資料與方法說明\n")
    md.append(f"- 數據日期：{data_date} 收盤；基本面為 yfinance 當下最新值，僅供當日判讀，**不**用於歷史回測。{delay_note}")
    md.append(f"- 基本面完全抓不到的標的：{failed_info if failed_info else '無'}。")
    md.append(f"- ★／▲／▼ 規則見腳本 daily_us_stock_report.py；{rf_note}。")
    md.append("- 本報告為量化掃描結果，非投資建議；槓桿 ETF 已全數排除。")

    md_path = os.path.join(OUT_DIR, f"daily_report_{TODAY}.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    # ---- 8. HTML 報告（儀表板，見 daily_html.py）----
    from daily_html import build_dashboard_html
    html_str = build_dashboard_html(
        data_date=data_date, today=TODAY, market=market, rows=rows,
        pool_a=POOL_A, pool_b=POOL_B, pool_c=POOL_C, pool_d=POOL_D,
        stars=stars, avoid=avoid, delay_note=delay_note, failed_info=failed_info,
        rf_note=rf_note,
    )
    html_path = os.path.join(OUT_DIR, f"daily_report_{TODAY}.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_str)

    print(f"JSON：{os.path.join(OUT_DIR, 'daily_report.json')}")
    print(f"MD：{md_path}")
    print(f"HTML：{html_path}")
    print(f"★ {len(stars)} 檔：{[r['ticker'] for r in stars]}")
    print(f"▲ {sum(1 for r in rows.values() if r.get('grade') == '▲')} 檔；▼ {len(avoid)} 檔：{[r['ticker'] for r in avoid]}")
    print(f"基本面缺失：{failed_info}")


if __name__ == "__main__":
    main()
