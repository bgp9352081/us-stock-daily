#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""免費版歷史籌碼回補：使用 FinMind v4 Open API（無需付費、免額外套件）補齊 0050_history.csv。

支援欄位與 FinMind 資料集對應：
  1. foreign_net_lots / whale_net_lots：TaiwanStockInstitutionalInvestorsBuySell（0050 三大法人，股數 ÷ 1000）
  2. margin_balance_chg_bn：TaiwanStockTotalMarginPurchaseShortSale（全市場 MarginPurchaseMoney 日增減億元）
  3. mtx_retail_ratio：TaiwanFuturesDaily + TaiwanFuturesInstitutionalInvestors（MTX 小台散戶多空比 %）
  4. [選填 / Sponsor 等級] tdcc_small_pct / tdcc_whale_pct：TaiwanStockHoldingSharesPer
  5. [選填 / Sponsor 等級] gov_bank_net_bn：TaiwanStockGovernmentBankBuySell
     （※ 免費方案遇 Sponsor 專屬資料集時會自動略過，不影響上述 1–3 項免費回補）

額度：匿名每小時 300 次、免費註冊並於 .env 設定 FINMIND_API_TOKEN 可提升至 600 次/小時。
全 10 年回補僅需約 15 次請求，可在數秒內完成。

用法（repo 根目錄）：
    python3 src/tw0050/backfill_finmind.py [--start 2016-12-13] [--end 2026-12-11]
        [--dry-run] [--overwrite] [--refresh-chart-json]
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# bootstrap
import os as _os
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in sys.path:
    sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)

from tw0050.render_html import export_chart_json
from tw0050.update_history import read_history, upsert_history_rows

API_URL = "https://api.finmindtrade.com/api/v4/data"
CSV_PATH = os.path.join(REPO_ROOT, "data", "0050_history.csv")
CHART_JSON_PATH = os.path.join(REPO_ROOT, "data", "0050_chart.json")

TARGET_FIELDS = [
    "whale_net_lots",
    "foreign_net_lots",
    "margin_balance_chg_bn",
    "mtx_retail_ratio",
    "tdcc_small_pct",
    "tdcc_whale_pct",
    "gov_bank_net_bn",
]

TDCC_RETAIL_LEVELS = {
    "1-999", "1,000-5,000", "5,001-10,000", "10,001-15,000",
    "15,001-20,000", "20,001-30,000", "30,001-40,000", "40,001-50,000",
}
TDCC_WHALE_LEVELS = {"1,000,001以上", "1000001以上"}


def _load_dotenv(env_path: str):
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def query_finmind(dataset: str, start_date: str, end_date: str,
                  data_id: str = None, token: str = "") -> tuple:
    """呼叫 FinMind v4 REST API。回傳 (rows_list, error_msg, is_sponsor_only)。"""
    params = {"dataset": dataset, "start_date": start_date, "end_date": end_date}
    if data_id:
        params["data_id"] = data_id
    if token:
        params["token"] = token
    url = API_URL + "?" + urllib.parse.urlencode(params)
    last_err = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "us-stock-daily/1.0"})
            with urllib.request.urlopen(req, timeout=45) as r:
                payload = json.loads(r.read().decode("utf-8", "ignore"))
            if payload.get("status") == 200:
                return payload.get("data", []), "", False
            msg = str(payload.get("msg", payload))
            return [], msg, ("Sponsor" in msg or "level" in msg.lower())
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")
            is_sponsor = e.code in (400, 402, 403) and ("Sponsor" in body or "user level" in body)
            if is_sponsor:
                return [], f"HTTP {e.code}: 需 FinMind Sponsor 方案", True
            last_err = f"HTTP {e.code}: {body[:200]}"
            if e.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            return [], last_err, False
        except Exception as e:
            last_err = str(e)
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    return [], last_err, False


def query_chunked(dataset: str, start_date: str, end_date: str,
                  data_id: str = None, token: str = "", chunk_years: int = 3) -> tuple:
    """將長區間拆為數年一段依序抓取，兼顧穩定性與少請求數。"""
    s = dt.date.fromisoformat(start_date)
    e = dt.date.fromisoformat(end_date)
    all_rows = []
    cur = s
    while cur <= e:
        nxt_year = min(e.year, cur.year + chunk_years - 1)
        nxt = min(e, dt.date(nxt_year, 12, 31))
        rows, err, sponsor = query_finmind(
            dataset, cur.isoformat(), nxt.isoformat(), data_id=data_id, token=token)
        if sponsor:
            return [], err, True
        if err:
            print(f"  [警告] {dataset} ({cur}~{nxt}) 失敗：{err}", flush=True)
        else:
            all_rows.extend(rows)
        cur = nxt + dt.timedelta(days=1)
        if cur <= e:
            time.sleep(0.3)
    return all_rows, "", False


