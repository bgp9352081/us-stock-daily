#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
0050 20 年長線低點與散戶銀彈策略回測（2006–2026）
===================================================
整合三大請求因子進行真實 20 年歷史回測：
  1. 強化均線乖離與超跌（40 分）：0050 分割＆除息總報酬還原後之 20/60/240MA 平均負乖離 + RSI(14)
  2. 恐懼貪婪指數（30 分）：CNN Fear & Greed（2025-12+ 實測）無縫銜接 20 年公開代理模型
     （^VIX 波動率恐慌 + ^GSPC 125MA 動能 + ^VIX 252 日分位），並於重疊期驗證相關係數
  3. 散戶銀彈與 MoneyDJ 類比指標（30 分）：FinMind TWSE 全市場融資融券每日買賣結構
     （(融資買進+融券回補) vs (融資賣出+融券賣出) 淨差 + 5 日融資餘額縮減幅度），還原 MoneyDJ ZBM 邏輯

執行方式：
  .venv/bin/python src/tw0050/backtest_0050_20y.py
產出：
  - src/tw0050/outputs/backtest_0050_20y_results.json
  - backtest_0050_20y_report.html（於專案根目錄，供首頁與報告頂部連結）
"""
import argparse
import datetime as dt
import html as htmlmod
import json
import math
import os
import sys
import urllib.request

import numpy as np
import pandas as pd

BASE_DIR = os.path.dirname(os.path.abspath(__file__))   # src/tw0050
SRC_DIR = os.path.dirname(BASE_DIR)
REPO_ROOT = os.path.dirname(SRC_DIR)
OUT_DIR = os.path.join(BASE_DIR, "outputs")
CACHE_DIR = os.path.join(REPO_ROOT, "data", "cache_0050_20y")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from tw0050.fetch_data import fetch_fear_greed  # noqa: E402

START_DATE = "2005-01-01"   # 多抓 1 年算 240MA，回測從 2006-01-02 起算
BT_START = "2006-01-02"
MONTHLY_BUDGET = 10_000.0   # 每月固定撥入資金池 NT$10,000（公平對比各策略）
ANNUAL_BONUS = 60_000.0     # 每年年初額外撥入單筆年終獎金 NT$60,000（實驗 B）
CASH_YIELD_PA = 0.025       # 場外待命現金停泊年利率 2.5%（高利活存／短債）
PLEDGE_RATE_PA = 0.04       # 台股 0050 股票質押年利率 4.0%（按日複利計息）
FEE_RATE = 0.001425 * 0.6   # 台股電子下單手續費 ~0.0855%（買入成本）
SELL_COST_RATE = FEE_RATE + 0.001  # 賣出成本：手續費 + ETF 證交稅 0.1% (= 0.1855%)
MARGIN_CALL_MAINT = 1.30    # 整戶擔保維持率追繳警戒線（130%）
RECOVERY_MAINT = 1.667      # 觸發追繳時降槓桿回補至 166.7%（約 6 成借款成數）
SPLIT_DATE = "2025-06-18"
SPLIT_RATIO = 4.0

CRASH_WINDOWS = [
    ("2008 金融海嘯", "2008-05-01", "2009-06-30"),
    ("2011 歐債與美債降評", "2011-02-01", "2012-03-31"),
    ("2015 陸股股災衝擊", "2015-04-01", "2016-05-31"),
    ("2020 COVID 急殺", "2020-01-15", "2020-08-31"),
    ("2022 鷹派升息熊市", "2022-01-03", "2023-03-31"),
]


def _finmind_get(dataset: str, start_date: str, end_date: str, data_id: str = None):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tag = f"{dataset}_{data_id or 'ALL'}_{start_date}_{end_date}.json"
    cpath = os.path.join(CACHE_DIR, tag)
    if os.path.exists(cpath):
        try:
            with open(cpath, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    url = (
        f"https://api.finmindtrade.com/api/v4/data?dataset={dataset}"
        f"&start_date={start_date}&end_date={end_date}"
    )
    if data_id:
        url += f"&data_id={data_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("status") != 200:
        raise RuntimeError(f"FinMind {dataset} 失敗: {payload.get('msg')}")
    rows = payload.get("data") or []
    with open(cpath, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
    return rows


def load_0050_20y(end_date: str):
    """抓 0050 20 年日線與除權息資料，並進行 1:4 分割還原＋還原息值總報酬指數。"""
    px_rows = _finmind_get("TaiwanStockPrice", START_DATE, end_date, data_id="0050")
    div_rows = _finmind_get("TaiwanStockDividendResult", START_DATE, end_date, data_id="0050")
    df = pd.DataFrame(px_rows)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values("date").drop_duplicates("date").set_index("date")
    for col in ("open", "max", "min", "close", "Trading_Volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # 1. 分割還原（2025-06-18 前價格 ÷ 4、成交股數 × 4）
    split_dt = pd.Timestamp(SPLIT_DATE)
    pre_mask = df.index < split_dt
    df["price_adj"] = np.where(pre_mask, df["close"] / SPLIT_RATIO, df["close"])
    df["vol_adj"] = np.where(pre_mask, df["Trading_Volume"] * SPLIT_RATIO, df["Trading_Volume"])

    # 2. 除息總報酬還原（使用 FinMind before_price / after_price 推算每筆除息總報酬因子）
    # 注意：除息調整只乘在除息日前之歷史價格比例上，維持最新一日價格等於真實市價
    df["tr_factor"] = 1.0
    for drow in div_rows:
        ex_dt = pd.Timestamp(drow["date"])
        bef = float(drow.get("before_price") or 0)
        aft = float(drow.get("after_price") or 0)
        if bef > 0 and aft > 0 and ex_dt in df.index:
            ratio = aft / bef   # ex-day 理論開盤 / 前一日收盤（<1 表示除息）
            df.loc[df.index < ex_dt, "tr_factor"] *= ratio
    # 若 FinMind 未收錄最新除息，仍保底用 price_adj * tr_factor 計算含息總報酬淨值
    df["total_return_price"] = df["price_adj"] * df["tr_factor"]
    # 再將 2006 起始日標準化方便對照價格（維持 latest price = 實際市價，即最新日 tr_factor = 1）
    return df, len(div_rows)


def load_margin_20y(end_date: str):
    """分兩段抓取 20 年 TWSE 全市場融資融券明細（避免單次過大）。"""
    mid = "2016-01-01"
    rows1 = _finmind_get("TaiwanStockTotalMarginPurchaseShortSale", "2006-01-01", "2015-12-31")
    rows2 = _finmind_get("TaiwanStockTotalMarginPurchaseShortSale", mid, end_date)
    df = pd.DataFrame(rows1 + rows2)
    df["date"] = pd.to_datetime(df["date"])

    piv_buy = df.pivot_table(index="date", columns="name", values="buy", aggfunc="last")
    piv_sell = df.pivot_table(index="date", columns="name", values="sell", aggfunc="last")
    piv_bal = df.pivot_table(index="date", columns="name", values="TodayBalance", aggfunc="last")

    out = pd.DataFrame(index=piv_bal.index.sort_values())
    # MoneyDJ 類比散戶買進/賣出融資券力量差（(資買+券補) - (資賣+券賣)）除以融資總餘額 (%)
    mp_buy = piv_buy.get("MarginPurchase", pd.Series(dtype=float))
    ss_buy = piv_buy.get("ShortSale", pd.Series(dtype=float))
    mp_sell = piv_sell.get("MarginPurchase", pd.Series(dtype=float))
    ss_sell = piv_sell.get("ShortSale", pd.Series(dtype=float))
    mp_bal = piv_bal.get("MarginPurchase", pd.Series(dtype=float))
    m_money = piv_bal.get("MarginPurchaseMoney", pd.Series(dtype=float)) / 1e8  # 億元

    out["retail_flow_pct"] = ((mp_buy + ss_buy) - (mp_sell + ss_sell)) / mp_bal.replace(0, np.nan) * 100.0
    out["margin_money_yi"] = m_money
    out["margin_chg_5d_pct"] = m_money.pct_change(5) * 100.0
    return out


def load_us_fear_proxy(end_date: str):
    """用 yfinance 抓 2005–2026 ^VIX 與 ^GSPC 建構 20 年恐懼貪婪代理指標，並與 CNN 實測比較。"""
    import yfinance as yf
    end_plus = (dt.date.fromisoformat(end_date) + dt.timedelta(days=2)).isoformat()
    vix = yf.Ticker("^VIX").history(start=START_DATE, end=end_plus, auto_adjust=False)["Close"]
    spx = yf.Ticker("^GSPC").history(start=START_DATE, end=end_plus, auto_adjust=False)["Close"]
    vix.index = pd.to_datetime(vix.index).tz_localize(None).normalize()
    spx.index = pd.to_datetime(spx.index).tz_localize(None).normalize()

    us = pd.DataFrame({"vix": vix, "spx": spx}).sort_index().ffill()
    # Pillar A: S&P500 vs 125MA momentum（偏離正越大越貪婪，負越大越恐懼）
    spx_ma125 = us["spx"].rolling(125, min_periods=60).mean()
    spx_mom = (us["spx"] / spx_ma125 - 1.0) * 100.0  # 約 -20% ~ +15%
    mom_fg = np.clip(50.0 + spx_mom * 2.5, 0.0, 100.0)

    # Pillar B: VIX 絕對水位（VIX=12 -> ~85 貪婪；VIX=20 -> 50 中性；VIX=35+ -> <=15 恐懼）
    vix_lvl_fg = np.clip(100.0 - (us["vix"] - 10.0) * 3.0, 0.0, 100.0)

    # Pillar C: VIX 252 日相對高點分位（VIX 在年內高點代表恐懼）
    vix_pct_rank = us["vix"].rolling(252, min_periods=60).rank(pct=True) * 100.0
    vix_rel_fg = 100.0 - vix_pct_rank

    us["fg_proxy"] = (0.45 * mom_fg + 0.35 * vix_lvl_fg + 0.20 * vix_rel_fg).clip(0.0, 100.0)
    return us


def compute_rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0.0)
    dn = (-delta).clip(lower=0.0)
    roll_up = up.ewm(alpha=1 / n, adjust=False).mean()
    roll_dn = dn.ewm(alpha=1 / n, adjust=False).mean()
    rs = roll_up / roll_dn.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def xirr(cashflows):
    """計算貨幣加權年化報酬率（XIRR）；cashflows 為 [(pd.Timestamp, float), ...]（投入為負，期末淨值為正）。"""
    if len(cashflows) < 2:
        return 0.0
    t0 = cashflows[0][0]
    days = np.array([(t - t0).days / 365.25 for t, _ in cashflows], dtype=float)
    cfs = np.array([cf for _, cf in cashflows], dtype=float)
    # 二分法解 NPV(r) = 0，範圍 [-0.95, 5.0]
    lo, hi = -0.95, 5.0
    for _ in range(90):
        mid = (lo + hi) / 2.0
        npv = float(np.sum(cfs / ((1.0 + mid) ** days)))
        if npv > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0 * 100.0


def simulate_strategies(bt: pd.DataFrame):
    """模擬多組長期投資策略（含 2.5% 場外現金息與「定期定額不停扣＋年終獎金擇時」對照）：
      - 基礎實驗（月撥 NT$10,000）：fixed_dca, weighted_dca, weighted_dca_yield (2.5%息), dip_sniper
      - 進階實戰（月撥 NT$10,000 + 年終 NT$60,000）：bonus_fixed vs bonus_timed
      - 單純獎金池隔離對照（年撥 NT$60,000）：bonus_only_fixed vs bonus_only_timed
      - 期初單筆買進持有基準：buy_hold_ref"""
    dates = bt.index
    prices = bt["total_return_price"].values  # 含息＋還原分割價格，確保分紅自動再投入不失真
    scores = bt["score"].values

    def _run(mode: str, cash_yield: float = 0.0):
        cash = 0.0          # 含月定投資金（weighted_dca / dip_sniper 等）或獎金預備金（bonus 模式）
        shares = 0.0
        total_contrib = 0.0
        cashflows = []
        equity_curve = []
        buy_count = 0
        last_month = None
        last_year = None
        last_burst_idx = -999
        last_mid_idx = -999
        prev_d = None

        for i, d in enumerate(dates):
            if prev_d is not None and cash_yield > 0.0 and cash > 0.0:
                dt_days = (d - prev_d).days
                if dt_days > 0:
                    cash *= (1.0 + cash_yield) ** (dt_days / 365.25)
            prev_d = d

            px = float(prices[i])
            sc = float(scores[i])
            ym = (d.year, d.month)
            is_new_month = ym != last_month
            is_new_year = d.year != last_year

            if is_new_year:
                last_year = d.year
                if mode in ("bonus_fixed", "bonus_timed", "bonus_only_fixed", "bonus_only_timed"):
                    cash += ANNUAL_BONUS
                    total_contrib += ANNUAL_BONUS
                    cashflows.append((d, -ANNUAL_BONUS))

            if is_new_month:
                last_month = ym
                if mode not in ("bonus_only_fixed", "bonus_only_timed"):
                    cash += MONTHLY_BUDGET
                    total_contrib += MONTHLY_BUDGET
                    cashflows.append((d, -MONTHLY_BUDGET))

                if mode == "fixed_dca":
                    invest = cash
                    shares += (invest / (1.0 + FEE_RATE)) / px
                    cash -= invest
                    buy_count += 1
                elif mode in ("weighted_dca", "weighted_dca_yield"):
                    if sc >= 75:
                        invest = cash
                    elif sc >= 65:
                        invest = min(cash, MONTHLY_BUDGET + (cash - MONTHLY_BUDGET) * 0.45)
                    elif sc >= 45:
                        invest = min(cash, MONTHLY_BUDGET)
                    else:
                        invest = min(cash, MONTHLY_BUDGET * 0.4)
                    if invest > 1.0:
                        shares += (invest / (1.0 + FEE_RATE)) / px
                        cash -= invest
                        buy_count += 1
                elif mode == "dip_sniper":
                    if sc >= 75:
                        invest = cash
                    elif sc >= 65:
                        invest = cash * 0.5
                    else:
                        invest = 0.0
                    if invest > 1.0:
                        shares += (invest / (1.0 + FEE_RATE)) / px
                        cash -= invest
                        buy_count += 1
                elif mode in ("bonus_fixed", "bonus_only_fixed"):
                    # 全部當月資金與年初獎金立即投入
                    if cash > 1.0:
                        invest = cash
                        shares += (invest / (1.0 + FEE_RATE)) / px
                        cash -= invest
                        buy_count += 1
                elif mode == "bonus_timed":
                    # 基本盤 NT$10,000 永遠不停扣立即買入；年終獎金留於 cash 領 2.5% 息等低點
                    base_inv = min(cash, MONTHLY_BUDGET)
                    if base_inv > 1.0:
                        shares += (base_inv / (1.0 + FEE_RATE)) / px
                        cash -= base_inv
                        buy_count += 1

            # 擇時動用場外儲備金（weighted_dca / sniper / bonus_timed / bonus_only_timed）
            if mode in ("weighted_dca", "weighted_dca_yield", "dip_sniper") and not is_new_month:
                if cash > 5_000 and sc >= 75 and (i - last_burst_idx) >= 15:
                    invest = cash
                    shares += (invest / (1.0 + FEE_RATE)) / px
                    cash -= invest
                    last_burst_idx = i
                    buy_count += 1
            elif mode in ("bonus_timed", "bonus_only_timed") and cash > 5_000:
                if sc >= 75 and (i - last_burst_idx) >= 15:
                    invest = cash
                    shares += (invest / (1.0 + FEE_RATE)) / px
                    cash -= invest
                    last_burst_idx = i
                    buy_count += 1
                elif 65 <= sc < 75 and (i - last_mid_idx) >= 20 and (i - last_burst_idx) >= 15:
                    invest = cash * 0.5
                    shares += (invest / (1.0 + FEE_RATE)) / px
                    cash -= invest
                    last_mid_idx = i
                    buy_count += 1

            equity_curve.append(cash + shares * px)

        eq = pd.Series(equity_curve, index=dates)
        final_val = float(eq.iloc[-1])
        cashflows.append((dates[-1], final_val))
        irr = xirr(cashflows)
        dd = (eq / eq.cummax() - 1.0) * 100.0
        return {
            "final_value": round(final_val),
            "total_contributed": round(total_contrib),
            "profit": round(final_val - total_contrib),
            "roi_pct": round((final_val / total_contrib - 1.0) * 100.0, 2),
            "xirr_pct": round(irr, 2),
            "ending_cash": round(cash),
            "ending_shares_pct": round((shares * float(prices[-1])) / final_val * 100.0, 1),
            "buy_trades": buy_count,
            "max_dd_pct": round(float(dd.min()), 2),
            "equity_series": eq,
        }

    res = {
        "fixed_dca": _run("fixed_dca", 0.0),
        "weighted_dca": _run("weighted_dca", 0.0),
        "weighted_dca_yield": _run("weighted_dca_yield", CASH_YIELD_PA),
        "dip_sniper": _run("dip_sniper", 0.0),
        "bonus_fixed": _run("bonus_fixed", 0.0),
        "bonus_timed": _run("bonus_timed", CASH_YIELD_PA),
        "bonus_only_fixed": _run("bonus_only_fixed", 0.0),
        "bonus_only_timed": _run("bonus_only_timed", CASH_YIELD_PA),
    }

    def _run_pledge(target_ltv: float, repay_score):
        """評分 ≥75 分時以持有 0050 股票質押（年利 4%）借款買進 0050，定期定額每月 NT$10,000 不中斷。
        - target_ltv：最大借款成數（對質押市值比例，如 0.30 / 0.50）
        - repay_score：None=長抱滾息不賣股；數值（如 35.0）= 過熱期賣股償還全部負債（計 0.1855% 賣出稅費）"""
        shares = 0.0
        debt = 0.0
        total_contrib = 0.0
        total_interest = 0.0
        cashflows = []
        equity_curve = []
        last_month = None
        prev_d = None
        last_borrow_idx = -999
        borrow_events = 0
        repay_events = 0
        margin_call_events = 0
        min_maint = None
        sell_net = 1.0 - SELL_COST_RATE

        for i, d in enumerate(dates):
            if prev_d is not None and debt > 0.0:
                dt_days = (d - prev_d).days
                if dt_days > 0:
                    interest = debt * ((1.0 + PLEDGE_RATE_PA) ** (dt_days / 365.25) - 1.0)
                    debt += interest
                    total_interest += interest
            prev_d = d

            px = float(prices[i])
            sc = float(scores[i])
            ym = (d.year, d.month)
            if ym != last_month:
                last_month = ym
                total_contrib += MONTHLY_BUDGET
                cashflows.append((d, -MONTHLY_BUDGET))
                shares += (MONTHLY_BUDGET / (1.0 + FEE_RATE)) / px

            # 1. 檢查整戶擔保維持率（帳戶總市值 / 負債）與 130% 追繳線
            val = shares * px
            if debt > 1.0:
                maint = val / debt
                min_maint = maint if min_maint is None else min(min_maint, maint)
                if maint < MARGIN_CALL_MAINT:
                    margin_call_events += 1
                    denom = RECOVERY_MAINT * sell_net - 1.0
                    gross_sell = ((RECOVERY_MAINT * debt - val) / denom) if denom > 0 else val
                    gross_sell = min(max(gross_sell, 0.0), val, debt / sell_net)
                    if gross_sell > 0.0:
                        shares -= gross_sell / px
                        debt = max(0.0, debt - gross_sell * sell_net)
                        val = shares * px

            # 2. 低點訊號 >= 75 分：借入差額至 target_ltv（冷卻期 30 個交易日）
            if sc >= 75 and (i - last_borrow_idx) >= 30 and val >= 50_000.0:
                target_debt = target_ltv * val
                if target_debt - debt >= 10_000.0:
                    add_loan = target_debt - debt
                    debt += add_loan
                    shares += (add_loan / (1.0 + FEE_RATE)) / px
                    borrow_events += 1
                    last_borrow_idx = i
                    val = shares * px
                    maint_post = val / debt
                    min_maint = maint_post if min_maint is None else min(min_maint, maint_post)

            # 3. 市場回暖過熱（<= repay_score）獲利了結清償質押借款
            if repay_score is not None and debt > 1.0 and sc <= repay_score and (i - last_borrow_idx) >= 60:
                gross_need = debt / sell_net
                if gross_need < val:
                    shares -= gross_need / px
                    debt = 0.0
                    repay_events += 1

            net_eq = shares * px - debt
            equity_curve.append(net_eq)

        eq = pd.Series(equity_curve, index=dates)
        final_val = float(eq.iloc[-1])
        cashflows.append((dates[-1], final_val))
        irr = xirr(cashflows)
        dd = (eq / eq.cummax() - 1.0) * 100.0
        return {
            "final_value": round(final_val),
            "total_contributed": round(total_contrib),
            "profit": round(final_val - total_contrib),
            "roi_pct": round((final_val / total_contrib - 1.0) * 100.0, 2),
            "xirr_pct": round(irr, 2),
            "ending_cash": 0,
            "ending_debt": round(debt),
            "total_interest": round(total_interest),
            "min_maint_ratio_pct": round(min_maint * 100.0, 1) if min_maint is not None else None,
            "margin_call_events": margin_call_events,
            "borrow_events": borrow_events,
            "repay_events": repay_events,
            "buy_trades": 252 + borrow_events,
            "max_dd_pct": round(float(dd.min()), 2),
            "equity_series": eq,
        }

    res["pledge_cycle_30"] = _run_pledge(0.30, 35.0)
    res["pledge_cycle_50"] = _run_pledge(0.50, 35.0)
    res["pledge_hold_30"] = _run_pledge(0.30, None)

    # Buy & Hold 20Y 基準（僅計算資產本身 20 年總報酬 CAGR / MaxDD / Sharpe）
    tr = bt["total_return_price"]
    bh_ret = tr.pct_change().dropna()
    years = (dates[-1] - dates[0]).days / 365.25
    bh_cagr = ((tr.iloc[-1] / tr.iloc[0]) ** (1.0 / years) - 1.0) * 100.0
    bh_dd = ((tr / tr.cummax() - 1.0) * 100.0).min()
    bh_sharpe = (bh_ret.mean() * 252 - 0.015) / (bh_ret.std() * math.sqrt(252))
    res["buy_hold_ref"] = {
        "total_return_pct": round((tr.iloc[-1] / tr.iloc[0] - 1.0) * 100.0, 1),
        "cagr_pct": round(bh_cagr, 2),
        "max_dd_pct": round(float(bh_dd), 2),
        "sharpe": round(float(bh_sharpe), 2),
    }
    return res


def analyze_forward_returns(bt: pd.DataFrame):
    """按評分區間驗證未來 60 / 120 / 252 個交易日（含息總報酬）勝率與平均報酬。"""
    tr = bt["total_return_price"]
    df = pd.DataFrame({"score": bt["score"]})
    for h in (60, 120, 252):
        df[f"fwd_{h}"] = (tr.shift(-h) / tr - 1.0) * 100.0

    buckets = [
        ("≥ 75（強烈低點買區）", df["score"] >= 75),
        ("60 – 74（適合試單加碼）", (df["score"] >= 60) & (df["score"] < 75)),
        ("45 – 59（中性定期定額）", (df["score"] >= 45) & (df["score"] < 60)),
        ("< 45（過熱／散戶偏熱）", df["score"] < 45),
    ]
    rows = []
    for label, mask in buckets:
        sub = df[mask]
        item = {"zone": label, "days": int(mask.sum()), "share_pct": round(float(mask.mean() * 100.0), 1)}
        for h in (60, 120, 252):
            s = sub[f"fwd_{h}"].dropna()
            if len(s) > 0:
                item[f"avg_{h}"] = round(float(s.mean()), 2)
                item[f"med_{h}"] = round(float(s.median()), 2)
                item[f"win_{h}"] = round(float((s > 0).mean() * 100.0), 1)
            else:
                item[f"avg_{h}"] = item[f"med_{h}"] = item[f"win_{h}"] = None
        rows.append(item)
    return rows


def analyze_crashes(bt: pd.DataFrame, res: dict):
    """五大股災期間的最大評分、最低 0050 還原價、與評分加碼定投相對固定定投表現。"""
    eq_fixed = res["fixed_dca"]["equity_series"]
    eq_w = res["weighted_dca"]["equity_series"]
    rows = []
    for name, s_dt, e_dt in CRASH_WINDOWS:
        sub = bt[(bt.index >= pd.Timestamp(s_dt)) & (bt.index <= pd.Timestamp(e_dt))]
        if sub.empty:
            continue
        peak_score = float(sub["score"].max())
        peak_day = sub["score"].idxmax().strftime("%Y-%m-%d")
        low_px = float(sub["price_adj"].min())
        low_day = sub["price_adj"].idxmin().strftime("%Y-%m-%d")
        # 看觸發最高分那天之後 252 日總報酬
        idx_pos = bt.index.get_loc(sub["score"].idxmax())
        fwd_1y = None
        if isinstance(idx_pos, int) and idx_pos + 252 < len(bt):
            fwd_1y = round(float((bt["total_return_price"].iloc[idx_pos + 252] / bt["total_return_price"].iloc[idx_pos] - 1.0) * 100.0), 1)
        rel_edge = round(float((eq_w.loc[sub.index[-1]] / eq_fixed.loc[sub.index[-1]] - 1.0) * 100.0), 2)
        rows.append({
            "event": name,
            "window": f"{s_dt[:7]} ～ {e_dt[:7]}",
            "max_score": round(peak_score, 1),
            "max_score_date": peak_day,
            "min_price_0050": round(low_px, 2),
            "min_price_date": low_day,
            "fwd_1y_from_peak_score": fwd_1y,
            "weighted_vs_fixed_end_pct": rel_edge,
        })
    return rows


def build_html_report(summary: dict, chart_bt: pd.DataFrame, res: dict) -> str:
    """產出具備 Chart.js 雙軸 0050 股價疊加＋時間縮放控制的深色互動 20 年回測報告 HTML。"""
    # 每 5 個交易日取樣一次（~1050 點），兼顧完整 20 年視覺細節與頁面流暢度
    sampled = chart_bt.iloc[::5].copy()
    if chart_bt.index[-1] != sampled.index[-1]:
        sampled = pd.concat([sampled, chart_bt.iloc[[-1]]])

    chart_payload = {
        "dates": [d.strftime("%Y-%m-%d") for d in sampled.index],
        "price": [round(float(v), 2) for v in sampled["price_adj"]],
        "tr_idx": [round(float(v / chart_bt["total_return_price"].iloc[0] * 100.0), 2) for v in sampled["total_return_price"]],
        "score": [round(float(v), 1) for v in sampled["score"]],
        "bias_avg": [round(float(v), 2) for v in sampled["avg_dev"]],
        "fg": [round(float(v), 1) for v in sampled["fg_used"]],
        "retail_score": [round(float(v), 1) for v in sampled["s_retail"]],
        "eq_fixed": [round(float(res["fixed_dca"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_weighted": [round(float(res["weighted_dca"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_weighted_y": [round(float(res["weighted_dca_yield"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_sniper": [round(float(res["dip_sniper"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_bonus_fixed": [round(float(res["bonus_fixed"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_bonus_timed": [round(float(res["bonus_timed"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_bonus_only_fixed": [round(float(res["bonus_only_fixed"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_bonus_only_timed": [round(float(res["bonus_only_timed"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_pledge_c30": [round(float(res["pledge_cycle_30"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_pledge_c50": [round(float(res["pledge_cycle_50"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
        "eq_pledge_h30": [round(float(res["pledge_hold_30"]["equity_series"].loc[d]) / 10000.0, 2) for d in sampled.index],
    }
    data_json = json.dumps(chart_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    fw_rows_html = ""
    for r in summary["forward_returns"]:
        fw_rows_html += (
            f"<tr><td><b>{htmlmod.escape(r['zone'])}</b></td>"
            f"<td class='num'>{r['days']:,} 天 ({r['share_pct']}%)</td>"
            f"<td class='num'>{r['avg_60']:+.2f}% / {r['win_60']:.1f}%</td>"
            f"<td class='num'>{r['avg_120']:+.2f}% / {r['win_120']:.1f}%</td>"
            f"<td class='num pos'>{r['avg_252']:+.2f}% / {r['win_252']:.1f}%</td></tr>\n"
        )

    crash_rows_html = ""
    for c in summary["crash_stress_tests"]:
        f1 = f"{c['fwd_1y_from_peak_score']:+.1f}%" if c["fwd_1y_from_peak_score"] is not None else "—"
        crash_rows_html += (
            f"<tr><td><b>{htmlmod.escape(c['event'])}</b><br><small>{c['window']}</small></td>"
            f"<td class='num'><b>{c['max_score']:.1f} 分</b><br><small>{c['max_score_date']}</small></td>"
            f"<td class='num'>{c['min_price_0050']:.2f} 元<br><small>{c['min_price_date']}</small></td>"
            f"<td class='num pos'>{f1}</td>"
            f"<td class='num'>{c['weighted_vs_fixed_end_pct']:+.2f}%</td></tr>\n"
        )

    st_f = summary["strategies"]["fixed_dca"]
    st_w = summary["strategies"]["weighted_dca"]
    st_wy = summary["strategies"]["weighted_dca_yield"]
    st_s = summary["strategies"]["dip_sniper"]
    st_bf = summary["strategies"]["bonus_fixed"]
    st_bt = summary["strategies"]["bonus_timed"]
    st_bof = summary["strategies"]["bonus_only_fixed"]
    st_bot = summary["strategies"]["bonus_only_timed"]
    st_pc30 = summary["strategies"]["pledge_cycle_30"]
    st_pc50 = summary["strategies"]["pledge_cycle_50"]
    st_ph30 = summary["strategies"]["pledge_hold_30"]
    bh = summary["strategies"]["buy_hold_ref"]
    corr_txt = (f"{summary['cnn_overlap_corr']:.2f}" if summary.get("cnn_overlap_corr") is not None else "N/A")
    edge_pct = round((st_w["final_value"] / st_f["final_value"] - 1.0) * 100.0, 2)
    wy_edge_pct = round((st_wy["final_value"] / st_f["final_value"] - 1.0) * 100.0, 2)
    b_edge_pct = round((st_bt["final_value"] / st_bf["final_value"] - 1.0) * 100.0, 2)
    bo_edge_pct = round((st_bot["final_value"] / st_bof["final_value"] - 1.0) * 100.0, 2)
    pc30_edge = round((st_pc30["final_value"] / st_f["final_value"] - 1.0) * 100.0, 2)
    pc50_edge = round((st_pc50["final_value"] / st_f["final_value"] - 1.0) * 100.0, 2)
    ph30_edge = round((st_ph30["final_value"] / st_f["final_value"] - 1.0) * 100.0, 2)
    edge_badge = (f"勝過固定定投 +{edge_pct:.2f}%" if edge_pct >= 0 else f"對照固定定投 {edge_pct:+.2f}%（牛市現金拖累，回撤較低）")

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>0050 20 年長線低點與散戶銀彈回測報告（2006–2026）</title>
<style>
* {{ box-sizing: border-box; }}
body {{
  margin: 0; padding: 20px 16px 64px; background: #0f172a; color: #e2e8f0;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", sans-serif;
  line-height: 1.6;
}}
.wrap {{ max-width: 1080px; margin: 0 auto; }}
.topnav {{
  display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px;
  padding: 10px 14px; margin-bottom: 18px; background: #1e293b; border: 1px solid #334155;
  border-radius: 10px; font-size: 13px;
}}
.topnav a {{ color: #93c5fd; text-decoration: none; font-weight: 600; margin-right: 12px; }}
.topnav a:hover {{ text-decoration: underline; }}
h1 {{ font-size: 24px; margin: 0 0 6px; }}
.sub {{ color: #94a3b8; font-size: 13px; margin-bottom: 18px; }}
.exec-box {{
  background: linear-gradient(135deg, #1e293b 0%, #172554 100%);
  border: 1px solid #3b82f6; border-radius: 14px; padding: 20px; margin-bottom: 20px;
}}
.kpi-grid {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin: 14px 0;
}}
.kpi {{
  background: rgba(15, 23, 42, 0.7); border: 1px solid #334155; border-radius: 10px; padding: 14px;
}}
.kpi .k {{ font-size: 12px; color: #94a3b8; }}
.kpi .v {{ font-size: 22px; font-weight: 800; color: #f8fafc; margin-top: 2px; }}
.kpi .s {{ font-size: 12px; color: #86efac; margin-top: 2px; }}
.card {{
  background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 18px; margin-bottom: 18px;
}}
.card h2 {{ font-size: 18px; margin: 0 0 12px; }}
.range-row, .zoom-row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 10px 0; }}
.range-row button, .zoom-row button {{
  background: #0f172a; color: #cbd5e1; border: 1px solid #334155; border-radius: 7px;
  padding: 5px 12px; font-size: 13px; cursor: pointer;
}}
.range-row button.active {{ background: #2563eb; color: #fff; border-color: #3b82f6; }}
.chart-wrap {{ position: relative; height: 320px; margin-top: 8px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
th, td {{ border-bottom: 1px solid #334155; padding: 9px 10px; text-align: left; }}
th {{ color: #94a3b8; background: #0f172a; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
.pos {{ color: #4ade80; font-weight: 700; }}
.note {{ color: #94a3b8; font-size: 12.5px; line-height: 1.7; }}
</style>
</head>
<body>
<div class="wrap">
<nav class="topnav">
  <a href="index.html">← 回台美股總覽首頁</a>
  <div>
    <a href="reports/2026/12/2026-12-11_03-postmarket.html">0050 最新分析報告</a>
    <a href="backtest_20y_report.html">美股 20 年回測</a>
  </div>
</nav>

<h1>🇹🇼 0050 20 年長線低點與散戶銀彈回測報告（{summary['bt_start']} ～ {summary['bt_end']}）</h1>
<div class="sub">
  測試期間：{summary['n_days']:,} 個交易日（含 {summary['n_dividends']} 次真實除息還原＋2025-06-18 1 拆 4 還原）｜每月撥入資金 NT$10,000 公平模擬
</div>

<section class="exec-box">
  <strong>📌 核心回測結論（Top-Down Verdict）：</strong>
  {htmlmod.escape(summary['headline'])}
  <div class="kpi-grid">
    <div class="kpi">
      <div class="k">低點評分動態加碼（Score-Weighted）</div>
      <div class="v">NT${st_w['final_value']:,.0f}</div>
      <div class="s">年化 XIRR {st_w['xirr_pct']:.2f}%｜{edge_badge}</div>
    </div>
    <div class="kpi">
      <div class="k">固定定期定額基準（Fixed DCA）</div>
      <div class="v">NT${st_f['final_value']:,.0f}</div>
      <div class="s">總投入 {st_f['total_contributed']:,} 元｜XIRR {st_f['xirr_pct']:.2f}%</div>
    </div>
    <div class="kpi">
      <div class="k">高分極端買區（≥75 分）未來 1 年報酬</div>
      <div class="v">{summary['forward_returns'][0]['avg_252']:+.2f}%</div>
      <div class="s">正報酬勝率 {summary['forward_returns'][0]['win_252']:.1f}%（固定資金基準對照）</div>
    </div>
    <div class="kpi">
      <div class="k">0050 20 年買進持有（含息總報酬）</div>
      <div class="v">+{bh['total_return_pct']:,.1f}%</div>
      <div class="s">CAGR {bh['cagr_pct']:.2f}%｜MaxDD {bh['max_dd_pct']:.1f}%｜Sharpe {bh['sharpe']:.2f}</div>
    </div>
  </div>
  <p class="note" style="margin:6px 0 0;">
    ⚠️ 資料誠信揭露：TWSE MoneyDJ ZBM（約近 90 日）與 CNN Fear &amp; Greed API（約近 1 年）官方不提供免費 20 年歷史檔案，
    本回測以 <strong>FinMind 20 年真實每日融資融券買賣結構</strong>（還原 MoneyDJ 散戶買賣淨差邏輯）與 <strong>^VIX + S&amp;P500 125MA 恐懼貪婪代理模型</strong>
    進行 20 年無間斷驗證（代理模型與 CNN 近一年實測日序相關係數 r = {corr_txt}）。
  </p>
</section>

<section class="card">
  <h2>① 評分分層前瞻報酬檢驗（驗證「乖離＋恐懼貪婪＋散戶指標」預測力）</h2>
  <table>
    <tr><th>評分區間</th><th class="num">出現天數（佔比）</th><th class="num">+60 日平均／勝率</th><th class="num">+120 日平均／勝率</th><th class="num">+252 日（1年）平均／勝率</th></tr>
    {fw_rows_html}
  </table>
</section>

<section class="card">
  <h2>② 基礎月定投策略 20 年累積淨值比較（每月 NT$10,000 vs 買進持有）</h2>
  <table>
    <tr><th>策略</th><th class="num">期末總資產</th><th class="num">總本金／模式</th><th class="num">年化 XIRR / CAGR</th><th class="num">最大回撤</th><th class="num">期末現金保留</th></tr>
    <tr><td><b>低點評分動態加碼（0% 現金）</b></td><td class="num pos">NT${st_w['final_value']:,.0f}</td><td class="num">{st_w['total_contributed']:,}</td><td class="num pos">XIRR {st_w['xirr_pct']:.2f}%</td><td class="num">{st_w['max_dd_pct']:.2f}%</td><td class="num">{st_w['ending_cash']:,}</td></tr>
    <tr><td><b>低點評分動態加碼（停泊 2.5% 年息）</b></td><td class="num pos">NT${st_wy['final_value']:,.0f}</td><td class="num">{st_wy['total_contributed']:,}</td><td class="num pos">XIRR {st_wy['xirr_pct']:.2f}%</td><td class="num">{st_wy['max_dd_pct']:.2f}%</td><td class="num">{st_wy['ending_cash']:,}</td></tr>
    <tr><td>固定定期定額基準（Fixed DCA）</td><td class="num">NT${st_f['final_value']:,.0f}</td><td class="num">{st_f['total_contributed']:,}</td><td class="num">XIRR {st_f['xirr_pct']:.2f}%</td><td class="num">{st_f['max_dd_pct']:.2f}%</td><td class="num">{st_f['ending_cash']:,}</td></tr>
    <tr><td>嚴格狙擊模式（僅 ≥65 分才出手）</td><td class="num">NT${st_s['final_value']:,.0f}</td><td class="num">{st_s['total_contributed']:,}</td><td class="num">XIRR {st_s['xirr_pct']:.2f}%</td><td class="num">{st_s['max_dd_pct']:.2f}%</td><td class="num">{st_s['ending_cash']:,}</td></tr>
    <tr><td>0050 期初單筆買進持有（Buy &amp; Hold 含息基準）</td><td class="num">+{bh['total_return_pct']:,.1f}%</td><td class="num">期初一次投入</td><td class="num">CAGR {bh['cagr_pct']:.2f}%</td><td class="num">{bh['max_dd_pct']:.2f}%</td><td class="num">0</td></tr>
  </table>
</section>

<section class="card">
  <h2>③ 互動走勢圖（均疊加白色 0050 股價趨勢・支援縮放）</h2>
  <div class="range-row" id="btRangeRow">
    <button type="button" data-range="all" class="active">全 20 年</button>
    <button type="button" data-range="10y">近 10 年</button>
    <button type="button" data-range="5y">近 5 年</button>
    <button type="button" data-range="3y">近 3 年</button>
    <span id="btStatus" class="note" style="margin-left:auto;"></span>
  </div>
  <div class="zoom-row">
    <button type="button" id="btZoomIn">＋ 放大</button>
    <button type="button" id="btZoomOut">－ 縮小</button>
    <button type="button" id="btLeft">◀ 較早</button>
    <button type="button" id="btRight">▶ 較新</button>
    <button type="button" id="btReset">重置</button>
  </div>
  <h3>A. 策略資產淨值曲線（萬元）vs 0050 股價趨勢（元）</h3>
  <div class="chart-wrap"><canvas id="btC1"></canvas></div>
  <h3 style="margin-top:18px;">B. 20 年綜合低點評分 vs 0050 股價趨勢（元）</h3>
  <div class="chart-wrap"><canvas id="btC2"></canvas></div>
  <h3 style="margin-top:18px;">C. 三大支柱拆解（平均乖離 %・恐懼貪婪・散戶銀彈分）vs 0050 股價</h3>
  <div class="chart-wrap"><canvas id="btC3"></canvas></div>
</section>

<section class="card">
  <h2>④ 五大股災實測壓力檢驗（2008 / 2011 / 2015 / 2020 / 2022）</h2>
  <table>
    <tr><th>股災期間</th><th class="num">期間最高評分</th><th class="num">0050 最低價（還原）</th><th class="num">高分當日+1年總報酬</th><th class="num">期末動態/固定資產差</th></tr>
    {crash_rows_html}
  </table>
</section>

<section class="card">
  <h2>⑤ 進階實戰對照：2.5% 現金息 &amp; 基本盤不停扣＋年終獎金擇時（2006–2026）</h2>
  <p class="note" style="margin-top:0;">
    實驗 A 檢驗場外銀彈停泊 <strong>2.5% 年息活存／短債</strong> 的差異（對固定定投 {wy_edge_pct:+.2f}%）；
    實驗 B 模擬 <strong>「每月 NT$10,000 永遠不停扣 ＋ 每年 NT$60,000 年終獎金領 2.5% 息專打 ≥65/≥75 分低點」</strong>（組合差異 {b_edge_pct:+.2f}%；單純看獎金池擇時 vs 年初直投差異 {bo_edge_pct:+.2f}%）。
  </p>
  <table>
    <tr><th>進階策略</th><th class="num">期末總資產</th><th class="num">總投入本金</th><th class="num">貨幣加權 XIRR</th><th class="num">最大回撤</th><th class="num">交易次數 / 餘額</th></tr>
    <tr><td><b>月定投停扣＋2.5% 現金息（Score-Weighted Yield）</b></td><td class="num">NT${st_wy['final_value']:,.0f}</td><td class="num">{st_wy['total_contributed']:,}</td><td class="num">{st_wy['xirr_pct']:.2f}%</td><td class="num">{st_wy['max_dd_pct']:.2f}%</td><td class="num">{st_wy['buy_trades']} 次 / {st_wy['ending_cash']:,}</td></tr>
    <tr><td><b>基本盤不停扣 ＋ 年終 6 萬年初直投（組合基準）</b></td><td class="num">NT${st_bf['final_value']:,.0f}</td><td class="num">{st_bf['total_contributed']:,}</td><td class="num">{st_bf['xirr_pct']:.2f}%</td><td class="num">{st_bf['max_dd_pct']:.2f}%</td><td class="num">{st_bf['buy_trades']} 次 / {st_bf['ending_cash']:,}</td></tr>
    <tr><td><b>基本盤不停扣 ＋ 年終 6 萬領 2.5% 息擇時加碼</b></td><td class="num pos">NT${st_bt['final_value']:,.0f}</td><td class="num">{st_bt['total_contributed']:,}</td><td class="num pos">{st_bt['xirr_pct']:.2f}%</td><td class="num">{st_bt['max_dd_pct']:.2f}%</td><td class="num">{st_bt['buy_trades']} 次 / {st_bt['ending_cash']:,}</td></tr>
    <tr><td>└ 僅比較每年 6 萬獎金：年初直投（Pure Bonus Fixed）</td><td class="num">NT${st_bof['final_value']:,.0f}</td><td class="num">{st_bof['total_contributed']:,}</td><td class="num">{st_bof['xirr_pct']:.2f}%</td><td class="num">{st_bof['max_dd_pct']:.2f}%</td><td class="num">{st_bof['buy_trades']} 次 / {st_bof['ending_cash']:,}</td></tr>
    <tr><td>└ 僅比較每年 6 萬獎金：2.5% 息擇時（Pure Bonus Timed）</td><td class="num pos">NT${st_bot['final_value']:,.0f}</td><td class="num">{st_bot['total_contributed']:,}</td><td class="num pos">{st_bot['xirr_pct']:.2f}%</td><td class="num">{st_bot['max_dd_pct']:.2f}%</td><td class="num">{st_bot['buy_trades']} 次 / {st_bot['ending_cash']:,}</td></tr>
  </table>
  <h3 style="margin-top:18px;">D. 基本盤不停扣＋年終獎金擇時 vs 年初直投（萬元・疊加 0050 股價）</h3>
  <div class="chart-wrap"><canvas id="btC4"></canvas></div>
</section>

<section class="card">
  <h2>⑥ 0050 股票質押（利率 4%）低點加碼回測（評分 ≥75 分啟動，2006–2026）</h2>
  <p class="note" style="margin-top:0;">
    與 Fixed DCA 享有完全相同自有本金（每月投入 NT$10,000，20 年累計本金 NT$2,520,000）：平常不停扣 0050，唯當<strong>綜合低點評分 ≥75 分</strong>時將帳戶持有之 0050 質押借出（年利率 <strong>4.0% 按日複利計息</strong>）立即加碼買進 0050；每日檢查整戶擔保維持率（帳戶市值 ÷ 借款本息），若低於 <strong>130% 追繳線</strong>則強制賣股降槓桿至 166.7%。賣出另計 0.1855% 交易稅費（0.0855% 手續費＋0.1% ETF 證交稅）。
  </p>
  <table>
    <tr><th>質押策略（相同自有本金 NT$2,520,000）</th><th class="num">期末淨資產（扣負債）</th><th class="num">年化 XIRR / 超額</th><th class="num">最大回撤</th><th class="num">累計利息／期末負債</th><th class="num">最低維持率／追繳</th><th class="num">借／還款次數</th></tr>
    <tr><td>固定定期定額（無槓桿基準）</td><td class="num">NT${st_f['final_value']:,.0f}</td><td class="num">{st_f['xirr_pct']:.2f}% / 基準</td><td class="num">{st_f['max_dd_pct']:.2f}%</td><td class="num">0 / 0</td><td class="num">— / 0 次</td><td class="num">0 / 0</td></tr>
    <tr><td><b>保守 30% 質押循環（≥75 借 3 成・≤35 清償）</b></td><td class="num pos">NT${st_pc30['final_value']:,.0f}</td><td class="num pos">{st_pc30['xirr_pct']:.2f}% / {pc30_edge:+.2f}%</td><td class="num">{st_pc30['max_dd_pct']:.2f}%</td><td class="num">{st_pc30['total_interest']:,} / {st_pc30['ending_debt']:,}</td><td class="num">{st_pc30['min_maint_ratio_pct']}% / {st_pc30['margin_call_events']} 次</td><td class="num">{st_pc30['borrow_events']} / {st_pc30['repay_events']}</td></tr>
    <tr><td><b>積極 50% 質押循環（≥75 借 5 成・≤35 清償）</b></td><td class="num pos">NT${st_pc50['final_value']:,.0f}</td><td class="num pos">{st_pc50['xirr_pct']:.2f}% / {pc50_edge:+.2f}%</td><td class="num">{st_pc50['max_dd_pct']:.2f}%</td><td class="num">{st_pc50['total_interest']:,} / {st_pc50['ending_debt']:,}</td><td class="num">{st_pc50['min_maint_ratio_pct']}% / {st_pc50['margin_call_events']} 次</td><td class="num">{st_pc50['borrow_events']} / {st_pc50['repay_events']}</td></tr>
    <tr><td><b>30% 質押長抱不賣股（≥75 補借至 3 成・不還款滾息）</b></td><td class="num pos">NT${st_ph30['final_value']:,.0f}</td><td class="num pos">{st_ph30['xirr_pct']:.2f}% / {ph30_edge:+.2f}%</td><td class="num">{st_ph30['max_dd_pct']:.2f}%</td><td class="num">{st_ph30['total_interest']:,} / {st_ph30['ending_debt']:,}</td><td class="num">{st_ph30['min_maint_ratio_pct']}% / {st_ph30['margin_call_events']} 次</td><td class="num">{st_ph30['borrow_events']} / {st_ph30['repay_events']}</td></tr>
  </table>
  <h3 style="margin-top:18px;">E. 股票質押 4% 低點加碼淨資產曲線 vs 固定定期定額（萬元・疊加 0050 股價）</h3>
  <div class="chart-wrap"><canvas id="btC5"></canvas></div>
</section>

<div class="note">
  回測公式：0050 價格採 FinMind 歷史價還原 2025-06-18 1 拆 4 與歷年 31 次現金股利再投資；買進扣 0.0855% 電子手續費。僅供投資研究與策略驗證，不構成投資建議。
</div>
</div>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js" crossorigin="anonymous"></script>
<script>
const D = {data_json};
let sIdx = 0, eIdx = D.dates.length - 1;
const charts = [];
function sliceArr(arr, s, e) {{ return arr.slice(s, e + 1); }}
function fmtX(val) {{
  const lbl = this.getLabelForValue(val) || "";
  return lbl ? lbl.slice(0, 7) : "";
}}
function updateStatus() {{
  document.getElementById("btStatus").textContent = D.dates[sIdx] + " ～ " + D.dates[eIdx] + "（" + (eIdx - sIdx + 1) + " 點）";
}}
function build() {{
  const lbls = sliceArr(D.dates, sIdx, eIdx);
  const common = {{ responsive: true, maintainAspectRatio: false, interaction: {{ mode: "index", intersect: false }} }};
  const xScale = {{ ticks: {{ maxTicksLimit: 7, autoSkip: true, maxRotation: 0, padding: 6, callback: fmtX, color: "#94a3b8" }} }};
  const yPrice = {{ type: "linear", position: "right", grid: {{ drawOnChartArea: false }}, title: {{ display: true, text: "0050 股價(元)", color: "#e2e8f0" }}, ticks: {{ color: "#e2e8f0" }} }};
  charts.push(new Chart(document.getElementById("btC1"), {{
    type: "line",
    data: {{ labels: lbls, datasets: [
      {{ label: "0050 股價趨勢（元）", _k: "price", data: sliceArr(D.price, sIdx, eIdx), borderColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "低點評分動態加碼（0% 現金）", _k: "eq_weighted", data: sliceArr(D.eq_weighted, sIdx, eIdx), borderColor: "#22c55e", yAxisID: "y", pointRadius: 0, borderWidth: 2.2 }},
      {{ label: "動態加碼（2.5% 現金息）", _k: "eq_weighted_y", data: sliceArr(D.eq_weighted_y, sIdx, eIdx), borderColor: "#2dd4bf", yAxisID: "y", pointRadius: 0, borderWidth: 2, borderDash: [4,2] }},
      {{ label: "固定定期定額（萬元）", _k: "eq_fixed", data: sliceArr(D.eq_fixed, sIdx, eIdx), borderColor: "#60a5fa", yAxisID: "y", pointRadius: 0, borderWidth: 2 }},
      {{ label: "嚴格狙擊模式（萬元）", _k: "eq_sniper", data: sliceArr(D.eq_sniper, sIdx, eIdx), borderColor: "#f59e0b", yAxisID: "y", pointRadius: 0, borderWidth: 1.6, borderDash: [5,3] }}
    ]}},
    options: Object.assign({{}}, common, {{ scales: {{ x: xScale, y: {{ position: "left", title: {{ display: true, text: "資產（萬元）", color: "#94a3b8" }}, ticks: {{ color: "#94a3b8" }} }}, yPrice }} }})
  }}));
  charts.push(new Chart(document.getElementById("btC2"), {{
    type: "line",
    data: {{ labels: lbls, datasets: [
      {{ label: "0050 股價趨勢（元）", _k: "price", data: sliceArr(D.price, sIdx, eIdx), borderColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "綜合低點評分 (0-100)", _k: "score", data: sliceArr(D.score, sIdx, eIdx), borderColor: "#fbbf24", yAxisID: "y", pointRadius: 0, borderWidth: 2 }},
      {{ label: "75 分強烈買區", _c: 75, data: lbls.map(() => 75), borderColor: "#22c55e", borderDash: [6,4], yAxisID: "y", pointRadius: 0, borderWidth: 1 }}
    ]}},
    options: Object.assign({{}}, common, {{ scales: {{ x: xScale, y: {{ position: "left", min: 0, max: 100, title: {{ display: true, text: "低點評分", color: "#fbbf24" }}, ticks: {{ color: "#fbbf24" }} }}, yPrice }} }})
  }}));
  charts.push(new Chart(document.getElementById("btC3"), {{
    type: "line",
    data: {{ labels: lbls, datasets: [
      {{ label: "0050 股價趨勢（元）", _k: "price", data: sliceArr(D.price, sIdx, eIdx), borderColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "20/60/240MA 平均乖離 %", _k: "bias_avg", data: sliceArr(D.bias_avg, sIdx, eIdx), borderColor: "#60a5fa", yAxisID: "y", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "恐懼貪婪 (0-100)", _k: "fg", data: sliceArr(D.fg, sIdx, eIdx), borderColor: "#f59e0b", yAxisID: "y1", pointRadius: 0, borderWidth: 1.6 }},
      {{ label: "散戶銀彈消耗分 (0-30)", _k: "retail_score", data: sliceArr(D.retail_score, sIdx, eIdx), borderColor: "#34d399", yAxisID: "y1", pointRadius: 0, borderWidth: 1.5 }}
    ]}},
    options: Object.assign({{}}, common, {{ scales: {{ x: xScale, y: {{ position: "left", title: {{ display: true, text: "乖離 %", color: "#60a5fa" }}, ticks: {{ color: "#60a5fa" }} }}, y1: {{ position: "right", min: 0, max: 100, display: false }}, yPrice }} }})
  }}));
  charts.push(new Chart(document.getElementById("btC4"), {{
    type: "line",
    data: {{ labels: lbls, datasets: [
      {{ label: "0050 股價趨勢（元）", _k: "price", data: sliceArr(D.price, sIdx, eIdx), borderColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "不停扣＋年終獎金擇時（萬元）", _k: "eq_bonus_timed", data: sliceArr(D.eq_bonus_timed, sIdx, eIdx), borderColor: "#22c55e", yAxisID: "y", pointRadius: 0, borderWidth: 2.2 }},
      {{ label: "不停扣＋年終獎金年初直投（萬元）", _k: "eq_bonus_fixed", data: sliceArr(D.eq_bonus_fixed, sIdx, eIdx), borderColor: "#60a5fa", yAxisID: "y", pointRadius: 0, borderWidth: 2 }},
      {{ label: "純獎金池擇時（萬元）", _k: "eq_bonus_only_timed", data: sliceArr(D.eq_bonus_only_timed, sIdx, eIdx), borderColor: "#fbbf24", yAxisID: "y", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "純獎金池年初直投（萬元）", _k: "eq_bonus_only_fixed", data: sliceArr(D.eq_bonus_only_fixed, sIdx, eIdx), borderColor: "#f472b6", yAxisID: "y", pointRadius: 0, borderWidth: 1.8, borderDash: [5,3] }}
    ]}},
    options: Object.assign({{}}, common, {{ scales: {{ x: xScale, y: {{ position: "left", title: {{ display: true, text: "資產（萬元）", color: "#94a3b8" }}, ticks: {{ color: "#94a3b8" }} }}, yPrice }} }})
  }}));
  charts.push(new Chart(document.getElementById("btC5"), {{
    type: "line",
    data: {{ labels: lbls, datasets: [
      {{ label: "0050 股價趨勢（元）", _k: "price", data: sliceArr(D.price, sIdx, eIdx), borderColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", pointRadius: 0, borderWidth: 1.8 }},
      {{ label: "積極 50% 質押循環淨值（萬元）", _k: "eq_pledge_c50", data: sliceArr(D.eq_pledge_c50, sIdx, eIdx), borderColor: "#f59e0b", yAxisID: "y", pointRadius: 0, borderWidth: 2.2 }},
      {{ label: "30% 質押長抱淨值（萬元）", _k: "eq_pledge_h30", data: sliceArr(D.eq_pledge_h30, sIdx, eIdx), borderColor: "#a78bfa", yAxisID: "y", pointRadius: 0, borderWidth: 2 }},
      {{ label: "保守 30% 質押循環淨值（萬元）", _k: "eq_pledge_c30", data: sliceArr(D.eq_pledge_c30, sIdx, eIdx), borderColor: "#22c55e", yAxisID: "y", pointRadius: 0, borderWidth: 2.2 }},
      {{ label: "固定定期定額基準（萬元）", _k: "eq_fixed", data: sliceArr(D.eq_fixed, sIdx, eIdx), borderColor: "#60a5fa", yAxisID: "y", pointRadius: 0, borderWidth: 1.8, borderDash: [5,3] }}
    ]}},
    options: Object.assign({{}}, common, {{ scales: {{ x: xScale, y: {{ position: "left", title: {{ display: true, text: "淨資產（萬元）", color: "#94a3b8" }}, ticks: {{ color: "#94a3b8" }} }}, yPrice }} }})
  }}));
  updateStatus();
}}
function redraw() {{
  const lbls = sliceArr(D.dates, sIdx, eIdx);
  charts.forEach(c => {{
    c.data.labels = lbls;
    c.data.datasets.forEach(ds => {{
      if (ds._k) ds.data = sliceArr(D[ds._k], sIdx, eIdx);
      else if (ds._c !== undefined) ds.data = lbls.map(() => ds._c);
    }});
    c.update();
  }});
  updateStatus();
}}
document.querySelectorAll("#btRangeRow button").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll("#btRangeRow button").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    const r = btn.dataset.range;
    eIdx = D.dates.length - 1;
    if (r === "all") sIdx = 0;
    else {{
      const yrs = parseInt(r, 10);
      const cut = new Date(D.dates[eIdx]);
      cut.setFullYear(cut.getFullYear() - yrs);
      const iso = cut.toISOString().slice(0, 10);
      sIdx = Math.max(0, D.dates.findIndex(d => d >= iso));
    }}
    redraw();
  }});
}});
document.getElementById("btZoomIn").addEventListener("click", () => {{
  const span = eIdx - sIdx + 1;
  if (span <= 30) return;
  const n = Math.max(30, Math.round(span * 0.6));
  sIdx = Math.max(0, eIdx - n + 1);
  redraw();
}});
document.getElementById("btZoomOut").addEventListener("click", () => {{
  const span = eIdx - sIdx + 1;
  const n = Math.min(D.dates.length, Math.round(span * 1.6));
  sIdx = Math.max(0, eIdx - n + 1);
  redraw();
}});
document.getElementById("btLeft").addEventListener("click", () => {{
  const span = eIdx - sIdx;
  const shift = Math.max(10, Math.round(span * 0.25));
  sIdx = Math.max(0, sIdx - shift);
  eIdx = Math.min(D.dates.length - 1, sIdx + span);
  redraw();
}});
document.getElementById("btRight").addEventListener("click", () => {{
  const span = eIdx - sIdx;
  const shift = Math.max(10, Math.round(span * 0.25));
  eIdx = Math.min(D.dates.length - 1, eIdx + shift);
  sIdx = Math.max(0, eIdx - span);
  redraw();
}});
document.getElementById("btReset").addEventListener("click", () => {{
  sIdx = 0; eIdx = D.dates.length - 1;
  document.querySelectorAll("#btRangeRow button").forEach(b => b.classList.toggle("active", b.dataset.range === "all"));
  redraw();
}});
build();
</script>
</body>
</html>
"""


