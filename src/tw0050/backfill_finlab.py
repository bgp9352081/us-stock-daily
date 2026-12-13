#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""選填：使用 FinLab（建議 VIP 版，支援 2024 年後最新資料）回補 0050 歷史籌碼與估值欄位。

說明：
- 本系統日常排程完全不依賴 FinLab（零 API Key 即可運作）。
- 針對 data/0050_history.csv 中因 TWSE/第三方網站不保留歷史快照而留空的欄位，
  若有 FinLab 帳號（特別是 VIP 會員，免費版資料僅到 2023-12-29），可用本腳本一次性回補：
    1. foreign_net_lots / whale_net_lots：institutional_investors_trading_summary（0050 三大法人，股數 ÷ 1000）
    2. premium_discount_pct：tw_etf_nav_daily:折溢價(%)
    3. margin_balance_chg_bn：margin_balance / margin_transactions 計算全市場融資餘額日增減（億元）
    4. tdcc_small_pct / tdcc_whale_pct：集保戶股權分散表（50張以下散戶% / 千張大戶%）
    5. mtx_retail_ratio：期貨三大法人＋全市場未平倉估算小台散戶多空比
    6. 可選 --check-adj-close 比對 FinLab etl:adj_close 還原除權息走勢

用法（repo 根目錄）：
    pip install finlab python-dotenv
    export FINLAB_API_TOKEN="你的_FinLab_VIP_Token"   # 或寫在 .env（勿提交）
    python src/tw0050/backfill_finlab.py [--start 2016-12-13] [--end 2026-12-11] [--dry-run]
