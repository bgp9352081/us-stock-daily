#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公開資料抓取：證交所、期交所、集保、元大投信、新聞（經排程代理補充）。

本模組由 live 腳本 tw0050_report.py 拆出，函式行為與原版完全一致：
每個抓取函式回傳 dict（含 value / date / source / ok / note），
抓不到時 ok=False 並附 note，絕不編造數字。所有來源皆為公開端點，
不需任何 API Key。

主要資料來源（皆於 2026-12-11 實測驗證）：
  - 0050 日線：TWSE STOCK_DAY 月線端點（一次一個月，抓 13 個月算 240MA）
  - 三大法人全市場：TWSE BFI82U 舊式端點（回傳最新日期，以回傳 date 為準）
  - 0050 三大法人：TWSE T86（須帶 selectType=ALL，預設只回 7 列）
  - 大盤融資融券：TWSE MI_MARGN（當日資料約 19:00 後才公布）
  - 大盤融資維持率＋外資台指期淨空單：FunSTX 籌碼表（靜態 HTML 表格）
  - 0050 零股成交量：TWSE TWT53U 盤後零股交易行情單
  - 集保週資料：HiStock 集保戶股權分散表（TDCC 資料鏡像）
  - 0050 淨值／折溢價：Goodinfo 當日淨值（extras 優先，程式自抓為備援；
    鉅亨網落後一日淨值已停用，避免同日分數因來源跳動）
  - 美股／S&P／費半／台積電 ADR：yfinance（僅美股；0050 不用 yfinance）
  - 0050 即時價（盤中）：TWSE MIS getStockInfo.jsp
"""
import datetime as dt
import json
import os
import re
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}



HOLIDAYS_2026 = {"2026-12-25"}



HOLIDAYS_2027 = {
    "2027-01-01", "2027-02-02", "2027-02-03", "2027-02-04", "2027-02-05",
    "2027-02-08", "2027-02-09", "2027-02-10", "2027-03-01", "2027-04-05",
    "2027-04-06", "2027-04-30", "2027-06-09", "2027-09-15", "2027-09-28",
    "2027-10-11", "2027-10-25", "2027-12-24", "2027-12-31",
}



HOLIDAYS = HOLIDAYS_2026 | HOLIDAYS_2027



def is_trading_day(d: dt.date) -> bool:
    """平日且不在休市日表內。另需以當日成交資料交叉驗證（見 main）。"""
    if d.weekday() >= 5:
        return False
    return d.isoformat() not in HOLIDAYS



def prev_trading_day(d: dt.date, n: int = 1) -> dt.date:
    cur = d
    while n > 0:
        cur -= dt.timedelta(days=1)
        if is_trading_day(cur):
            n -= 1
    return cur



def http_get(url, timeout=30, tries=3):
    """GET（含重試：TWSE 端點偶爾回 307/429/5xx，屬暫時性，退避重試）。
    urllib 預設會跟隨 301/302/307，但負載平衡器偶發的 307 仍可能以 HTTPError
    拋出，重試即可恢復。"""
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            if i < tries - 1:
                time.sleep(2 * (i + 1))
    raise last



def http_get_json(url, timeout=30):
    return json.loads(http_get(url, timeout=timeout).decode("utf-8", "ignore"))



def num(s):
    """'1,234,567' / '4,334.03' / '-50.19' -> float；無法解析回 None。"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).replace(",", "").replace("+", "").strip()
    if s in ("", "--", "---", "----"):
        return None
    try:
        return float(s)
    except ValueError:
        return None



def fmt_int(x):
    return f"{int(round(x)):,}" if x is not None else "—"



def fmt_money_yi(x):
    """元 -> 億元字串。"""
    return f"{x / 1e8:,.2f} 億" if x is not None else "—"



def fetch_stock_day_month(y, m, cache_dir=None, allow_cache=False):
    """TWSE STOCK_DAY 單月：回傳 (out, err)，out 為 {date: {...}}。
    已完成之歷史月份若允許快取，可從 cache_dir 讀取／寫入，避免重複打 TWSE。"""
    cache_path = None
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        cache_path = os.path.join(cache_dir, f"stock_day_0050_{y}_{m:02d}.json")
        if allow_cache and os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    cached = json.load(f)
                return {dt.date.fromisoformat(k): v for k, v in cached.items()}, ""
            except Exception:
                pass

    url = (f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
           f"?date={y}{m:02d}01&stockNo=0050&response=json")
    try:
        d = http_get_json(url)
    except Exception as e:
        return {}, f"STOCK_DAY {y}-{m:02d} 抓取失敗：{e}"
    if d.get("stat") != "OK":
        return {}, f"STOCK_DAY {y}-{m:02d} stat={d.get('stat')}"
    out = {}
    for row in d.get("data", []):
        try:
            roc = row[0].split("/")  # 115/12/11
            date = dt.date(int(roc[0]) + 1911, int(roc[1]), int(roc[2]))
            out[date] = {
                "open": num(row[3]), "high": num(row[4]), "low": num(row[5]),
                "close": num(row[6]), "chg": num(row[7]),
                "volume": num(row[1]), "value": num(row[2]),
                "txn": num(row[8]),
            }
        except Exception:
            continue
    if cache_path and allow_cache and out:
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump({k.isoformat(): v for k, v in out.items()}, f, ensure_ascii=False)
        except Exception:
            pass
    return out, ""



