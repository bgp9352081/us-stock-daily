"""0050 歷史回補：從公開歷史行情回補近 10 年「0050 日收盤價／加權指數」。

- 0050：證交所 STOCK_DAY 月線端點（一次一個月，約 120 次呼叫）。
- 加權指數：yfinance ^TWII（已驗證可用）。
- bias_20/60/240 與 RSI(14) 由回補的收盤價序列計算（Wilder RSI）。
- 籌碼欄位一律留空（以前沒有的資料不捏造）。
- 只寫入 record_id 尚未存在的日期（upsert，可重複執行）。
- 為了讓最早寫入日的 MA240/RSI 有暖機資料，STOCK_DAY 會多抓 13 個月，
  但只寫入 --start 以後的日期。

用法（repo 根目錄）：
    python src/tw0050/backfill_history.py [--start YYYY-MM-DD] [--end YYYY-MM-DD]
預設 start = end 往前 10 年，end = 今天（台北時間）。
"""
import argparse
import datetime as dt
import os
import sys
import time

# （bootstrap 同 run_0050.py：讓直接執行時也能用 tw0050.* 絕對匯入）
import os as _os
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in sys.path:
    sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)

from tw0050.fetch_data import fetch_stock_day_month
from tw0050.update_history import ensure_csv, read_history, upsert_history_rows

TZ = dt.timezone(dt.timedelta(hours=8))  # 台北時間

CSV_PATH = os.path.join(REPO_ROOT, "data", "0050_history.csv")


def _ma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def _rsi_wilder(closes, n=14):
    """Wilder RSI（與 tw0050_report.compute_technicals 同一演算法）。"""
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_gain = sum(gains[:n]) / n
    avg_loss = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        avg_gain = (avg_gain * (n - 1) + gains[i]) / n
        avg_loss = (avg_loss * (n - 1) + losses[i]) / n
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100 - 100 / (1 + rs), 1)


def fetch_twii(start: dt.date, end: dt.date):
    """yfinance ^TWII 日收盤價 → {date: close}。"""
    import yfinance as yf
    t = yf.Ticker("^TWII")
    df = t.history(start=start.isoformat(),
                   end=(end + dt.timedelta(days=1)).isoformat(),
                   auto_adjust=False)
    out = {}
    for idx, row in df.iterrows():
        d = idx.date()
        try:
            out[d] = round(float(row["Close"]), 2)
        except Exception:
            continue
    return out


def main():
    ap = argparse.ArgumentParser(description="0050 歷史回補（近 10 年日收盤價／加權指數）")
    ap.add_argument("--start", default=None, help="YYYY-MM-DD（預設 end 往前 10 年）")
    ap.add_argument("--end", default=None, help="YYYY-MM-DD（預設今天，台北時間）")
    ap.add_argument("--csv", default=CSV_PATH)
    args = ap.parse_args()

    today = dt.datetime.now(TZ).date()
    end = dt.date.fromisoformat(args.end) if args.end else today
    start = dt.date.fromisoformat(args.start) if args.start \
        else end - dt.timedelta(days=365 * 10)
    print(f"回補範圍：{start} ~ {end}（寫入）；暖機自 {start - dt.timedelta(days=400)} 起抓取", flush=True)

    ensure_csv(args.csv)
    existing, _ = read_history(args.csv)
    existing_ids = {r["record_id"] for r in existing}
    existing_closes = {}
    for r in existing:
        try:
            if r.get("price_0050"):
                existing_closes[dt.date.fromisoformat(r["date"])] = float(r["price_0050"])
        except ValueError:
            continue
    print(f"CSV 現有 {len(existing)} 列", flush=True)

    # ---- 0050 日線：STOCK_DAY 逐月抓取（暖機 13 個月；已覆蓋月份跳過）----
    warm_start = start - dt.timedelta(days=400)
    # 每月已有列數（>=18 視為已覆蓋）
    month_counts = {}
    for r in existing:
        if r["session"] == "postmarket":
            month_counts[r["date"][:7]] = month_counts.get(r["date"][:7], 0) + 1
    months = []
    y, m = end.year, end.month
    wy, wm = warm_start.year, warm_start.month
    while (y, m) >= (wy, wm):
        months.append((y, m))
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    daily = {}
    failed = []
    for (y, m) in months:
        key = f"{y}-{m:02d}"
        if month_counts.get(key, 0) >= 18:
            continue
        d, err = fetch_stock_day_month(y, m)
        if err:
            print(f"  {key} 失敗：{err}", flush=True)
            failed.append(key)
            continue
        daily.update(d)
        time.sleep(0.2)
    print(f"0050 日線新抓：{len(daily)} 個交易日；失敗月份：{failed or '無'}", flush=True)

    # ---- 合併收盤價序列（CSV 已有＋新抓）----
    all_closes = dict(existing_closes)
    for d, v in daily.items():
        if v.get("close") is not None:
            all_closes[d] = v["close"]
    closes_sorted = sorted(all_closes)
    print(f"收盤價序列：{len(closes_sorted)} 個交易日"
          f"（{closes_sorted[0]} ~ {closes_sorted[-1]}）", flush=True)

    # ---- 加權指數：yfinance ^TWII ----
    try:
        twii = fetch_twii(start, end)
        print(f"^TWII：{len(twii)} 個交易日（{min(twii)} ~ {max(twii)}）", flush=True)
    except Exception as e:
        print(f"^TWII 抓取失敗：{e}（twii 欄位留空）", flush=True)
        twii = {}

    # ---- 組裝回補列（指標由合併序列計算）----
    new_rows = []
    skipped = 0
    for d in [c for c in closes_sorted if start <= c <= end]:
        rid = f"{d.isoformat()}_postmarket"
        if rid in existing_ids:
            skipped += 1
            continue
        idx = closes_sorted.index(d)
        series = [all_closes[c] for c in closes_sorted[:idx + 1]]
        prev = series[-2] if len(series) >= 2 else None
        ma20, ma60, ma240 = _ma(series, 20), _ma(series, 60), _ma(series, 240)
        close = series[-1]
        new_rows.append({
            "record_id": rid, "date": d.isoformat(), "session": "postmarket",
            "timestamp": f"{d.isoformat()} 15:30",
            "price_0050": round(close, 2),
            "change_pct": round((close / prev - 1) * 100, 2) if prev else "",
            "twii": twii.get(d, ""),
            "bias_20ma": round((close / ma20 - 1) * 100, 2) if ma20 else "",
            "bias_60ma": round((close / ma60 - 1) * 100, 2) if ma60 else "",
            "bias_240ma": round((close / ma240 - 1) * 100, 2) if ma240 else "",
            "rsi_14": _rsi_wilder(series),
        })
    added, total = upsert_history_rows(args.csv, new_rows)
    print(f"新增 {added} 列（跳過已存在 {skipped} 列），CSV 共 {total} 列", flush=True)
    if new_rows:
        print(f"回補起訖：{new_rows[0]['date']} ~ {new_rows[-1]['date']}", flush=True)
    if failed:
        print(f"注意：以下月份未抓取成功，下次重跑會自動補抓：{', '.join(failed)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