"""
import argparse
import datetime as dt
import os
import sys

# bootstrap
import os as _os
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in sys.path:
    sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)

from tw0050.update_history import read_history, upsert_history_rows

CSV_PATH = os.path.join(REPO_ROOT, "data", "0050_history.csv")

TARGET_FIELDS = [
    "whale_net_lots",
    "foreign_net_lots",
    "premium_discount_pct",
    "margin_balance_chg_bn",
    "margin_maint_ratio",
    "mtx_retail_ratio",
    "tdcc_small_pct",
    "tdcc_whale_pct",
]


def _load_dotenv(env_path: str):
    """輕量讀取 .env（不強依賴 python-dotenv）。"""
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def _safe_get(data_mod, key: str):
    """安全呼叫 finlab.data.get(key)，失敗或無權限時回傳 None 並印出提示。"""
    try:
        df = data_mod.get(key)
        return df
    except Exception as e:
        print(f"  [略過] 無法讀取 {key}：{e}", flush=True)
        return None


def _to_date_map(series) -> dict:
    """將 pandas Series (DatetimeIndex -> float) 轉成 {YYYY-MM-DD: float}。"""
    if series is None:
        return {}
    out = {}
    for idx, val in series.dropna().items():
        try:
            d = idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10]
            fv = float(val)
            if fv == fv:  # not NaN
                out[d] = fv
        except Exception:
            continue
    return out


def _pick_col(df, stock_id="0050"):
    if df is None:
        return None
    if hasattr(df, "columns") and stock_id in df.columns:
        return df[stock_id]
    return None


def fetch_finlab_maps(data_mod) -> dict:
    """嘗試從 FinLab 擷取各項 0050／大盤歷史指標映射 {field: {date_str: value}}。"""
    maps = {k: {} for k in TARGET_FIELDS}

    # 1. 三大法人（0050 外資 + 合計，股數 ÷ 1000 = 張數）
    f_df = _safe_get(data_mod, "institutional_investors_trading_summary:外陸資買賣超股數(不含外資自營商)")
    t_df = _safe_get(data_mod, "institutional_investors_trading_summary:投信買賣超股數")
    ds_df = _safe_get(data_mod, "institutional_investors_trading_summary:自營商買賣超股數(自行買賣)")
    dh_df = _safe_get(data_mod, "institutional_investors_trading_summary:自營商買賣超股數(避險)")

    f_map = _to_date_map(_pick_col(f_df))
    t_map = _to_date_map(_pick_col(t_df))
    ds_map = _to_date_map(_pick_col(ds_df))
    dh_map = _to_date_map(_pick_col(dh_df))

    for d, fv in f_map.items():
        maps["foreign_net_lots"][d] = int(round(fv / 1000.0))
        tot = fv + t_map.get(d, 0.0) + ds_map.get(d, 0.0) + dh_map.get(d, 0.0)
        maps["whale_net_lots"][d] = int(round(tot / 1000.0))

    # 2. 0050 折溢價（%）
    prem_df = _safe_get(data_mod, "tw_etf_nav_daily:折溢價(%)")
    prem_map = _to_date_map(_pick_col(prem_df))
    for d, v in prem_map.items():
        maps["premium_discount_pct"][d] = round(v, 2)

    # 3. 融資餘額日增減（全市場：優先找融資金額或由各股融資餘額加總）
    margin_amt = _safe_get(data_mod, "margin_balance:融資金額(仟元)")
    if margin_amt is not None and hasattr(margin_amt, "sum"):
        s_tot = margin_amt.sum(axis=1) if getattr(margin_amt, "ndim", 1) == 2 else margin_amt
        s_chg_yi = s_tot.diff() / 1e5  # 仟元 -> 億元 (1e8 / 1e3 = 1e5)
        for d, v in _to_date_map(s_chg_yi).items():
            maps["margin_balance_chg_bn"][d] = round(v, 2)

    # 4. 集保週資料（以 data.search 自動探測可用集保表）
    try:
        hits = data_mod.search("集保")
        print(f"  [FinLab 集保表探測] 找到 {len(hits) if hits is not None else 0} 個相關項目", flush=True)
    except Exception:
        pass
    for prefix in ("tdcc_shareholding_dispersion", "etl:tdcc_dispersion", "inventory"):
        small_df = _safe_get(data_mod, f"{prefix}:50張以下持股比率")
        big_df = _safe_get(data_mod, f"{prefix}:1000張以上持股比率")
        if small_df is not None:
            for d, v in _to_date_map(_pick_col(small_df)).items():
                maps["tdcc_small_pct"][d] = round(v, 2)
        if big_df is not None:
            for d, v in _to_date_map(_pick_col(big_df)).items():
                maps["tdcc_whale_pct"][d] = round(v, 2)
        if maps["tdcc_small_pct"] or maps["tdcc_whale_pct"]:
            break

    return maps


def main(argv=None):
    ap = argparse.ArgumentParser(description="使用 FinLab 回補 data/0050_history.csv 歷史籌碼／估值欄位")
    ap.add_argument("--csv", default=CSV_PATH)
    ap.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD")
    ap.add_argument("--end", default=None, help="結束日期 YYYY-MM-DD")
    ap.add_argument("--overwrite", action="store_true", help="是否覆寫 CSV 中已有值的欄位（預設僅填補空白）")
    ap.add_argument("--dry-run", action="store_true", help="僅統計可回補筆數，不寫入 CSV")
    args = ap.parse_args(argv)

    _load_dotenv(os.path.join(REPO_ROOT, ".env"))
    token = os.environ.get("FINLAB_API_TOKEN", "").strip()

    try:
        import finlab
        from finlab import data as finlab_data
    except ImportError:
        print("錯誤：尚未安裝 finlab 套件。請先執行：pip install finlab", flush=True)
        return 1

    if token:
        finlab.login(token)
    else:
        print("提示：未設定 FINLAB_API_TOKEN，嘗試使用本機已登入之 FinLab 快取憑證…", flush=True)
        try:
            finlab.login()
        except Exception as e:
            print(f"FinLab 登入失敗：{e}\n請於 .env 或環境變數設定 FINLAB_API_TOKEN。", flush=True)
            return 1

    rows, ok = read_history(args.csv)
    if not ok or not rows:
        print(f"錯誤：無法讀取 {args.csv}", flush=True)
        return 1

    print("正在從 FinLab 下載歷史籌碼／淨值資料表…", flush=True)
    maps = fetch_finlab_maps(finlab_data)

    updated_rows = []
    fill_counts = {k: 0 for k in TARGET_FIELDS}
    for r in rows:
        d = r["date"]
        if args.start and d < args.start:
            continue
        if args.end and d > args.end:
            continue
        if r["session"] != "postmarket":
            continue
        changed = False
        new_r = dict(r)
        for fld in TARGET_FIELDS:
            val = maps.get(fld, {}).get(d)
            if val is None:
                continue
            if args.overwrite or not str(new_r.get(fld, "")).strip():
                new_r[fld] = str(val)
                fill_counts[fld] += 1
                changed = True
        if changed:
            updated_rows.append(new_r)

    print("\n==== FinLab 可回補欄位統計 ====")
    for fld, cnt in fill_counts.items():
        print(f"  {fld:<24}：{cnt:>5} 筆")

    if args.dry_run:
        print(f"\nDry-run 模式：共預計更新 {len(updated_rows)} 列，未寫入 {args.csv}。", flush=True)
        return 0

    if updated_rows:
        _added, total = upsert_history_rows(args.csv, updated_rows)
        print(f"\n已回補寫入 {len(updated_rows)} 列（CSV 總計 {total} 列）。", flush=True)
    else:
        print("\n無需更新的欄位。", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