def fetch_stock_day_months(end_date: dt.date, months: int = 13, cache_dir=None):
    """TWSE STOCK_DAY：一次一個月，抓回最近 months 個月的 0050 日線。
    回傳 ({date: {...}}, err_str)；單月失敗不中止其餘月份，並對已完結歷史月份使用快取。"""
    out, errs = {}, []
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    y, m = end_date.year, end_date.month
    for idx in range(months):
        is_completed_month = (y, m) < (today.year, today.month)
        d, err = fetch_stock_day_month(y, m, cache_dir=cache_dir, allow_cache=is_completed_month)
        if err:
            errs.append(err)
        else:
            out.update(d)
        if idx < months - 1 and not (cache_dir and is_completed_month):
            time.sleep(0.25)
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    return out, "；".join(errs)



def fetch_bfi82u(date: dt.date = None):
    """三大法人買賣金額統計表（全市場）。優先使用支援指定日期之 RWD 端點；
    若 date 為 None 則退回最新可用日期。"""
    if date is not None:
        ds = date.strftime("%Y%m%d")
        url = (f"https://www.twse.com.tw/rwd/zh/fund/BFI82U"
               f"?response=json&dayDate={ds}&type=day")
    else:
        url = ("https://www.twse.com.tw/fund/BFI82U?response=json"
               "&selectType=ALLBUT0999")
    try:
        d = http_get_json(url)
    except Exception as e:
        return {"ok": False, "note": f"BFI82U 抓取失敗：{e}"}
    if d.get("stat") != "OK":
        return {"ok": False, "note": f"BFI82U stat={d.get('stat')}"}
    rows = {r[0]: num(r[3]) for r in d.get("data", []) if len(r) >= 4}
    return {"ok": True, "date": d.get("date"), "source": "TWSE BFI82U",
            "foreign": rows.get("外資及陸資(不含外資自營商)"),
            "trust": rows.get("投信"),
            "dealer_self": rows.get("自營商(自行買賣)"),
            "dealer_hedge": rows.get("自營商(避險)"),
            "total": rows.get("合計")}



def fetch_t86(date: dt.date):
    """三大法人買賣超日報（個股）。必須帶 selectType=ALL，否則只回 7 列。"""
    ds = date.strftime("%Y%m%d")
    url = (f"https://www.twse.com.tw/rwd/zh/fund/T86?date={ds}"
           f"&response=json&selectType=ALL")
    try:
        d = http_get_json(url, timeout=60)
    except Exception as e:
        return {"ok": False, "note": f"T86 抓取失敗：{e}"}
    if d.get("stat") != "OK":
        return {"ok": False, "note": f"T86 stat={d.get('stat')}（{d.get('date')}）"}
    for r in d.get("data", []):
        if r and r[0] == "0050":
            return {"ok": True, "date": d.get("date"), "source": "TWSE T86",
                    "foreign_net_shares": num(r[4]),
                    "trust_net_shares": num(r[10]),
                    "dealer_net_shares": num(r[11]),
                    "total_net_shares": num(r[18])}
    return {"ok": False, "note": f"T86 {ds} 無 0050 列（共 {len(d.get('data', []))} 列）"}



def fetch_margin(date: dt.date):
    """大盤融資融券（MI_MARGN）。當日資料約 19:00 後才公布；若當日無資料，
    自動往前找最近一個交易日，並標註實際資料日期。"""
    d = date
    for _ in range(5):
        ds = d.strftime("%Y%m%d")
        url = (f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN"
               f"?date={ds}&response=json")
        try:
            j = http_get_json(url)
        except Exception:
            j = {"stat": "ERR"}
        if j.get("stat") == "OK":
            tables = j.get("tables", [])
            data = tables[0].get("data", []) if tables else []
            vals = {}
            for row in data:
                if row[0].startswith("融資(交易單位)"):
                    vals["margin_units"] = num(row[4 + 1])  # 今日餘額
                    vals["margin_units_prev"] = num(row[4])
                elif row[0].startswith("融券(交易單位)"):
                    vals["short_units"] = num(row[5])
                elif row[0].startswith("融資金額"):
                    vals["margin_amount"] = num(row[5]) * 1000  # 仟元 -> 元
                    vals["margin_amount_prev"] = num(row[4]) * 1000
            vals["ok"] = True
            vals["date"] = d
            vals["source"] = "TWSE MI_MARGN"
            vals["requested_date"] = date
            return vals
        d = prev_trading_day(d)
    return {"ok": False, "note": f"MI_MARGN 連 5 個交易日無資料（自 {date} 起）"}



