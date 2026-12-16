"""0050 歷史指標檔案（data/0050_history.csv）的讀寫與 upsert。

表頭固定（不可任意改名）：
record_id,date,session,timestamp,price_0050,change_pct,twii,total_score,
score_retail,score_tech,score_chip,score_news,retail_cash_status,buy_signal,
whale_net_lots,retail_net_lots,odd_lot_shares,premium_discount_pct,
margin_maint_ratio,margin_balance_chg_bn,mtx_retail_ratio,tdcc_small_pct,
tdcc_whale_pct,foreign_net_lots,gov_bank_net_bn,bias_20ma,bias_60ma,
bias_240ma,rsi_14,nsf_status

- record_id = YYYY-MM-DD_premarket / _intraday / _postmarket，唯一鍵。
- 數值欄位只放純數字；文字欄位不可含半形逗號；抓不到留空。
- retail_cash_status 限定 充足/消耗中/枯竭；
  nsf_status 限定 未進場/關注會議中/授權護盤中。
"""
import csv
import os

# （bootstrap 同 run_0050.py：讓直接執行時也能用 tw0050.* 絕對匯入）
import os as _os
import sys as _sys
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in _sys.path:
    _sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)

from tw0050.scoring import band  # ctx_to_csv_row 判斷買入燈號用

HEADER = [
    "record_id", "date", "session", "timestamp", "price_0050", "change_pct",
    "twii", "total_score", "score_retail", "score_tech", "score_chip",
    "score_news", "retail_cash_status", "buy_signal", "whale_net_lots",
    "retail_net_lots", "odd_lot_shares", "premium_discount_pct",
    "margin_maint_ratio", "margin_balance_chg_bn", "mtx_retail_ratio",
    "tdcc_small_pct", "tdcc_whale_pct", "foreign_net_lots",
    "gov_bank_net_bn", "bias_20ma", "bias_60ma", "bias_240ma", "rsi_14",
    "nsf_status",
]

SESSION_ORDER = {"premarket": 0, "intraday": 1, "postmarket": 2}

# 數值欄位（寫入時只放純數字）
NUMERIC_FIELDS = {
    "price_0050", "change_pct", "twii", "total_score", "score_retail",
    "score_tech", "score_chip", "score_news", "whale_net_lots",
    "retail_net_lots", "odd_lot_shares", "premium_discount_pct",
    "margin_maint_ratio", "margin_balance_chg_bn", "mtx_retail_ratio",
    "tdcc_small_pct", "tdcc_whale_pct", "foreign_net_lots",
    "gov_bank_net_bn", "bias_20ma", "bias_60ma", "bias_240ma", "rsi_14",
}