def parse_institutional_rows(rows: list) -> tuple:
    """解析 0050 三大法人買賣超，回傳 (foreign_lots_map, whale_lots_map)。"""
    by_date = {}
    for r in rows:
        d = r.get("date")
        if not d:
            continue
        net = float(r.get("buy", 0) or 0) - float(r.get("sell", 0) or 0)
        entry = by_date.setdefault(d, {"foreign": 0.0, "total": 0.0})
        entry["total"] += net
        if r.get("name") in ("Foreign_Investor", "Foreign_Dealer_Self"):
            entry["foreign"] += net
    foreign_map = {d: int(round(v["foreign"] / 1000.0)) for d, v in by_date.items()}
    whale_map = {d: int(round(v["total"] / 1000.0)) for d, v in by_date.items()}
    return foreign_map, whale_map


def parse_margin_rows(rows: list) -> dict:
    """解析全市場融資金額日增減（億元）：MarginPurchaseMoney (TodayBalance - YesBalance) / 1e8。"""
    out = {}
    for r in rows:
        if r.get("name") != "MarginPurchaseMoney":
            continue
        d = r.get("date")
        tb, yb = r.get("TodayBalance"), r.get("YesBalance")
        if d and tb is not None and yb is not None:
            out[d] = round((float(tb) - float(yb)) / 1e8, 2)
    return out


def parse_mtx_rows(daily_rows: list, inst_rows: list) -> dict:
    """計算小台散戶多空比 (%) = -(三大法人淨多單口數) / 小台全市場總未平倉口數 * 100。"""
    tot_oi = {}
    for r in daily_rows:
        if r.get("trading_session") != "position":
            continue
        if "/" in str(r.get("contract_date", "")):
            continue
        d = r.get("date")
        oi = float(r.get("open_interest", 0) or 0)
        if d:
            tot_oi[d] = tot_oi.get(d, 0.0) + oi

    inst_net = {}
    for r in inst_rows:
        d = r.get("date")
        if not d:
            continue
        long_oi = float(r.get("long_open_interest_balance_volume", 0) or 0)
        short_oi = float(r.get("short_open_interest_balance_volume", 0) or 0)
        inst_net[d] = inst_net.get(d, 0.0) + (long_oi - short_oi)

    out = {}
    for d, oi in tot_oi.items():
        if oi > 0 and d in inst_net:
            out[d] = round((-inst_net[d] / oi) * 100.0, 2)
    return out


def parse_tdcc_rows(rows: list) -> tuple:
    """解析集保週級距持股比率（50 張以下散戶% 與千張大戶%）。"""
    small, whale = {}, {}
    for r in rows:
        d = r.get("date")
        lvl = str(r.get("HoldingSharesLevel", "")).strip()
        pct = r.get("percent")
        if not d or pct is None:
            continue
        if lvl in TDCC_RETAIL_LEVELS:
            small[d] = small.get(d, 0.0) + float(pct)
        elif lvl in TDCC_WHALE_LEVELS:
            whale[d] = whale.get(d, 0.0) + float(pct)
    return ({d: round(v, 2) for d, v in small.items()},
            {d: round(v, 2) for d, v in whale.items()})


def parse_gov_bank_rows(rows: list) -> dict:
    """解析八大官股買賣超合計（億元，若可用）。"""
    by_date = {}
    for r in rows:
        d = r.get("date")
        if not d:
            continue
        buy_amt = float(r.get("buy_amount", 0) or 0)
        sell_amt = float(r.get("sell_amount", 0) or 0)
        by_date[d] = by_date.get(d, 0.0) + (buy_amt - sell_amt)
    return {d: round(v / 1e8, 2) for d, v in by_date.items()}