def fetch_margin_stock(date: dt.date):
    """0050 個股融資融券餘額（openapi MI_MARGN，全市場逐檔表）。
    注意：此端點約落後 1 日（請求當日會回傳前一日資料），且列中無日期欄位；
    呼叫端須以 www MI_MARGN 決定的最新可用日傳入，並以該日標註。"""
    ds = date.strftime("%Y%m%d")
    url = f"https://openapi.twse.com.tw/v1/exchangeReport/MI_MARGN?date={ds}"
    try:
        d = http_get_json(url, timeout=60)
    except Exception as e:
        return {"ok": False, "note": f"openapi MI_MARGN 抓取失敗：{e}"}
    if not isinstance(d, list):
        return {"ok": False, "note": "openapi MI_MARGN 回傳非陣列"}
    for r in d:
        if r.get("股票代號") == "0050":
            prev = num(r.get("融資前日餘額"))
            today = num(r.get("融資今日餘額"))
            return {"ok": True, "date": date, "source": "TWSE openapi MI_MARGN（個股）",
                    "margin_units": today, "margin_prev": prev,
                    "margin_chg_pct": ((today / prev - 1) * 100
                                       if prev and today else None),
                    "short_units": num(r.get("融券今日餘額")),
                    "short_prev": num(r.get("融券前日餘額"))}
    return {"ok": False, "note": f"openapi MI_MARGN {ds} 無 0050 列"}



def fetch_odd_lot(date: dt.date):
    """0050 盤後零股成交量（TWT53U 盤後零股交易行情單）。"""
    ds = date.strftime("%Y%m%d")
    url = (f"https://www.twse.com.tw/rwd/zh/afterTrading/TWT53U"
           f"?date={ds}&response=json")
    try:
        d = http_get_json(url)
    except Exception as e:
        return {"ok": False, "note": f"TWT53U 抓取失敗：{e}"}
    if d.get("stat") != "OK":
        return {"ok": False, "note": f"TWT53U stat={d.get('stat')}"}
    for r in d.get("data", []):
        if r and r[0] == "0050":
            return {"ok": True, "date": date, "source": "TWSE TWT53U",
                    "shares": num(r[2]), "txns": num(r[3]),
                    "amount": num(r[4]), "price": num(r[5])}
    return {"ok": False, "note": f"TWT53U {ds} 無 0050 列"}



def fetch_odd_lot_history(end_date: dt.date, days: int = 6):
    """抓最近 days 個交易日的 0050 零股量，供熱度比較（中位數基準）。"""
    hist = {}
    d = end_date
    tries = 0
    while len(hist) < days and tries < days + 5:
        r = fetch_odd_lot(d)
        if r.get("ok"):
            hist[d] = r["shares"]
        d = prev_trading_day(d)
        tries += 1
    return hist



def fetch_taiex(date: dt.date):
    """加權指數收盤（openapi MI_INDEX；以回傳日期驗證）。"""
    ds = date.strftime("%Y%m%d")
    url = f"https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX?date={ds}"
    try:
        d = http_get_json(url)
    except Exception as e:
        return {"ok": False, "note": f"MI_INDEX 抓取失敗：{e}"}
    for r in d if isinstance(d, list) else []:
        if r.get("指數") == "發行量加權股價指數":
            roc = r["日期"]  # 1151211
            dd = dt.date(int(roc[:3]) + 1911, int(roc[3:5]), int(roc[5:7]))
            if dd != date:
                return {"ok": False,
                        "note": f"MI_INDEX 回傳日期 {dd.isoformat()} 與請求 {date.isoformat()} "
                                f"不符（端點約落後 1 日），改用 FunSTX／yfinance 交叉值。"}
            return {"ok": True, "date": dd, "source": "TWSE MI_INDEX",
                    "close": num(r["收盤指數"]), "chg_pct": num(r["漲跌百分比"]),
                    "chg_pts": num(r["漲跌點數"])}
    return {"ok": False, "note": f"MI_INDEX {ds} 無加權指數列"}



