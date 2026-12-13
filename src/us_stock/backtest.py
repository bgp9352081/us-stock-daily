#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
中長線多因子策略歷史回測（月度再平衡）
================================================
策略：A池(ETF)+B池(個股) 候選，每月最後交易日評分、次月首個交易日收盤執行。
因子（橫斷面 Z-score 加總）：
  - 1 年滾動 Sharpe Ratio（45%）
  - 12-1 個月動能，剔除最近 1 個月（35%）
  - 60 日低波動率，取波動率倒數（20%）
濾網：僅買入收盤價站上 200MA 的標的；每月選評分前 7 檔（主策略），
      對照組取前 6 檔；採波動率倒數加權。
大盤濾網：VOO 跌破 200MA 時股票總曝險降至 50%，其餘轉入 SGOV
      （SGOV 上市前以現金替代，本回測期間 SGOV 自 2020-05 已上市，故全程可用）。
交易成本：單邊 0.1%（按換手率計）。
防弊：僅用歷史量價因子，絕不用當下 P/E 回測過去（無 look-ahead bias）。
      上市未滿 5 年的標的，在有足夠計算視窗（252 個交易日）後才動態加入。
執行方式：每月最後交易日收盤後決定權重，於次月第一個交易日收盤價執行。
"""
import argparse
import json
import math
import os
import sys
from datetime import date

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
DEFENSIVE = "SGOV"
BENCH_QQQM = "QQQM"
BENCH_VOO = "VOO"

START = "2020-06-01"          # 下載起點，策略需 252 日暖機
END = None                    # None = 自動抓到最新交易日（可用 --end 覆寫）
LOOKBACK_SHARPE = 252         # 1 年
LOOKBACK_MOM = 252            # 12 個月
SKIP_MOM = 21                 # 剔除最近 1 個月
LOOKBACK_VOL = 60
MA_LONG = 200
TOP_N_MAIN = 7
TOP_N_CTRL = 6
COST = 0.001                  # 單邊 0.1%
RISK_FREE = 0.0               # 基準無風險利率（實務建議參考 backtest_20y.py 的 ^IRX 動態利率）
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


def download_prices(tickers, start, end, label):
    """下載還原除權息收盤價（auto_adjust=True），失敗重試一次。"""
    for attempt in (1, 2):
        try:
            df = yf.download(tickers, start=start, end=end, auto_adjust=True,
                             progress=False, threads=True)
            if df is None or df.empty:
                raise ValueError("empty download")
            close = df["Close"] if "Close" in df.columns else df
            if isinstance(close, pd.Series):
                close = close.to_frame(tickers[0] if len(tickers) == 1 else tickers)
            close = close.sort_index()
            close.index = pd.to_datetime(close.index)
            return close
        except Exception as e:  # noqa: BLE001
            print(f"[{label}] 下載第 {attempt} 次失敗：{e}", flush=True)
            if attempt == 2:
                print(f"[{label}] 兩次下載皆失敗，回傳空表（後續以可用數據繼續）", flush=True)
                return pd.DataFrame()
    return pd.DataFrame()


def zscore(s: pd.Series) -> pd.Series:
    s = s.dropna()
    if len(s) < 3 or s.std(ddof=1) == 0 or np.isnan(s.std(ddof=1)):
        return pd.Series(0.0, index=s.index)
    return (s - s.mean()) / s.std(ddof=1)


def compute_factors(prices: pd.DataFrame, idx: int):
    """在位置 idx（月末）計算各標的因子；回傳 DataFrame（ticker 為 index）。"""
    rets = prices.pct_change()
    rows = {}
    for t in prices.columns:
        p = prices[t]
        if idx < LOOKBACK_SHARPE or pd.isna(p.iloc[idx]):
            continue
        # 需 252 日完整歷史
        window = p.iloc[idx - LOOKBACK_SHARPE: idx + 1]
        if window.isna().sum() > 0:
            continue
        r = rets[t].iloc[idx - LOOKBACK_SHARPE + 1: idx + 1]
        if r.isna().sum() > 0 or r.std(ddof=1) == 0:
            continue
        sharpe = (r.mean() - RISK_FREE / 252) / r.std(ddof=1) * math.sqrt(252)
        # 12-1 動能：p[idx-21] / p[idx-252] - 1
        mom = p.iloc[idx - SKIP_MOM] / p.iloc[idx - LOOKBACK_MOM] - 1
        # 60 日波動率（年化）
        r60 = rets[t].iloc[idx - LOOKBACK_VOL + 1: idx + 1]
        vol60 = r60.std(ddof=1) * math.sqrt(252)
        if vol60 <= 0 or np.isnan(vol60):
            continue
        # 200MA 濾網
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


def run_strategy(prices: pd.DataFrame, sgov: pd.Series, top_n: int):
    """執行月度再平衡策略，回傳每日淨值序列與交易紀錄。"""
    rets = prices.pct_change()
    sgov_rets = sgov.pct_change()
    # 月末日期位置（每月最後一個交易日）
    months = prices.groupby([prices.index.year, prices.index.month]).tail(1).index
    month_end_pos = [prices.index.get_loc(d) for d in months]
    # 策略實盤起點：第一個有 252 日暖機的月末之次月首日
    first_valid = None
    for pos in month_end_pos:
        if pos >= LOOKBACK_SHARPE:
            first_valid = pos
            break
    if first_valid is None:
        raise RuntimeError("資料不足，無任何可用月末再平衡點")
    exec_start = first_valid + 1  # 次月首個交易日收盤執行
    # 逐日模擬（以美元部位計）。每日順序：(1)舊部位吃當日漲跌 → (2)若為執行日，
    # 於收盤按月末因子再平衡（扣成本）→ (3)記錄淨值。買在收盤價不吃當日漲跌，無前視偏差。
    tickers = list(prices.columns)
    positions = {}          # ticker -> 美元部位
    cash = 1.0              # 初始本金 1.0，執行日前以現金持有
    sgov_pos = 0.0
    value = 1.0
    equity_curve = pd.Series(index=prices.index[exec_start:], dtype=float)
    trades = []
    current_weights = {}
    rebalance_exec_days = set()
    for pos in month_end_pos:
        if pos >= LOOKBACK_SHARPE and pos + 1 < len(prices):
            rebalance_exec_days.add(pos + 1)
    for i in range(exec_start, len(prices)):
        day = prices.index[i]
        # --- (1) 當日漲跌：舊部位（前一收盤持有）---
        for t, v in list(positions.items()):
            r = rets[t].iloc[i]
            if pd.isna(r):
                r = 0.0
            positions[t] = v * (1.0 + r)
        if sgov_pos > 0:
            r = sgov_rets.iloc[i]
            if pd.isna(r):
                r = 0.0
            sgov_pos = sgov_pos * (1.0 + r)
        value = sum(positions.values()) + sgov_pos + cash
        # --- (2) 當日收盤執行再平衡（若今日為執行日）---
        if i in rebalance_exec_days:
            month_end_idx = i - 1
            f = compute_factors(prices, month_end_idx)
            elig = f[f["above_ma"]].sort_values("score", ascending=False) if not f.empty else pd.DataFrame()
            picks = select_with_cluster_cap(elig, top_n)
            target = {}
            if not picks.empty:
                w = (1.0 / picks["vol60"])
                w = w / w.sum()
                for t, wi in w.items():
                    target[t] = float(wi)
            # 大盤濾網：VOO 月末收盤 < 200MA → 股票曝險 50%
            voo = prices[BENCH_VOO]
            ma200_voo = voo.iloc[month_end_idx - MA_LONG + 1: month_end_idx + 1].mean()
            equity_frac = 0.5 if voo.iloc[month_end_idx] < ma200_voo else 1.0
            # 以目前部位市值計算換手成本
            cur_total = value
            cur_w = {t: v / cur_total for t, v in positions.items() if v > 0}
            if sgov_pos > 0:
                cur_w[DEFENSIVE] = sgov_pos / cur_total
            if cash > 0:
                cur_w["CASH"] = cash / cur_total
            tgt_w = {t: wi * equity_frac for t, wi in target.items()}
            if equity_frac < 1.0:
                tgt_w[DEFENSIVE] = 1.0 - equity_frac
            if not target:
                # 無標的站上 200MA：全數資金停泊防禦池（修正：舊邏輯會讓部位憑空消失）
                tgt_w = {DEFENSIVE: 1.0}
            all_keys = set(cur_w) | set(tgt_w)
            turnover = sum(abs(tgt_w.get(k, 0.0) - cur_w.get(k, 0.0)) for k in all_keys)
            cost = COST * turnover
            value = cur_total * (1.0 - cost)
            positions = {t: value * wi * equity_frac for t, wi in target.items()}
            sgov_pos = value * tgt_w.get(DEFENSIVE, 0.0)
            cash = 0.0
            current_weights = dict(tgt_w)
            trades.append({
                "date": str(day.date()),
                "n_picks": len(target),
                "picks": list(target.keys()),
                "equity_frac": equity_frac,
                "turnover": round(turnover, 4),
                "cost_pct": round(cost * 100, 4),
            })
        # --- (3) 記錄淨值 ---
        equity_curve.iloc[i - exec_start] = value
    return equity_curve, trades


def equal_weight_benchmark(prices: pd.DataFrame):
    """全池等權重月度再平衡（無濾網、無大盤濾網），同樣 0.1% 成本。"""
    rets = prices.pct_change()
    months = prices.groupby([prices.index.year, prices.index.month]).tail(1).index
    month_end_pos = [prices.index.get_loc(d) for d in months]
    first_valid = next((p for p in month_end_pos if p >= LOOKBACK_SHARPE), None)
    exec_start = first_valid + 1
    rebalance_exec_days = {p + 1 for p in month_end_pos if p >= LOOKBACK_SHARPE and p + 1 < len(prices)}
    positions = {}
    cash = 1.0
    value = 1.0
    curve = pd.Series(index=prices.index[exec_start:], dtype=float)
    for i in range(exec_start, len(prices)):
        # (1) 舊部位吃當日漲跌
        for t, v in list(positions.items()):
            r = rets[t].iloc[i]
            if pd.isna(r):
                r = 0.0
            positions[t] = v * (1.0 + r)
        value = sum(positions.values()) + cash
        # (2) 收盤再平衡
        if i in rebalance_exec_days:
            avail = [t for t in prices.columns
                     if not pd.isna(prices[t].iloc[i - 1]) and prices[t].iloc[:i].notna().sum() >= LOOKBACK_SHARPE]
            cur_total = value
            cur_w = {t: v / cur_total for t, v in positions.items() if v > 0} if cur_total > 0 else {}
            if cash > 0:
                cur_w["CASH"] = cash / cur_total
            tgt_w = {t: 1.0 / len(avail) for t in avail} if avail else {}
            turnover = sum(abs(tgt_w.get(k, 0.0) - cur_w.get(k, 0.0)) for k in set(cur_w) | set(tgt_w))
            value = cur_total * (1.0 - COST * turnover) if cur_total > 0 else value
            positions = {t: value * w for t, w in tgt_w.items()}
            cash = 0.0
        # (3) 記錄淨值
        curve.iloc[i - exec_start] = value
    return curve


def buy_hold(prices: pd.DataFrame, ticker: str, start_idx: int):
    s = prices[ticker].iloc[start_idx:]
    return s / s.iloc[0]


def metrics(equity: pd.Series):
    """績效指標（Sharpe/Sortino 以無風險利率 0 計算）。"""
    eq = equity.dropna()
    daily = eq.pct_change().dropna()
    n_days = len(daily)
    years = n_days / 252.0
    total_ret = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1.0 / years) - 1 if years > 0 else float("nan")
    ann_vol = daily.std(ddof=1) * math.sqrt(252)
    sharpe = daily.mean() / daily.std(ddof=1) * math.sqrt(252) if daily.std(ddof=1) > 0 else float("nan")
    downside = daily[daily < 0]
    sortino = (daily.mean() / downside.std(ddof=1) * math.sqrt(252)) if len(downside) > 1 and downside.std(ddof=1) > 0 else float("nan")
    dd = eq / eq.cummax() - 1
    mdd = dd.min()
    calmar = cagr / abs(mdd) if mdd != 0 else float("nan")
    monthly = daily.resample("ME").apply(lambda x: (1 + x).prod() - 1)
    win_rate = float((monthly > 0).mean()) if len(monthly) else float("nan")
    return {
        "start": str(eq.index[0].date()), "end": str(eq.index[-1].date()),
        "n_days": int(n_days), "total_return_pct": round(total_ret * 100, 2),
        "cagr_pct": round(cagr * 100, 2), "ann_vol_pct": round(ann_vol * 100, 2),
        "sharpe": round(sharpe, 3), "sortino": round(sortino, 3),
        "mdd_pct": round(mdd * 100, 2), "calmar": round(calmar, 3),
        "monthly_win_rate_pct": round(win_rate * 100, 1),
        "final_value": round(float(eq.iloc[-1]), 4),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="5 年多因子策略歷史回測")
    ap.add_argument("--end", default=END, help="結束日期 YYYY-MM-DD（預設抓到最新）")
    args = ap.parse_args(argv)
    end_date = args.end
    print(f"資料期間：{START} ~ {end_date or '最新'}（還原除權息收盤價）", flush=True)
    prices = download_prices(POOL + [DEFENSIVE], START, end_date, "A+B+SGOV")
    if prices.empty:
        print("嚴重錯誤：完全抓不到價格資料，程式結束。", flush=True)
        sys.exit(1)
    missing = [t for t in POOL + [DEFENSIVE] if t not in prices.columns or prices[t].dropna().empty]
    print(f"成功抓取 {len(prices.columns)} 檔；完全無資料：{missing}", flush=True)
    print(f"資料最後日期：{prices.index[-1].date()}，共 {len(prices)} 個交易日", flush=True)
    sgov = prices[DEFENSIVE]
    pool_prices = prices[[t for t in POOL if t in prices.columns]].copy()
    # 策略實盤起點（與基準對齊）
    months = pool_prices.groupby([pool_prices.index.year, pool_prices.index.month]).tail(1).index
    first_valid = next(p for p in [pool_prices.index.get_loc(d) for d in months] if p >= LOOKBACK_SHARPE)
    exec_start = first_valid + 1
    start_date = pool_prices.index[exec_start]
    print(f"策略實盤起點：{start_date.date()}（需 252 日暖機）", flush=True)

    eq_main, trades_main = run_strategy(pool_prices, sgov, TOP_N_MAIN)
    eq_ctrl, trades_ctrl = run_strategy(pool_prices, sgov, TOP_N_CTRL)
    eq_ew = equal_weight_benchmark(pool_prices)
    eq_voo = buy_hold(pool_prices, BENCH_VOO, exec_start)
    eq_qqqm = buy_hold(pool_prices, BENCH_QQQM, exec_start)

    results = {
        "策略 Top7（主）": metrics(eq_main),
        "策略 Top6（對照）": metrics(eq_ctrl),
        "VOO Buy&Hold": metrics(eq_voo),
        "QQQM Buy&Hold": metrics(eq_qqqm),
        "全池等權重": metrics(eq_ew),
    }
    # 對齊繪圖
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

    plt.rcParams["font.family"] = "DejaVu Sans"
    fig, ax = plt.subplots(figsize=(12, 6))
    for label, eq in [("Multi-factor Top7 (main)", eq_main),
                      ("Multi-factor Top6 (control)", eq_ctrl),
                      ("VOO Buy & Hold", eq_voo),
                      ("QQQM Buy & Hold", eq_qqqm),
                      ("Equal-weight all pool", eq_ew)]:
        ax.plot(eq.index, eq.values, label=label, linewidth=1.4)
    ax.set_title("Cumulative Net Value (start = 1.0, monthly rebalance, 0.1% cost per side)")
    ax.set_ylabel("Net value")
    ax.legend(loc="upper left", fontsize=9)
    ax.grid(True, alpha=0.3)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "equity_curve.png"), dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(12, 5))
    for label, eq in [("Multi-factor Top7 (main)", eq_main), ("VOO Buy & Hold", eq_voo)]:
        dd = eq / eq.cummax() - 1
        ax.fill_between(dd.index, dd.values * 100, 0, alpha=0.35, label=f"{label} drawdown")
        ax.plot(dd.index, dd.values * 100, linewidth=1.0)
    ax.set_title("Drawdown (%) — Multi-factor Top7 vs VOO")
    ax.set_ylabel("Drawdown %")
    ax.legend(loc="lower left", fontsize=9)
    ax.grid(True, alpha=0.3)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, "drawdown.png"), dpi=150)
    plt.close(fig)

    out = {
        "data_start": START, "data_end": str(prices.index[-1].date()),
        "strategy_start": str(start_date.date()),
        "execution": "月末收盤決定權重，次月首個交易日收盤執行；成本單邊 0.1%",
        "risk_free_note": "Sharpe/Sortino 以無風險利率 0 計算",
        "missing_tickers": missing,
        "results": results,
        "n_trades_main": len(trades_main),
        "last_12_trades_main": trades_main[-12:],
    }
    with open(os.path.join(OUT_DIR, "backtest_results.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    print("\n==== 績效比較表 ====")
    hdr = f"{'策略':<18}{'CAGR%':>9}{'年化波動%':>11}{'Sharpe':>8}{'Sortino':>9}{'MDD%':>8}{'Calmar':>8}{'月勝率%':>8}"
    print(hdr)
    for name, m in results.items():
        print(f"{name:<18}{m['cagr_pct']:>9.2f}{m['ann_vol_pct']:>11.2f}{m['sharpe']:>8.3f}"
              f"{m['sortino']:>9.3f}{m['mdd_pct']:>8.2f}{m['calmar']:>8.3f}{m['monthly_win_rate_pct']:>8.1f}")
    print(f"\n圖表：{os.path.join(OUT_DIR, 'equity_curve.png')}")
    print(f"圖表：{os.path.join(OUT_DIR, 'drawdown.png')}")
    print(f"JSON：{os.path.join(OUT_DIR, 'backtest_results.json')}")
    print(f"主策略再平衡次數：{len(trades_main)}，對照組：{len(trades_ctrl)}")


if __name__ == "__main__":
    main()