def fetch_finmind_maps(start_date: str, end_date: str, token: str = "") -> dict:
    """抓取 FinMind 免費（及選填 Sponsor）資料集並整理為 {field: {date: value}}。"""
    maps = {k: {} for k in TARGET_FIELDS}

    print(f"1/5 抓取 0050 三大法人買賣超 ({start_date} ~ {end_date})…", flush=True)
    inst_rows, err, _ = query_chunked(
        "TaiwanStockInstitutionalInvestorsBuySell", start_date, end_date,
        data_id="0050", token=token, chunk_years=5)
    if inst_rows:
        maps["foreign_net_lots"], maps["whale_net_lots"] = parse_institutional_rows(inst_rows)
        print(f"    取得 {len(maps['whale_net_lots'])} 個交易日", flush=True)

    print(f"2/5 抓取全市場融資餘額變化 ({start_date} ~ {end_date})…", flush=True)
    m_rows, err, _ = query_chunked(
        "TaiwanStockTotalMarginPurchaseShortSale", start_date, end_date,
        token=token, chunk_years=5)
    if m_rows:
        maps["margin_balance_chg_bn"] = parse_margin_rows(m_rows)
        print(f"    取得 {len(maps['margin_balance_chg_bn'])} 個交易日", flush=True)

    print(f"3/5 抓取小台期貨散戶多空比 ({start_date} ~ {end_date})…", flush=True)
    fd_rows, _, _ = query_chunked(
        "TaiwanFuturesDaily", start_date, end_date, data_id="MTX", token=token, chunk_years=3)
    fi_rows, _, _ = query_chunked(
        "TaiwanFuturesInstitutionalInvestors", start_date, end_date,
        data_id="MTX", token=token, chunk_years=5)
    if fd_rows and fi_rows:
        maps["mtx_retail_ratio"] = parse_mtx_rows(fd_rows, fi_rows)
        print(f"    取得 {len(maps['mtx_retail_ratio'])} 個交易日", flush=True)

    print("4/5 探測集保股權分散表 (TaiwanStockHoldingSharesPer)…", flush=True)
    tdcc_rows, tdcc_err, sponsor = query_chunked(
        "TaiwanStockHoldingSharesPer", start_date, end_date, data_id="0050", token=token, chunk_years=5)
    if sponsor:
        print("    [略過] 免費方案未開放集保歷史表（需 Sponsor 方案，不影響其餘免費回補）", flush=True)
    elif tdcc_rows:
        maps["tdcc_small_pct"], maps["tdcc_whale_pct"] = parse_tdcc_rows(tdcc_rows)
        print(f"    取得 {len(maps['tdcc_small_pct'])} 週資料", flush=True)

    print("5/5 探測八大官股買賣超 (TaiwanStockGovernmentBankBuySell)…", flush=True)
    gov_rows, gov_err, sponsor_gov = query_chunked(
        "TaiwanStockGovernmentBankBuySell", start_date, end_date, token=token, chunk_years=2)
    if sponsor_gov:
        print("    [略過] 免費方案未開放八大官股表（需 Sponsor 方案，不影響其餘免費回補）", flush=True)
    elif gov_rows:
        maps["gov_bank_net_bn"] = parse_gov_bank_rows(gov_rows)
        print(f"    取得 {len(maps['gov_bank_net_bn'])} 個交易日", flush=True)

    return maps


def main(argv=None):
    ap = argparse.ArgumentParser(description="使用 FinMind 免費 API 回補 0050_history.csv 歷史籌碼")
    ap.add_argument("--csv", default=CSV_PATH)
    ap.add_argument("--start", default=None, help="起始日期 YYYY-MM-DD（預設 CSV 最早日）")
    ap.add_argument("--end", default=None, help="結束日期 YYYY-MM-DD（預設 CSV 最新日）")
    ap.add_argument("--overwrite", action="store_true", help="是否覆寫 CSV 中已有值的欄位（預設僅填補空白）")
    ap.add_argument("--dry-run", action="store_true", help="僅統計可回補筆數，不寫入 CSV")
    ap.add_argument("--refresh-chart-json", action="store_true", help="寫入 CSV 後同步更新 data/0050_chart.json")
    args = ap.parse_args(argv)

    _load_dotenv(os.path.join(REPO_ROOT, ".env"))
    token = os.environ.get("FINMIND_API_TOKEN", "").strip()

    rows, ok = read_history(args.csv)
    if not ok or not rows:
        print(f"錯誤：無法讀取 {args.csv}", flush=True)
        return 1

    start_date = args.start or rows[0]["date"]
    end_date = args.end or rows[-1]["date"]
    maps = fetch_finmind_maps(start_date, end_date, token=token)

    updated_rows = []
    fill_counts = {k: 0 for k in TARGET_FIELDS}
    for r in rows:
        d = r["date"]
        if d < start_date or d > end_date or r["session"] != "postmarket":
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

    print("\n==== FinMind 可回補欄位統計 ====")
    for fld, cnt in fill_counts.items():
        print(f"  {fld:<24}：{cnt:>5} 筆")

    if args.dry_run:
        print(f"\nDry-run 模式：預計更新 {len(updated_rows)} 列，未寫入 {args.csv}。", flush=True)
        return 0

    if updated_rows:
        _added, total = upsert_history_rows(args.csv, updated_rows)
        print(f"\n已回補寫入 {len(updated_rows)} 列（CSV 總計 {total} 列）。", flush=True)
        if args.refresh_chart_json:
            latest_d = dt.date.fromisoformat(rows[-1]["date"])
            export_chart_json(args.csv, CHART_JSON_PATH, latest_d)
            print(f"已同步更新共用圖表 JSON：{CHART_JSON_PATH}", flush=True)
    else:
        print("\n無需更新的欄位。", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