def fetch_funstx_chips():
    """FunSTX 籌碼表：三大法人現貨、外資台指期未平倉淨部位、上市融資餘額、
    上市融資維持率、融券餘額（靜態 HTML 表格，可直接解析）。"""
    url = "https://funstx.com/chips/"
    try:
        html = http_get(url, timeout=40).decode("utf-8", "ignore")
    except Exception as e:
        return {"ok": False, "note": f"FunSTX 抓取失敗：{e}"}
    rows = {}
    pat = re.compile(
        r"<tr><td>(20\d\d-\d\d-\d\d)</td><td>([\d,\.]+)</td>"
        r"<td[^>]*>([+\-\d,\.]+)</td><td[^>]*>([+\-\d,\.]+)</td>"
        r"<td[^>]*>([+\-\d,\.]+)</td><td[^>]*><strong>([+\-\d,\.]+)</strong></td>"
        r"<td>([+\-\d,]+) \(([+\-\d,]+)\)</td>"
        r"<td>(?:([\d,\.]+)(?: \(([+\-\d,\.]+)\))?|--)</td>"
        r"<td>(?:([\d\.]+)%|--)</td><td>([\d,]+|--)</td></tr>")
    for m in pat.finditer(html):
        ds = m.group(1)
        rows[ds] = {
            "taiex": num(m.group(2)),
            "foreign": num(m.group(3)), "trust": num(m.group(4)),
            "dealer": num(m.group(5)), "total": num(m.group(6)),
            "fut_net": num(m.group(7)), "fut_chg": num(m.group(8)),
            "margin_amt_yi": num(m.group(9)), "margin_chg_yi": num(m.group(10)),
            "maint_rate": num(m.group(11)), "short_units": num(m.group(12)),
        }
    if not rows:
        return {"ok": False, "note": "FunSTX 表格解析不到任何列"}
    return {"ok": True, "source": "FunSTX 籌碼表（彙整 TWSE＋TAIFEX 官方統計）",
            "rows": rows}



def fetch_histock_equity():
    """集保戶股權分散表（HiStock，TDCC 資料鏡像）。回傳各級距人數/股數/佔比。"""
    url = "https://histock.tw/stock/equity.aspx?no=0050"
    try:
        html = http_get(url, timeout=40).decode("utf-8", "ignore")
    except Exception as e:
        return {"ok": False, "note": f"HiStock 抓取失敗：{e}"}
    m = re.search(r"資料日期[：:]\s*(\d{4}-\d{2}-\d{2})", html)
    data_date = m.group(1) if m else None
    # 級距列：<td>1-999</td> ... 人數、股數、佔比；合計列為 <td>合  計</td>（雙空格）
    pat = re.compile(
        r"<td[^>]*>\s*([\d,]+-?[\d,]*|[\d,]+以上|合\s*計)\s*</td>\s*"
        r"<td[^>]*>\s*([\d,]+|-)\s*</td>\s*"
        r"<td[^>]*>\s*([\d,]+|-)\s*</td>\s*"
        r"<td[^>]*>\s*([\d\.]+)\s*</td>")
    bands = {}
    for mm in pat.finditer(html):
        bands[mm.group(1).replace(",", "").replace(" ", "")] = {
            "holders": num(mm.group(2)), "shares": num(mm.group(3)),
            "pct": num(mm.group(4))}
    if not bands:
        return {"ok": False, "note": "HiStock 股權分散表解析不到級距列"}
    total = bands.get("合計", {})
    # 50 張以下散戶 = 1-999 + 1,000-5,000 + ... + 40,001-50,000（股）
    retail_keys = ["1-999", "1000-5000", "5001-10000", "10001-15000",
                   "15001-20000", "20001-30000", "30001-40000", "40001-50000"]
    retail_pct = sum((bands.get(k, {}).get("pct") or 0) for k in retail_keys)
    retail_holders = sum((bands.get(k, {}).get("holders") or 0) for k in retail_keys)
    # 千張大戶 = 1,000,001 股以上
    big = bands.get("1000001以上", {})
    return {"ok": True, "date": data_date, "source": "HiStock 集保戶股權分散表（TDCC 資料）",
            "bands": bands,
            "retail_le50_pct": retail_pct, "retail_le50_holders": retail_holders,
            "big_ge1000_pct": big.get("pct"), "big_ge1000_holders": big.get("holders"),
            "total_holders": total.get("holders"), "total_shares": total.get("shares")}