def ensure_csv(path):
    """若不存在、為空檔（0 位元組）或僅含空白，建立／補寫固定表頭。
    （修正：舊版只處理「不存在」，已存在但為空的檔案會被留空，
    導致後續 read_history 判定表頭不符、upsert 拒絕寫入。）"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    need = False
    if not os.path.exists(path):
        need = True
    else:
        try:
            with open(path, encoding="utf-8") as f:
                need = f.read().strip() == ""
        except OSError:
            need = True
    if need:
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
        return True
    return False


def read_history(path):
    """回傳 (rows, header_ok)。rows 為 dict 列表，依 (date, session) 排序。"""
    if not os.path.exists(path):
        return [], False
    with open(path, encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        if r.fieldnames != HEADER:
            return [], False
        rows = [dict(x) for x in r]
    rows.sort(key=lambda x: (x["date"], SESSION_ORDER.get(x["session"], 9)))
    return rows, True


def _clean_value(field, value):
    if value is None:
        return ""
    if field in NUMERIC_FIELDS:
        if value == "":
            return ""
        try:
            fv = float(value)
        except (TypeError, ValueError):
            return ""
        # 整數欄位不留小數點
        if field in ("whale_net_lots", "retail_net_lots", "odd_lot_shares",
                     "foreign_net_lots", "total_score", "score_retail",
                     "score_tech", "score_chip", "score_news"):
            return str(int(round(fv)))
        return str(round(fv, 2))
    s = str(value)
    return s.replace(",", "，").replace("\n", " ")


def upsert_history_row(path, row):
    """以 record_id 為唯一鍵 upsert 一列；寫回時依時間由舊到新排序。
    回傳 (added: bool, total_rows: int)。"""
    ensure_csv(path)
    rows, ok = read_history(path)
    if not ok:
        raise ValueError(f"{path} 表頭與固定規格不符，拒絕寫入（避免毀損歷史檔）。")
    rid = row.get("record_id")
    if not rid:
        raise ValueError("upsert 需要 record_id")
    clean = {k: _clean_value(k, row.get(k, "")) for k in HEADER}
    clean["record_id"] = rid
    added = True
    for i, r in enumerate(rows):
        if r["record_id"] == rid:
            rows[i] = clean
            added = False
            break
    else:
        rows.append(clean)
    rows.sort(key=lambda x: (x["date"], SESSION_ORDER.get(x["session"], 9)))
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HEADER})
    return added, len(rows)


def upsert_history_rows(path, new_rows):
    """批次 upsert，回傳 (added_count, total_rows)。"""
    ensure_csv(path)
    rows, ok = read_history(path)
    if not ok:
        raise ValueError(f"{path} 表頭與固定規格不符，拒絕寫入。")
    by_id = {r["record_id"]: r for r in rows}
    added = 0
    for row in new_rows:
        rid = row.get("record_id")
        if not rid:
            continue
        clean = {k: _clean_value(k, row.get(k, "")) for k in HEADER}
        clean["record_id"] = rid
        if rid not in by_id:
            added += 1
        by_id[rid] = clean
    rows = sorted(by_id.values(),
                  key=lambda x: (x["date"], SESSION_ORDER.get(x["session"], 9)))
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HEADER})
    return added, len(rows)


# ---------------------------------------------------------------------------
# ctx -> CSV 列（由 run_0050.py 的 build_context 產出，寫入歷史檔）
# ---------------------------------------------------------------------------
def ctx_to_csv_row(ctx, session, gen_time):
    """把 ctx 轉成 data/0050_history.csv 的一列。
    抓不到的欄位留空（絕不編造）；若 Fugle 盤中逐筆有統計大戶/散戶買賣超，則一併記錄。
    session 為 CLI 值（pre/intra/close），須映射為 CSV 時段
    （premarket/intraday/postmarket）。"""
    # CLI session -> CSV session
    csv_session = {"pre": "premarket", "intra": "intraday",
                   "close": "postmarket"}.get(session, session)
    t = ctx["tech"]
    raw = ctx.get("raw") or {}
    t86 = raw.get("t86") or {}
    fugle = raw.get("fugle") or {}
    tdcc = raw.get("tdcc") or {}
    taiex = ctx.get("taiex") or {}
    stage = ctx["stage"]
    cash = {1: "充足", 2: "消耗中", 3: "枯竭"}.get(stage, "")
    nsf_map = {"active": "授權護盤中", "standby": "關注會議中",
               "exit": "未進場", "none": "未進場"}
    nsf = nsf_map.get(raw.get("nsf", "none"), "未進場")
    price = t["last_close"]
    prev = t["prev_close"]
    chg = (price / prev - 1) * 100 if prev else None
    # 大戶／外資買賣超：盤後優先用 T86 股數→張；盤中無 T86 時改用 Fugle 大戶買賣力（張）
    whale_lots = None
    if t86.get("ok"):
        tot = t86.get("total_net_shares")
        whale_lots = int(round(tot / 1000)) if tot is not None else None
    elif session == "intra" and fugle.get("ok"):
        whale_lots = fugle.get("whale_net_lots")
    retail_lots = fugle.get("retail_net_lots") if fugle.get("ok") else None
    foreign_lots = None
    if t86.get("ok"):
        f = t86.get("foreign_net_shares")
        foreign_lots = int(round(f / 1000)) if f is not None else None
    # 零股：優先盤中零股（extras / Fugle），否則 TWT53U 盤後零股
    odd_shares = raw.get("odd_intraday_shares")
    if odd_shares is None and session == "intra" and fugle.get("ok"):
        odd_shares = fugle.get("oddlot_shares")
    if odd_shares is None and (raw.get("odd") or {}).get("ok"):
        odd_shares = raw["odd"].get("shares")
    # 小台散戶多空比：extras 須給數字（mtx_retail_ratio）；字串版不解析
    mtx = raw.get("mtx_retail_ratio")
    if isinstance(mtx, str):
        mtx = None
    return {
        "record_id": f"{ctx['date'].isoformat()}_{csv_session}",
        "date": ctx["date"].isoformat(), "session": csv_session,
        "timestamp": gen_time,
        "price_0050": round(price, 2) if price is not None else "",
        "change_pct": round(chg, 2) if chg is not None else "",
        "twii": (round(taiex["close"], 2)
                 if isinstance(taiex.get("close"), (int, float)) else ""),
        "total_score": ctx["score_total"],
        "score_retail": ctx["scores_detail"]["s1"],
        "score_tech": ctx["scores_detail"]["s2"],
        "score_chip": ctx["scores_detail"]["s3"],
        "score_news": ctx["scores_detail"]["s4"],
        "retail_cash_status": cash,
        "buy_signal": band(ctx["score_total"])[1],
        "whale_net_lots": whale_lots if whale_lots is not None else "",
        "retail_net_lots": retail_lots if retail_lots is not None else "",
        "odd_lot_shares": odd_shares if odd_shares is not None else "",
        "premium_discount_pct": (round(raw["premium"], 2)
                                 if raw.get("premium") is not None else ""),
        "margin_maint_ratio": (round(raw["maint_rate"], 2)
                               if raw.get("maint_rate") is not None else ""),
        "margin_balance_chg_bn": (round(raw["margin_chg_yi"], 2)
                                  if raw.get("margin_chg_yi") is not None else ""),
        "mtx_retail_ratio": mtx if mtx is not None else "",
        "tdcc_small_pct": (round(tdcc["retail_le50_pct"], 2)
                           if tdcc.get("ok") and tdcc.get("retail_le50_pct") is not None else ""),
        "tdcc_whale_pct": (round(tdcc["big_ge1000_pct"], 2)
                           if tdcc.get("ok") and tdcc.get("big_ge1000_pct") is not None else ""),
        "foreign_net_lots": foreign_lots if foreign_lots is not None else "",
        "gov_bank_net_bn": (raw.get("gov_bank_net_bn")
                            if isinstance(raw.get("gov_bank_net_bn"), (int, float)) else ""),
        "bias_20ma": round(t["dev20"], 2) if t.get("dev20") is not None else "",
        "bias_60ma": round(t["dev60"], 2) if t.get("dev60") is not None else "",
        "bias_240ma": round(t["dev240"], 2) if t.get("dev240") is not None else "",
        "rsi_14": t.get("rsi14") if t.get("rsi14") is not None else "",
        "nsf_status": nsf,
    }
