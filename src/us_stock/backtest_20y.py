#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
20 年中長線多因子策略歷史回測（月度再平衡）
================================================
資料期間：2004-01-01 下載（暖機）→ 策略實盤期 2006-01-01 至今。
策略：A池(ETF)+B池(個股) 候選，每月最後交易日評分、次月首個交易日收盤執行。
因子（橫斷面 Z-score 加總）：
  - 1 年滾動 Sharpe Ratio（45%）
  - 12-1 個月動能，剔除最近 1 個月（35%）
  - 60 日低波動率，取波動率倒數（20%）
濾網：僅買入收盤價站上 200MA 的標的；每月選評分前 7 檔（主策略），
      對照組取前 6 檔；採波動率倒數加權。
大盤濾網：合成 S&P 500 基準（SPY/VOO 拼接）跌破 200MA 時股票總曝險降至 50%，
      其餘轉入防禦池（SHY/SGOV 拼接；SHY 不足時以 ^IRX 殖利率折算）。
交易成本：單邊 0.1%（按換手率計）。
Proxy 拼接：以日報酬無縫拼接成連續序列（上市前用 proxy 報酬，上市後用自有報酬）。
防弊：僅用歷史量價因子，絕不用當下 P/E 回測過去（無 look-ahead bias）。
      標的須上市滿 252 個交易日（具備完整 1 年計算視窗）才可加入當期候選池。