def fetch_goodinfo_nav():
    """0050 淨值/折溢價（Goodinfo ETF 明細頁，當日淨值）。

    折溢價來源統一用 Goodinfo（2026-12-16 決定）：鉅亨網淨值約落後
    1 日，與 Goodinfo 當日淨值同日可差 6 分，已停用為備援。
    注意：Goodinfo 對程式化抓取常回 403（2026-12-16 實測，curl_cffi
    chrome TLS 偽裝亦然）；抓不到就回 ok=False，由呼叫端以中性計分，
    排程 extras 帶入的 Goodinfo 淨值仍為主要來源。"""
    url = "https://goodinfo.tw/tw/ETFDetail.asp?STOCK_ID=0050"
    html = None
    try:
        from curl_cffi import requests as cffi_req
        resp = cffi_req.get(url, impersonate="chrome120", timeout=25,
                            headers={"Accept-Language": "zh-TW,zh;q=0.9",
                                     "Referer": "https://goodinfo.tw/"})
        if resp.status_code == 200:
            html = resp.text
        else:
            return {"ok": False,
                    "note": f"Goodinfo 抓取失敗：HTTP {resp.status_code}"}
    except Exception as e:
        return {"ok": False,
                "note": f"Goodinfo 抓取失敗：{str(e).split('.')[0][:60]}"}
    # 淨值與折溢價欄位（頁面標籤後接數值，容忍 HTML 標籤間隔）
    m_nav = re.search(r"淨值(?:日期)?[^0-9]{0,80}?(\d{2,3}\.\d{2})", html)
    m_prem = re.search(r"折溢價[^+\-0-9]{0,80}?([+\-]?\d+\.\d+)\s*%", html)
    m_date = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", html)
    if not m_nav or not m_prem:
        return {"ok": False, "note": "Goodinfo 頁面解析不到 0050 淨值/折溢價"}
    nav_date = None
    if m_date:
        nav_date = (f"{m_date.group(1)}-{int(m_date.group(2)):02d}"
                    f"-{int(m_date.group(3)):02d}")
    return {"ok": True, "source": "Goodinfo 淨值",
            "nav": num(m_nav.group(1)), "premium_pct": num(m_prem.group(1)),
            "date": nav_date,
            "date_note": "Goodinfo 當日淨值" + (f"（{nav_date}）" if nav_date else "")}


def fetch_mis_realtime():
    """0050 即時價量（TWSE MIS，盤中使用）。回傳現價、漲跌、成交量、零股量。"""
    url = ("https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
           "?ex_ch=tse_0050.tw&json=1")
    try:
        d = http_get_json(url, timeout=20)
    except Exception as e:
        return {"ok": False, "note": f"MIS 抓取失敗：{e}"}
    arr = d.get("msgArray", [])
    if not arr:
        return {"ok": False, "note": "MIS 無 msgArray"}
    r = arr[0]
    # pz/z 有時回傳 "-"（2026-12-16 盤中實測），改以 trade.z 最近成交價為準
    price = (num(r.get("pz")) or num(r.get("z"))
             or num((r.get("trade") or {}).get("z")))
    return {"ok": True, "source": "TWSE MIS 即時報價",
            "price": price, "open": num(r.get("o")),
            "high": num(r.get("h")), "low": num(r.get("l")),
            "prev_close": num(r.get("y")),
            "volume": num(r.get("v")), "odd_lot_shares": num(r.get("ov")),
            "time": r.get("tlong"), "date": r.get("d")}



def fetch_us_markets(as_of: dt.date = None):
    """前一日美股（yfinance，僅美股）：S&P500、費半、台積電 ADR、Nasdaq 100。
    若傳入歷史日期 as_of，改抓截至 as_of 的區間，避免重跑過去日期時引入未來資訊。"""
    try:
        import yfinance as yf
    except Exception as e:
        return {"ok": False, "note": f"yfinance 未安裝：{e}"}
    out = {"ok": True, "source": "yfinance（美股）", "items": {}}
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    use_range = as_of is not None and as_of < today
    for sym, name in [("^GSPC", "S&P500"), ("^SOX", "費半 SOX"),
                      ("TSM", "台積電 ADR"), ("^NDX", "Nasdaq 100")]:
        try:
            t = yf.Ticker(sym)
            if use_range:
                h = t.history(
                    start=(as_of - dt.timedelta(days=10)).isoformat(),
                    end=(as_of + dt.timedelta(days=1)).isoformat(),
                    interval="1d", auto_adjust=False)
            else:
                h = t.history(period="5d", interval="1d", auto_adjust=False)
            if len(h) < 2:
                out["items"][name] = {"ok": False}
                continue
            c = h["Close"]
            out["items"][name] = {
                "ok": True, "date": c.index[-1].date().isoformat(),
                "close": round(float(c.iloc[-1]), 2),
                "chg_pct": round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2),
            }
        except Exception as e:
            out["items"][name] = {"ok": False, "note": str(e)}
    return out