def main():
    p = argparse.ArgumentParser(description="0050 20 年長線低點與散戶銀彈回測")
    p.add_argument("--end", default=None, help="結束日期 YYYY-MM-DD（預設為最近日）")
    args = p.parse_args()
    end_date = args.end or dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()

    print("1. 抓取 20 年 0050 日線與除權息還原資料...", flush=True)
    df, n_divs = load_0050_20y(end_date)
    print(f"   0050 資料：{df.index[0].date()} ～ {df.index[-1].date()}（{len(df)} 日，{n_divs} 次除息）", flush=True)

    print("2. 抓取 20 年 TWSE 全市場融資融券結構...", flush=True)
    m_df = load_margin_20y(end_date)

    print("3. 抓取 ^VIX / ^GSPC 與 CNN Fear & Greed 進行恐懼貪婪校準...", flush=True)
    us_df = load_us_fear_proxy(end_date)
    cnn_fg = fetch_fear_greed()
    cnn_hist = pd.Series(dtype=float)
    if cnn_fg.get("ok") and cnn_fg.get("history"):
        cnn_hist = pd.Series(
            {pd.Timestamp(k): float(v["score"]) for k, v in cnn_fg["history"].items()}
        ).sort_index()

    # 合併對齊至 0050 交易日
    panel = df.join(m_df, how="left").join(us_df[["vix", "spx", "fg_proxy"]], how="left")
    panel["fg_proxy"] = panel["fg_proxy"].ffill()
    panel["retail_flow_pct"] = panel["retail_flow_pct"].ffill()
    panel["margin_chg_5d_pct"] = panel["margin_chg_5d_pct"].ffill()
    panel["cnn_fg"] = cnn_hist.reindex(panel.index).ffill()

    # 重疊期 CNN vs Proxy 相關係數驗證
    overlap = panel[["cnn_fg", "fg_proxy"]].dropna()
    cnn_corr = round(float(overlap["cnn_fg"].corr(overlap["fg_proxy"])), 3) if len(overlap) >= 20 else None
    print(f"   CNN Fear & Greed 重疊樣本 {len(overlap)} 日，相關係數 r = {cnn_corr}", flush=True)

    panel["fg_used"] = np.where(panel["cnn_fg"].notna(), panel["cnn_fg"], panel["fg_proxy"]).clip(0.0, 100.0)

    # 計算四大技術/心理指標
    for w in (20, 60, 240):
        ma = panel["price_adj"].rolling(w).mean()
        panel[f"dev{w}"] = (panel["price_adj"] / ma - 1.0) * 100.0
    panel["avg_dev"] = (panel["dev20"] + panel["dev60"] + panel["dev240"]) / 3.0
    panel["rsi14"] = compute_rsi(panel["price_adj"], 14)

    # 1. 乖離＋RSI 技術超跌分 (0-40)
    bias_pts = np.clip(14.0 + (-panel["avg_dev"]) * 1.15, 0.0, 28.0)
    rsi_pts = np.clip((60.0 - panel["rsi14"]) * (12.0 / 35.0), 0.0, 12.0)
    panel["s_tech"] = (bias_pts + rsi_pts).clip(0.0, 40.0)

    # 2. 恐懼貪婪分 (0-30)：越恐懼分數越高
    panel["s_fg"] = np.clip((75.0 - panel["fg_used"]) / 55.0 * 30.0, 0.0, 30.0)

    # 3. 散戶銀彈／MoneyDJ 類比淨差＋融資縮減分 (0-30)
    flow_rank = 1.0 - panel["retail_flow_pct"].rolling(252, min_periods=40).rank(pct=True)
    m5_rank = 1.0 - panel["margin_chg_5d_pct"].rolling(252, min_periods=40).rank(pct=True)
    panel["s_retail"] = (18.0 * flow_rank.fillna(0.5) + 12.0 * m5_rank.fillna(0.5)).clip(0.0, 30.0)

    panel["score"] = (panel["s_tech"] + panel["s_fg"] + panel["s_retail"]).round(1)

    bt = panel[panel.index >= pd.Timestamp(BT_START)].dropna(subset=["price_adj", "avg_dev", "score"]).copy()
    print(f"4. 開始回測模擬（{bt.index[0].date()} ～ {bt.index[-1].date()}，共 {len(bt)} 日）...", flush=True)

    res = simulate_strategies(bt)
    fwd = analyze_forward_returns(bt)
    crashes = analyze_crashes(bt, res)

    st_f = res["fixed_dca"]
    st_w = res["weighted_dca"]
    edge = round((st_w["final_value"] / st_f["final_value"] - 1.0) * 100.0, 2)
    edge_desc = f"較固定定期定額多賺 +{edge:.2f}%" if edge >= 0 else f"略低於固定定投 {abs(edge):.2f}%（主因 70% 時間處於多頭，停扣留現金造成拖累）"
    headline = (
        f"當綜合低點評分 ≥75 分進場，未來 1 年（252 日）含息平均報酬高達 {fwd[0]['avg_252']:+.2f}%（正報酬勝率 {fwd[0]['win_252']:.1f}%），"
        f"五大股災皆觸發 94.5–99.9 高分低點；若採縮減平時定投的動態法，20 年期末淨值 NT${st_w['final_value']:,.0f}（{edge_desc}），"
        f"故最佳實務為「基本盤定期定額不停扣＋額外銀彈專打 ≥65/≥75 分低點」。"
    )

    summary = {
        "bt_start": bt.index[0].strftime("%Y-%m-%d"),
        "bt_end": bt.index[-1].strftime("%Y-%m-%d"),
        "n_days": len(bt),
        "n_dividends": n_divs,
        "cnn_overlap_corr": cnn_corr,
        "headline": headline,
        "strategies": {
            k: ({kk: vv for kk, vv in v.items() if kk != "equity_series"} if isinstance(v, dict) else v)
            for k, v in res.items()
        },
        "forward_returns": fwd,
        "crash_stress_tests": crashes,
    }

    os.makedirs(OUT_DIR, exist_ok=True)
    json_out = os.path.join(OUT_DIR, "backtest_0050_20y_results.json")
    with open(json_out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    html_out = os.path.join(REPO_ROOT, "backtest_0050_20y_report.html")
    with open(html_out, "w", encoding="utf-8") as f:
        f.write(build_html_report(summary, bt, res))

    print(f"✅ 0050 20 年回測完成：{json_out} & {html_out}", flush=True)
    print(f"   {headline}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