執行方式：每月最後交易日收盤後決定權重，於次月第一個交易日收盤價執行。
"""
import argparse
import json
import math
import os
import sys

import numpy as np
import pandas as pd
import yfinance as yf

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(OUT_DIR, exist_ok=True)

POOL_A = ["VOO", "VTI", "VT", "VXUS", "QQQM", "MGK", "SMH", "SOXX", "UFO"]
POOL_B = ["AAPL", "AMD", "AMZN", "AVGO", "FISV", "GOOGL", "GRAB", "MELI", "META",
          "MSFT", "MU", "NVDA", "PFE", "PLTR", "PYPL", "QCOM", "SNPS", "SOFI",
          "SONY", "TSLA", "TSM", "UI", "V"]
POOL = POOL_A + POOL_B
PRIMARY_SP = "VOO"
PROXY_SP = "SPY"
PRIMARY_NQ = "QQQM"
PROXY_NQ = "QQQ"
PRIMARY_DEF = "SGOV"
PROXY_DEF = "SHY"
IRX = "^IRX"

START = "2004-01-01"          # 下載起點（含暖機）；策略實盤期自 2006-01-01
END = None                    # None = 自動抓到最新完整交易日（可用 --end 覆寫）
STRATEGY_START = "2006-01-01"
LOOKBACK_SHARPE = 252         # 1 年
LOOKBACK_MOM = 252            # 12 個月
SKIP_MOM = 21                 # 剔除最近 1 個月
LOOKBACK_VOL = 60
MA_LONG = 200
TOP_N_MAIN = 7
TOP_N_CTRL = 6
COST = 0.001                  # 單邊 0.1%
CLUSTER_LIMITS = {
    "semi_etf": ({"SMH", "SOXX"}, 1),
    "semi_stock": ({"NVDA", "AVGO", "AMD", "TSM", "QCOM", "MU", "SNPS"}, 3),
}


def select_with_cluster_cap(elig: pd.DataFrame, top_n: int) -> pd.DataFrame:
    """依綜合分數由高到低選股，並限制高度重疊族群（半導體 ETF/個股）上限。"""
    if elig.empty:
        return elig
    counts = {k: 0 for k in CLUSTER_LIMITS}
    chosen = []
    for ticker in elig.index:
        blocked = False
        for cname, (members, cap) in CLUSTER_LIMITS.items():
            if ticker in members and counts[cname] >= cap:
                blocked = True
                break
        if blocked:
            continue
        chosen.append(ticker)
        for cname, (members, _cap) in CLUSTER_LIMITS.items():
            if ticker in members:
                counts[cname] += 1
        if len(chosen) >= top_n:
            break
    return elig.loc[chosen]

STRESS_PERIODS = {
    "2008 金融海嘯": ("2007-10-09", "2009-03-09"),
    "2020 疫情崩盤": ("2020-02-19", "2020-03-23"),
    "2022 升息熊市": ("2022-01-03", "2022-10-12"),
}


def download_prices(tickers, start, end, label):
    """下載還原除權息收盤價（auto_adjust=True），失敗重試一次；缺欄標的個別重抓。"""
    df = None
    for attempt in (1, 2):
        try:
            raw = yf.download(tickers, start=start, end=end, auto_adjust=True,
                              progress=False, threads=True)
            if raw is None or raw.empty:
                raise ValueError("empty download")
            df = raw["Close"] if "Close" in raw.columns else raw
            if isinstance(df, pd.Series):
                df = df.to_frame()
            break
        except Exception as e:  # noqa: BLE001
            print(f"[{label}] 下載第 {attempt} 次失敗：{e}", flush=True)
            if attempt == 2:
                print(f"[{label}] 兩次下載皆失敗，回傳空表", flush=True)
                return pd.DataFrame()
    df = df.sort_index()
    df.index = pd.to_datetime(df.index)
    # 個別重抓缺欄標的（yfinance 批次下載漏欄不報錯）
    def missing(x):
        return [t for t in tickers if t not in x.columns or x[t].dropna().empty]
    miss = missing(df)
    for attempt in (1, 2):
        if not miss:
            break
        print(f"[{label}] 缺失標的 {miss}，個別重抓第 {attempt} 次…", flush=True)
        try:
            raw2 = yf.download(miss, start=start, end=end, auto_adjust=True,
                               progress=False, threads=True)
            d2 = raw2["Close"] if "Close" in raw2.columns else raw2
            if isinstance(d2, pd.Series):
                d2 = d2.to_frame()
            df = df.combine_first(d2)
        except Exception as e:  # noqa: BLE001
            print(f"[{label}] 個別重抓失敗：{e}", flush=True)
        miss = missing(df)
    if miss:
        print(f"[{label}] 警告：以下標的仍無價格資料：{miss}", flush=True)
    return df


def build_synthetic(primary: pd.Series, proxy: pd.Series, irx=None, label=""):
    """以日報酬無縫拼接連續價格序列：proxy 上市前報酬 + primary 上市後報酬。
    回傳 (合成價格 Series, 切換日期字串, 是否動用 ^IRX 折算)。"""
    p_first = primary.dropna().index[0]
    r_p = primary.pct_change()
    r_x = proxy.pct_change()
    r = r_x.copy()
    r.loc[p_first:] = r_p.loc[p_first:]
    used_irx = False
    if irx is not None:
        before = r.loc[:p_first]
        miss_mask = before.isna()
        if miss_mask.any():
            r_irx = (irx / 100.0) / 252.0
            fill_idx = miss_mask.index[miss_mask]
            r.loc[fill_idx] = r_irx.loc[fill_idx]
            used_irx = True
    r = r.fillna(0.0)
    price = (1.0 + r).cumprod() * 100.0
    print(f"[拼接 {label}] 切換日（primary 首個有效收盤）：{p_first.date()}，"
          f"動用 ^IRX 折算：{used_irx}", flush=True)
    return price, str(p_first.date()), used_irx


def zscore(s: pd.Series) -> pd.Series:
    s = s.dropna()
    if len(s) < 3 or s.std(ddof=1) == 0 or np.isnan(s.std(ddof=1)):
        return pd.Series(0.0, index=s.index)
    return (s - s.mean()) / s.std(ddof=1)


def compute_factors(prices: pd.DataFrame, idx: int, rf_daily: pd.Series = None):
    """在位置 idx（月末）計算各標的因子；回傳 DataFrame（ticker 為 index）。
    標的須有 252 日完整無 NaN 歷史才納入（動態上市處理）。"""
    rets = prices.pct_change()
    rows = {}
    for t in prices.columns:
        p = prices[t]
        if idx < LOOKBACK_SHARPE or pd.isna(p.iloc[idx]):
            continue
        window = p.iloc[idx - LOOKBACK_SHARPE: idx + 1]
        if window.isna().sum() > 0:
            continue
        r = rets[t].iloc[idx - LOOKBACK_SHARPE + 1: idx + 1]
        if r.isna().sum() > 0 or r.std(ddof=1) == 0:
            continue
        if rf_daily is not None:
            rf_win = rf_daily.reindex(r.index).fillna(0.0)
            ex_r = r - rf_win
            sharpe = ex_r.mean() / ex_r.std(ddof=1) * math.sqrt(252) if ex_r.std(ddof=1) > 0 else 0.0
        else:
            sharpe = r.mean() / r.std(ddof=1) * math.sqrt(252)
        mom = p.iloc[idx - SKIP_MOM] / p.iloc[idx - LOOKBACK_MOM] - 1
        r60 = rets[t].iloc[idx - LOOKBACK_VOL + 1: idx + 1]
        vol60 = r60.std(ddof=1) * math.sqrt(252)
        if vol60 <= 0 or np.isnan(vol60):
            continue
        ma200 = p.iloc[idx - MA_LONG + 1: idx + 1].mean()
        above_ma = bool(p.iloc[idx] > ma200)
        rows[t] = {"sharpe": sharpe, "mom": mom, "inv_vol": 1.0 / vol60,
                   "vol60": vol60, "above_ma": above_ma, "price": p.iloc[idx]}
    if not rows:
        return pd.DataFrame()
    f = pd.DataFrame(rows).T
    f["z_sharpe"] = zscore(f["sharpe"])
    f["z_mom"] = zscore(f["mom"])
    f["z_invvol"] = zscore(f["inv_vol"])
    f["score"] = 0.45 * f["z_sharpe"] + 0.35 * f["z_mom"] + 0.20 * f["z_invvol"]
    return f


def run_strategy(prices: pd.DataFrame, bench_price: pd.Series, def_rets: pd.Series,
                 top_n: int, month_end_pos, exec_start: int, rf_daily: pd.Series = None):
    """執行月度再平衡策略，回傳 (每日淨值序列, 交易紀錄, 年均換手率)。"""
    rets = prices.pct_change()
    tickers = list(prices.columns)
    positions = {}
    cash = 1.0
    def_pos = 0.0
    value = 1.0
    equity_curve = pd.Series(index=prices.index[exec_start:], dtype=float)
    trades = []
    total_turnover = 0.0
    rebalance_exec_days = {p + 1 for p in month_end_pos
                           if p >= LOOKBACK_SHARPE and p + 1 < len(prices)}
    for i in range(exec_start, len(prices)):
        day = prices.index[i]
        for t, v in list(positions.items()):
            r = rets[t].iloc[i]
            if pd.isna(r):
                r = 0.0
            positions[t] = v * (1.0 + r)
        if def_pos > 0:
            r = def_rets.iloc[i]
            if pd.isna(r):
                r = 0.0
            def_pos = def_pos * (1.0 + r)
        value = sum(positions.values()) + def_pos + cash
        if i in rebalance_exec_days:
            month_end_idx = i - 1
            f = compute_factors(prices, month_end_idx, rf_daily=rf_daily)
            elig = f[f["above_ma"]].sort_values("score", ascending=False) if not f.empty else pd.DataFrame()
            picks = select_with_cluster_cap(elig, top_n)
            target = {}
            if not picks.empty:
                w = (1.0 / picks["vol60"])
                w = w / w.sum()
                for t, wi in w.items():
                    target[t] = float(wi)
            # 大盤濾網：合成 S&P 500 基準月末收盤 < 200MA → 股票曝險 50%
            ma200_bench = bench_price.iloc[month_end_idx - MA_LONG + 1: month_end_idx + 1].mean()
            equity_frac = 0.5 if bench_price.iloc[month_end_idx] < ma200_bench else 1.0
            cur_total = value
            cur_w = {t: v / cur_total for t, v in positions.items() if v > 0}
            if def_pos > 0:
                cur_w["DEFENSIVE"] = def_pos / cur_total
            if cash > 0:
                cur_w["CASH"] = cash / cur_total
            if not target:
                # 無任何標的站上 200MA：全部資金停泊防禦池（不得讓未配置部位憑空消失）
                tgt_w = {"DEFENSIVE": 1.0}
                effective_equity_frac = 0.0
            else:
                tgt_w = {t: wi * equity_frac for t, wi in target.items()}
                if equity_frac < 1.0:
                    tgt_w["DEFENSIVE"] = 1.0 - equity_frac
                effective_equity_frac = equity_frac
            all_keys = set(cur_w) | set(tgt_w)
            turnover = sum(abs(tgt_w.get(k, 0.0) - cur_w.get(k, 0.0)) for k in all_keys)
            total_turnover += turnover
            cost = COST * turnover
            value = cur_total * (1.0 - cost)
            if not target:
                positions = {}
                def_pos = value
            else:
                positions = {t: value * wi * equity_frac for t, wi in target.items()}
                def_pos = value * (1.0 - equity_frac) if equity_frac < 1.0 else 0.0
            cash = 0.0
            trades.append({
                "date": str(day.date()),
                "n_picks": len(target),
                "picks": list(target.keys()),
                "equity_frac": effective_equity_frac,
                "all_defensive": not bool(target),
                "turnover": round(turnover, 4),
                "cost_pct": round(cost * 100, 4),
            })
        equity_curve.iloc[i - exec_start] = value
    n_years = len(equity_curve) / 252.0
    ann_turnover = total_turnover / n_years if n_years > 0 else float("nan")
    return equity_curve, trades, ann_turnover


def equal_weight_benchmark(prices: pd.DataFrame, month_end_pos, exec_start: int):
    """動態等權重基準：每月等權持有當期所有符合資格（上市滿 252 日）的 A+B 標的，
    無因子篩選、無大盤濾網，單邊成本 0.1%。回傳 (淨值序列, 年均換手率)。"""
    rets = prices.pct_change()
    positions = {}
    cash = 1.0
    value = 1.0
    curve = pd.Series(index=prices.index[exec_start:], dtype=float)
    total_turnover = 0.0
    rebalance_exec_days = {p + 1 for p in month_end_pos
                           if p >= LOOKBACK_SHARPE and p + 1 < len(prices)}
    for i in range(exec_start, len(prices)):
        for t, v in list(positions.items()):
            r = rets[t].iloc[i]
            if pd.isna(r):
                r = 0.0
            positions[t] = v * (1.0 + r)
        value = sum(positions.values()) + cash
        if i in rebalance_exec_days:
            avail = [t for t in prices.columns
                     if not pd.isna(prices[t].iloc[i - 1])
                     and prices[t].iloc[:i].notna().sum() >= LOOKBACK_SHARPE]
            cur_total = value
            cur_w = {t: v / cur_total for t, v in positions.items() if v > 0} if cur_total > 0 else {}
            if cash > 0:
                cur_w["CASH"] = cash / cur_total
            tgt_w = {t: 1.0 / len(avail) for t in avail} if avail else {}
            turnover = sum(abs(tgt_w.get(k, 0.0) - cur_w.get(k, 0.0)) for k in set(cur_w) | set(tgt_w))
            total_turnover += turnover
            value = cur_total * (1.0 - COST * turnover) if cur_total > 0 else value
            positions = {t: value * w for t, w in tgt_w.items()}
            cash = 0.0
        curve.iloc[i - exec_start] = value
    n_years = len(curve) / 252.0
    ann_turnover = total_turnover / n_years if n_years > 0 else float("nan")
    return curve, ann_turnover


def metrics(equity: pd.Series, ann_turnover=None, rf_daily: pd.Series = None):
    """績效指標（若提供 rf_daily 則以 ^IRX 國庫券殖利率計算超額 Sharpe/Sortino）。"""
    eq = equity.dropna()
    daily = eq.pct_change().dropna()
    n_days = len(daily)
    years = n_days / 252.0
    total_ret = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1 if years > 0 else float("nan")
    ann_vol = daily.std(ddof=1) * math.sqrt(252)
    ex = daily - rf_daily.reindex(daily.index).fillna(0.0) if rf_daily is not None else daily
    sharpe = ex.mean() / ex.std(ddof=1) * math.sqrt(252) if ex.std(ddof=1) > 0 else float("nan")
    downside = ex[ex < 0]
    sortino = (ex.mean() / downside.std(ddof=1) * math.sqrt(252)) if len(downside) > 1 and downside.std(ddof=1) > 0 else float("nan")
    dd = eq / eq.cummax() - 1
    mdd = dd.min()
    calmar = cagr / abs(mdd) if mdd != 0 else float("nan")
    monthly = daily.resample("ME").apply(lambda x: (1 + x).prod() - 1)
    win_rate = float((monthly > 0).mean()) if len(monthly) else float("nan")
    out = {
        "start": str(eq.index[0].date()), "end": str(eq.index[-1].date()),
        "n_days": int(n_days), "total_return_pct": round(total_ret * 100, 2),
        "cagr_pct": round(cagr * 100, 2), "ann_vol_pct": round(ann_vol * 100, 2),
        "sharpe": round(sharpe, 3), "sortino": round(sortino, 3),
        "mdd_pct": round(mdd * 100, 2), "calmar": round(calmar, 3),
        "monthly_win_rate_pct": round(win_rate * 100, 1),
        "final_value": round(float(eq.iloc[-1]), 4),
    }
    if ann_turnover is not None:
        out["annual_turnover_pct"] = round(ann_turnover * 100, 1)
    return out


def stress_test(eq_strategy: pd.Series, eq_bench: pd.Series, periods: dict):
    """三大股災壓力測試：區間報酬與區間內最大回撤（峰谷區間定義見 STRESS_PERIODS）。"""
    out = {}
    for name, (s, e) in periods.items():
        s, e = pd.Timestamp(s), pd.Timestamp(e)
        row = {"period": f"{s.date()}～{e.date()}"}
        for label, eq in [("strategy", eq_strategy), ("sp500_synth", eq_bench)]:
            seg = eq[(eq.index >= s) & (eq.index <= e)]
            if len(seg) < 2:
                row[label] = {"period_return_pct": None, "mdd_pct": None,
                              "note": "區間內資料不足"}
                continue
            ret = seg.iloc[-1] / seg.iloc[0] - 1
            dd = (seg / seg.cummax() - 1).min()
            row[label] = {"period_return_pct": round(ret * 100, 2),
                          "mdd_pct": round(dd * 100, 2)}
        out[name] = row
    return out


def annual_returns(eq: pd.Series):
    """曆年報酬率（%），key 為年份字串。"""
    daily = eq.pct_change().dropna()
    yearly = daily.resample("YE").apply(lambda x: (1 + x).prod() - 1)
    return {str(d.year): round(float(v) * 100, 2) for d, v in yearly.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description="20 年多因子策略歷史回測")
    ap.add_argument("--end", default=END, help="結束日期 YYYY-MM-DD（預設抓到最新）")
    args = ap.parse_args(argv)
    print(f"資料下載期間：{START} ~ {args.end or '最新'}（還原除權息收盤價）", flush=True)
    all_tickers = POOL + [PRIMARY_DEF, PROXY_SP, PROXY_NQ, PROXY_DEF, IRX]
    prices = download_prices(all_tickers, START, args.end, "20Y")
    if prices.empty:
        print("嚴重錯誤：完全抓不到價格資料，程式結束。", flush=True)
        sys.exit(1)
    missing = [t for t in all_tickers if t not in prices.columns or prices[t].dropna().empty]
    print(f"成功抓取 {len(prices.columns)} 檔；完全無資料：{missing}", flush=True)
    print(f"資料最後日期：{prices.index[-1].date()}，共 {len(prices)} 個交易日", flush=True)

    rf_daily = (prices[IRX].ffill().fillna(0.0) / 100.0) / 252.0 if IRX in prices.columns else pd.Series(0.0, index=prices.index)

    # ---- Proxy 拼接 ----
    sp_synth, sp_switch, _ = build_synthetic(prices[PRIMARY_SP], prices[PROXY_SP], label="S&P 500 (SPY→VOO)")
    nq_synth, nq_switch, _ = build_synthetic(prices[PRIMARY_NQ], prices[PROXY_NQ], label="Nasdaq 100 (QQQ→QQQM)")
    def_synth, def_switch, def_used_irx = build_synthetic(
        prices[PRIMARY_DEF], prices[PROXY_DEF], irx=prices[IRX], label="防禦池 (SHY→SGOV)")
    def_rets = def_synth.pct_change()

    pool_prices = prices[[t for t in POOL if t in prices.columns]].copy()
    # 月末位置（以共同交易日曆為準）
    months = pool_prices.groupby([pool_prices.index.year, pool_prices.index.month]).tail(1).index
    month_end_pos = [pool_prices.index.get_loc(d) for d in months]
    # 策略實盤起點：2005-12 月末決策、2006-01 首個交易日收盤執行
    first_valid = next(p for p in month_end_pos
                       if p >= LOOKBACK_SHARPE and pool_prices.index[p] >= pd.Timestamp("2005-12-01"))
    exec_start = first_valid + 1
    start_date = pool_prices.index[exec_start]
    print(f"策略實盤起點：{start_date.date()}（2005-12 月末決策，次月首日收盤執行）", flush=True)
    print(f"實盤期間：{start_date.date()} ~ {pool_prices.index[-1].date()}", flush=True)

    eq_main, trades_main, to_main = run_strategy(pool_prices, sp_synth, def_rets, TOP_N_MAIN,
                                                 month_end_pos, exec_start, rf_daily=rf_daily)
    eq_ctrl, trades_ctrl, to_ctrl = run_strategy(pool_prices, sp_synth, def_rets, TOP_N_CTRL,
                                                 month_end_pos, exec_start, rf_daily=rf_daily)
    eq_ew, to_ew = equal_weight_benchmark(pool_prices, month_end_pos, exec_start)
    # 基準 buy & hold（合成序列，於實盤起點歸一化為 1.0）
    eq_sp = sp_synth.iloc[exec_start:] / sp_synth.iloc[exec_start]
    eq_nq = nq_synth.iloc[exec_start:] / nq_synth.iloc[exec_start]

    results = {
        "20年多因子 Top7（主）": metrics(eq_main, to_main, rf_daily=rf_daily),
        "20年多因子 Top6（對照）": metrics(eq_ctrl, to_ctrl, rf_daily=rf_daily),
        "S&P 500 合成 (SPY/VOO) Buy&Hold": metrics(eq_sp, 0.0, rf_daily=rf_daily),
        "Nasdaq 100 合成 (QQQ/QQQM) Buy&Hold": metrics(eq_nq, 0.0, rf_daily=rf_daily),
        "動態等權重基準": metrics(eq_ew, to_ew, rf_daily=rf_daily),
    }
    # 超額報酬（CAGR 差值，vs S&P 500 合成）
    excess_cagr = results["20年多因子 Top7（主）"]["cagr_pct"] - results["S&P 500 合成 (SPY/VOO) Buy&Hold"]["cagr_pct"]
    stress = stress_test(eq_main, eq_sp, STRESS_PERIODS)
    ann = {
        "strategy_top7": annual_returns(eq_main),
        "sp500_synth": annual_returns(eq_sp),
        "nasdaq_synth": annual_returns(eq_nq),
    }

    # ---- 淨值曲線存檔 ----
    curves = pd.DataFrame({
        "strategy_top7": eq_main, "strategy_top6": eq_ctrl,
        "sp500_synth": eq_sp, "nasdaq_synth": eq_nq, "equal_weight": eq_ew,
    })
    curves.index.name = "date"
    curves.to_csv(os.path.join(OUT_DIR, "equity_curves_20y.csv"))

    # ---- 圖表 ----
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

    plt.rcParams["font.family"] = "DejaVu Sans"
    # 圖 1：對數座標 20 年累積淨值曲線
    fig, ax = plt.subplots(figsize=(12, 6))
    for label, eq in [("Multi-factor Top7 (main)", eq_main),
                      ("S&P 500 synthetic (SPY/VOO)", eq_sp),
                      ("Nasdaq 100 synthetic (QQQ/QQQM)", eq_nq),
                      ("Dynamic equal-weight", eq_ew)]:
        ax.plot(eq.index, eq.values, label=label, linewidth=1.4)
    ax.set_yscale("log")
    ax.set_title("Cumulative Net Value — Log Scale (start = 1.0, monthly rebalance, 0.1% cost per side)")
    ax.set_ylabel("Net value (log scale)")
    ax.legend(loc="upper left", fontsize=9)
    ax.grid(True, alpha=0.3, which="both")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "equity_curve_20y.png"), dpi=200)
    plt.close(fig)

    # 圖 2：20 年歷史回撤水下圖（策略 vs S&P 500 合成）
    fig, ax = plt.subplots(figsize=(12, 5))
    for label, eq in [("Multi-factor Top7 (main)", eq_main), ("S&P 500 synthetic", eq_sp)]:
        dd = eq / eq.cummax() - 1
        ax.fill_between(dd.index, dd.values * 100, 0, alpha=0.35, label=f"{label} drawdown")
        ax.plot(dd.index, dd.values * 100, linewidth=1.0)
    ax.set_title("Drawdown (%) — Multi-factor Top7 vs S&P 500 synthetic (2006–2026)")
    ax.set_ylabel("Drawdown %")
    ax.legend(loc="lower left", fontsize=9)
    ax.grid(True, alpha=0.3)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "drawdown_20y.png"), dpi=200)
    plt.close(fig)

    # 圖 3：年度報酬率對比長條圖（2007–2026）
    years = [str(y) for y in range(2007, 2027)]
    s_vals = [ann["strategy_top7"].get(y) for y in years]
    sp_vals = [ann["sp500_synth"].get(y) for y in years]
    nq_vals = [ann["nasdaq_synth"].get(y) for y in years]
    x = np.arange(len(years))
    w = 0.26
    fig, ax = plt.subplots(figsize=(13, 5.5))
    ax.bar(x - w, s_vals, w, label="Multi-factor Top7", color="#2563eb")
    ax.bar(x, sp_vals, w, label="S&P 500 synthetic", color="#16a34a")
    ax.bar(x + w, nq_vals, w, label="Nasdaq 100 synthetic", color="#ea580c")
    ax.axhline(0, color="#111827", linewidth=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels(years, rotation=45)
    ax.set_title("Annual Returns (%) — 2007–2026")
    ax.set_ylabel("Return %")
    ax.legend(loc="upper left", fontsize=9)
    ax.grid(True, alpha=0.3, axis="y")
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "annual_returns_20y.png"), dpi=200)
    plt.close(fig)

    out = {
        "data_start": START, "data_end": str(prices.index[-1].date()),
        "strategy_start": str(start_date.date()),
        "strategy_end": str(pool_prices.index[-1].date()),
        "execution": "月末收盤決定權重，次月首個交易日收盤執行；成本單邊 0.1%；同質半導體族群設選股上限（ETF≤1、個股≤3）",
        "risk_free_note": "Sharpe/Sortino 以 ^IRX 國庫券殖利率動態扣除計算超額報酬",
        "splice": {
            "sp500": {"proxy": PROXY_SP, "primary": PRIMARY_SP, "switch_date": sp_switch,
                      "note": f"{PROXY_SP} 日報酬向前拼接至 {PRIMARY_SP} 上市日 {sp_switch}，之後用 {PRIMARY_SP} 報酬"},
            "nasdaq": {"proxy": PROXY_NQ, "primary": PRIMARY_NQ, "switch_date": nq_switch,
                       "note": f"{PROXY_NQ} 日報酬向前拼接至 {PRIMARY_NQ} 上市日 {nq_switch}，之後用 {PRIMARY_NQ} 報酬"},
            "defensive": {"proxy": PROXY_DEF, "primary": PRIMARY_DEF, "switch_date": def_switch,
                          "irx_used": def_used_irx,
                          "note": f"{PROXY_DEF} 日報酬向前拼接至 {PRIMARY_DEF} 上市日 {def_switch}，之後用 {PRIMARY_DEF} 報酬"
                                  + ("；SHY 資料缺口處以 ^IRX 殖利率折算日報酬（殖利率/252）補齊。" if def_used_irx else "；全程使用 SHY，未動用 ^IRX。")},
        },
        "equal_weight_definition": "動態等權重基準：每月等權持有當期所有符合資格（上市滿 252 個交易日）的 A+B 池標的，無因子篩選、無大盤濾網，單邊成本 0.1%。",
        "missing_tickers": missing,
        "results": results,
        "excess_cagr_vs_sp500_pct": round(excess_cagr, 2),
        "stress_test": stress,
        "annual_returns": ann,
        "n_trades_main": len(trades_main),
        "n_trades_ctrl": len(trades_ctrl),
        "last_12_trades_main": trades_main[-12:],
    }
    with open(os.path.join(OUT_DIR, "backtest_20y_results.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("\n==== 20 年績效比較表 ====")
    hdr = f"{'策略':<32}{'CAGR%':>8}{'年化波動%':>11}{'Sharpe':>8}{'Sortino':>9}{'MDD%':>8}{'Calmar':>8}{'月勝率%':>8}{'年均換手%':>10}"
    print(hdr)
    for name, m in results.items():
        print(f"{name:<32}{m['cagr_pct']:>8.2f}{m['ann_vol_pct']:>11.2f}{m['sharpe']:>8.3f}"
              f"{m['sortino']:>9.3f}{m['mdd_pct']:>8.2f}{m['calmar']:>8.3f}"
              f"{m['monthly_win_rate_pct']:>8.1f}{m.get('annual_turnover_pct', float('nan')):>10.1f}")
    print(f"\n超額報酬（Top7 CAGR − S&P 500 合成 CAGR）：{excess_cagr:.2f} 個百分點")
    print("\n==== 壓力測試 ====")
    for name, row in stress.items():
        s = row["strategy"]
        b = row["sp500_synth"]
        print(f"{name}（{row['period']}）：策略 報酬 {s['period_return_pct']}%／回撤 {s['mdd_pct']}%；"
              f"S&P 500 合成 報酬 {b['period_return_pct']}%／回撤 {b['mdd_pct']}%")
    print(f"\n圖表：{os.path.join(OUT_DIR, 'equity_curve_20y.png')}")
    print(f"圖表：{os.path.join(OUT_DIR, 'drawdown_20y.png')}")
    print(f"圖表：{os.path.join(OUT_DIR, 'annual_returns_20y.png')}")
    print(f"淨值曲線：{os.path.join(OUT_DIR, 'equity_curves_20y.csv')}")
    print(f"JSON：{os.path.join(OUT_DIR, 'backtest_20y_results.json')}")
    print(f"主策略再平衡次數：{len(trades_main)}，對照組：{len(trades_ctrl)}")


if __name__ == "__main__":
    main()