def _strip_tags(html_fragment: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_fragment)).strip()


def _resolve_mmdd_dates(mmdd_tokens, anchor_date: dt.date):
    """將 MoneyDJ CZBM0.DJBCD 的 MMDD 序列還原為遞增 YYYY-MM-DD（處理跨年）。"""
    if not mmdd_tokens:
        return []
    parsed = []
    for tok in mmdd_tokens:
        s = tok.strip().zfill(4)
        if len(s) != 4 or not s.isdigit():
            parsed.append(None)
            continue
        parsed.append((int(s[:2]), int(s[2:])))
    # 從最後一筆有效日期往回推算年份
    dates = [None] * len(parsed)
    cur_year = anchor_date.year
    last_valid = next((p for p in reversed(parsed) if p is not None), None)
    if last_valid is not None and last_valid[0] > anchor_date.month + 1:
        cur_year -= 1
    next_month = None
    for idx in range(len(parsed) - 1, -1, -1):
        item = parsed[idx]
        if item is None:
            continue
        m, d = item
        if next_month is not None and m > next_month:
            cur_year -= 1
        next_month = m
        try:
            dates[idx] = dt.date(cur_year, m, d).isoformat()
        except ValueError:
            dates[idx] = None
    return dates


def fetch_moneydj_retail():
    """MoneyDJ ZBM 大盤散戶指標（買進指標 %、賣出指標 %、近 ~90 日序列）。
    公式：散戶買進指標 = (融資買進+融券回補)/(成交量-當沖量)；
         散戶賣出指標 = (融資賣出+融券賣出)/(成交量-當沖量)。"""
    zbm_url = "https://www.moneydj.com/Z/ZB/ZBM/ZBM.djhtm"
    hist_url = "https://www.moneydj.com/Z/ZB/ZBM/CZBM0.DJBCD?a=0"
    taipei_today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()

    buy_pct = sell_pct = None
    zbm_date = None
    note_parts = []
    try:
        html = http_get(zbm_url, timeout=25).decode("big5", "ignore")
        m_row = re.search(
            r"上市\s*\(\s*(\d{1,2})/(\d{1,2})\s*\).*?</tr>",
            html, re.S,
        )
        if m_row:
            m_mon, m_day = int(m_row.group(1)), int(m_row.group(2))
            yr = taipei_today.year - (1 if m_mon > taipei_today.month + 1 else 0)
            zbm_date = dt.date(yr, m_mon, m_day).isoformat()
            row_txt = _strip_tags(m_row.group(0))
            pcts = re.findall(r"([+-]?\d+(?:\.\d+)?)%", row_txt)
            if len(pcts) >= 2:
                buy_pct = num(pcts[-2])
                sell_pct = num(pcts[-1])
    except Exception as e:
        note_parts.append(f"ZBM.djhtm 失敗：{e}")

    history = {}
    try:
        raw = http_get(hist_url, timeout=25).decode("ascii", "ignore").strip()
        parts = raw.split()
        if len(parts) >= 3:
            d_toks = parts[0].split(",")
            b_toks = parts[1].split(",")
            s_toks = parts[2].split(",")
            t_toks = parts[3].split(",") if len(parts) >= 4 else []
            anchor = dt.date.fromisoformat(zbm_date) if zbm_date else taipei_today
            iso_dates = _resolve_mmdd_dates(d_toks, anchor)
            for idx, iso in enumerate(iso_dates):
                if not iso or idx >= len(b_toks) or idx >= len(s_toks):
                    continue
                b = num(b_toks[idx])
                s = num(s_toks[idx])
                if b is None or s is None:
                    continue
                rec = {
                    "buy_pct": round(b, 2),
                    "sell_pct": round(s, 2),
                    "net_pct": round(b - s, 2),
                }
                if idx < len(t_toks) and num(t_toks[idx]) is not None:
                    rec["taiex"] = round(num(t_toks[idx]), 2)
                history[iso] = rec
    except Exception as e:
        note_parts.append(f"CZBM0.DJBCD 失敗：{e}")

    if (buy_pct is None or sell_pct is None) and history:
        latest_iso = sorted(history)[-1]
        zbm_date = zbm_date or latest_iso
        buy_pct = history[latest_iso]["buy_pct"]
        sell_pct = history[latest_iso]["sell_pct"]

    if buy_pct is None or sell_pct is None:
        return {"ok": False, "note": "; ".join(note_parts) or "MoneyDJ ZBM 解析失敗"}

    net_pct = round(buy_pct - sell_pct, 2)
    return {
        "ok": True,
        "source": "MoneyDJ ZBM 大盤散戶指標",
        "date": zbm_date,
        "buy_pct": round(buy_pct, 2),
        "sell_pct": round(sell_pct, 2),
        "net_pct": net_pct,
        "history": history,
        "note": "; ".join(note_parts),
    }


def fetch_fear_greed():
    """CNN Fear & Greed Index（需 chrome TLS 指紋；取當日分數、評級與近 1 年每日歷史）。"""
    url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
    payload = None
    err = None
    try:
        from curl_cffi import requests as cffi_req
        resp = cffi_req.get(url, impersonate="chrome120", timeout=25)
        resp.raise_for_status()
        payload = resp.json()
    except Exception as e:
        err = str(e)
        try:
            payload = http_get_json(url, timeout=25)
        except Exception as e2:
            return {"ok": False, "note": f"CNN Fear & Greed 抓取失敗：{err} / {e2}"}

    fg = (payload or {}).get("fear_and_greed") or {}
    score = num(fg.get("score"))
    rating = str(fg.get("rating") or "").strip()
    ts = str(fg.get("timestamp") or "")
    fg_date = ts[:10] if len(ts) >= 10 and ts[4] == "-" else None

    history = {}
    hist_arr = ((payload or {}).get("fear_and_greed_historical") or {}).get("data") or []
    for item in hist_arr:
        x_ms = item.get("x")
        y_val = num(item.get("y"))
        if x_ms is None or y_val is None:
            continue
        iso = dt.datetime.fromtimestamp(float(x_ms) / 1000.0, tz=dt.timezone.utc).date().isoformat()
        history[iso] = {
            "score": round(float(y_val), 2),
            "rating": str(item.get("rating") or "").strip(),
        }

    if score is None and history:
        latest_iso = sorted(history)[-1]
        fg_date = fg_date or latest_iso
        score = history[latest_iso]["score"]
        rating = history[latest_iso]["rating"]

    if score is None:
        return {"ok": False, "note": "CNN Fear & Greed 無效數值"}

    return {
        "ok": True,
        "source": "CNN Fear & Greed Index",
        "date": fg_date,
        "score": round(float(score), 2),
        "rating": rating,
        "history": history,
    }


def _load_dotenv():
    """從專案根目錄 .env 載入未設定之環境變數（不覆蓋已存在環境變數，零外部依賴）。"""
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k:
                    os.environ.setdefault(k, v)
    except OSError:
        pass


def compute_fugle_tick_flow(ticks, quote=None, oddlot_shares=None,
                            whale_lots: int = 10, retail_max_lots: int = 5):
    """純函式：將 Fugle 逐筆成交（ticks）與即時報價（quote）統計為大戶／散戶買賣力。
    分級口徑（與永豐金大戶投 0050 實測校正一致）：
      - 外盤（主動買）：成交價 >= 賣一價 ask
      - 內盤（主動賣）：成交價 <= 買一價 bid
      - 大戶單：單筆 >= whale_lots 張（預設 10 張，約 87 萬～100 萬元以上）
      - 散戶單：單筆 <= retail_max_lots 張（預設 5 張）
    """
    wb = ws = rb = rs = 0
    w_val = r_val = 0.0
    w_tot = r_tot = all_lots = 0
    valid_ticks = 0

    for t in (ticks or []):
        if t.get("serial") == 99999999:
            continue
        p = num(t.get("price"))
        sz = t.get("size")
        b = num(t.get("bid"))
        a = num(t.get("ask"))
        if p is None or sz is None or b is None or a is None or b <= 0 or a <= 0:
            continue
        lots = int(sz)
        if lots <= 0:
            continue
        all_lots += lots
        valid_ticks += 1
        side = 1 if p >= a else (-1 if p <= b else 0)
        if side == 0:
            continue
        if lots >= whale_lots:
            if side > 0:
                wb += lots
            else:
                ws += lots
            w_val += p * lots
            w_tot += lots
        elif lots <= retail_max_lots:
            if side > 0:
                rb += lots
            else:
                rs += lots
            r_val += p * lots
            r_tot += lots

    tot = (quote or {}).get("total") or {}
    outer_lots = int(tot.get("tradeVolumeAtAsk") or 0) if tot else None
    inner_lots = int(tot.get("tradeVolumeAtBid") or 0) if tot else None
    outer_ratio = (
        round(outer_lots / (outer_lots + inner_lots) * 100.0, 1)
        if outer_lots is not None and inner_lots is not None and (outer_lots + inner_lots) > 0
        else None
    )
    bids = (quote or {}).get("bids") or []
    asks = (quote or {}).get("asks") or []
    bid5_lots = sum(int(x.get("size") or 0) for x in bids[:5]) if bids else None
    ask5_lots = sum(int(x.get("size") or 0) for x in asks[:5]) if asks else None

    return {
        "ok": True,
        "valid_ticks": valid_ticks,
        "all_tick_lots": all_lots,
        "whale_lots_threshold": whale_lots,
        "retail_max_lots_threshold": retail_max_lots,
        "whale_buy_lots": wb,
        "whale_sell_lots": ws,
        "whale_net_lots": wb - ws,
        "whale_avg_price": round(w_val / w_tot, 2) if w_tot > 0 else None,
        "whale_share_pct": round(w_tot / all_lots * 100.0, 1) if all_lots > 0 else None,
        "retail_buy_lots": rb,
        "retail_sell_lots": rs,
        "retail_net_lots": rb - rs,
        "retail_avg_price": round(r_val / r_tot, 2) if r_tot > 0 else None,
        "retail_share_pct": round(r_tot / all_lots * 100.0, 1) if all_lots > 0 else None,
        "outer_lots": outer_lots,
        "inner_lots": inner_lots,
        "outer_ratio_pct": outer_ratio,
        "bid5_lots": bid5_lots,
        "ask5_lots": ask5_lots,
        "oddlot_shares": oddlot_shares,
    }


def _fugle_get_json(url: str, api_key: str, timeout: int = 20):
    req = urllib.request.Request(
        url,
        headers={"X-API-KEY": api_key, "User-Agent": UA["User-Agent"]},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        rem = num(resp.headers.get("X-RateLimit-Remaining"))
        rst = num(resp.headers.get("X-RateLimit-Reset"))
        data = json.loads(resp.read().decode("utf-8"))
        return data, rem, rst


def fetch_fugle_intraday_flow(symbol: str = "0050", whale_lots: int = 10, retail_max_lots: int = 5):
    """Fugle MarketData 盤中逐筆大戶／散戶買賣力＋即時零股＋五檔委託（需 FUGLE_API_KEY）。"""
    _load_dotenv()
    api_key = os.environ.get("FUGLE_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "note": "未設定 FUGLE_API_KEY（可至 developer.fugle.tw 免費申請）"}

    base = f"https://api.fugle.tw/marketdata/v1.0/stock/intraday"
    try:
        quote, _, _ = _fugle_get_json(f"{base}/quote/{symbol}", api_key)
    except Exception as e:
        return {"ok": False, "note": f"Fugle quote 抓取失敗：{e}"}

    ticks = []
    offset = 0
    max_pages = 120  # 最多 60,000 筆（單頁上限 500 筆）
    try:
        for _ in range(max_pages):
            d, rem, rst = _fugle_get_json(
                f"{base}/trades/{symbol}?limit=500&offset={offset}", api_key
            )
            rows = d.get("data") or []
            if not rows:
                break
            ticks.extend(rows)
            if len(rows) < 500:
                break
            offset += 500
            if rem is not None and rem <= 2 and rst:
                wait_sec = max(1.0, float(rst) / 1000.0 - time.time() + 0.5)
                time.sleep(min(wait_sec, 65.0))
    except Exception as e:
        if not ticks:
            return {"ok": False, "note": f"Fugle trades 抓取失敗：{e}"}

    oddlot_shares = None
    try:
        odd_d, _, _ = _fugle_get_json(
            f"{base}/trades/{symbol}?type=oddlot&limit=5&offset=0", api_key
        )
        for item in odd_d.get("data") or []:
            if item.get("serial") == 99999999:
                continue
            v = num(item.get("volume"))
            if v is not None:
                oddlot_shares = int(v)
                break
    except Exception:
        pass

    res = compute_fugle_tick_flow(
        ticks, quote=quote, oddlot_shares=oddlot_shares,
        whale_lots=whale_lots, retail_max_lots=retail_max_lots,
    )
    tot = quote.get("total") or {}
    res.update({
        "source": "Fugle MarketData 盤中逐筆",
        "date": quote.get("date"),
        "price": num(quote.get("lastPrice")) or num(quote.get("closePrice")),
        "open": num(quote.get("openPrice")),
        "high": num(quote.get("highPrice")),
        "low": num(quote.get("lowPrice")),
        "prev_close": num(quote.get("previousClose")),
        "change_pct": num(quote.get("changePercent")),
        "volume_lots": int(tot["tradeVolume"]) if tot.get("tradeVolume") is not None else None,
        "last_updated": quote.get("lastUpdated"),
    })
    return res




