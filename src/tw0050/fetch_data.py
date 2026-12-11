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
  - 0050 淨值／折溢價：鉅亨網淨值與折溢價頁（內嵌 JSON，約落後 1 日）
  - 美股／S&P／費半／台積電 ADR：yfinance（僅美股；0050 不用 yfinance）
  - 0050 即時價（盤中）：TWSE MIS getStockInfo.jsp
"""
import datetime as dt
import json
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



def fetch_stock_day_month(y, m):
    """TWSE STOCK_DAY 單月：回傳 (out, err)，out 為 {date: {...}}。"""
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
    return out, ""



def fetch_stock_day_months(end_date: dt.date, months: int = 13):
    """TWSE STOCK_DAY：一次一個月，抓回最近 months 個月的 0050 日線。
    回傳 {date: {open, high, low, close, volume, value, txn}}（date 為 datetime.date）。"""
    out = {}
    y, m = end_date.year, end_date.month
    for _ in range(months):
        d, err = fetch_stock_day_month(y, m)
        if err:
            return out, err
        out.update(d)
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    return out, ""



def fetch_bfi82u():
    """三大法人買賣金額統計表（全市場）。舊式端點回傳最新日期，忽略請求日期，
    務必以回傳的 date 欄位為準。"""
    url = ("https://www.twse.com.tw/fund/BFI82U?response=json"
           "&date=20261211&selectType=ALLBUT0999")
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



def fetch_cnyes_nav():
    """0050 淨值/折溢價（鉅亨網淨值與折溢價頁，內嵌 JSON）。
    注意：該頁約落後 1 日，務必以內嵌資料的實際日期驗證。"""
    url = "https://www.cnyes.com/twstock/etf/detail/discount-premium"
    try:
        html = http_get(url, timeout=40).decode("utf-8", "ignore")
    except Exception as e:
        return {"ok": False, "note": f"鉅亨網抓取失敗：{e}"}
    # 內嵌 JSON 含 0050 的市價/淨值/折溢價
    m = re.search(r'"stockId":\s*"?0050"?.{0,600}?"netValueMarketPrice":\s*([\d\.]+)'
                  r'.{0,300}?"premiumDiscountMarketPrice":\s*"?([+\-\d\.]+)"?',
                  html)
    if not m:
        m = re.search(r'0050.{0,400}?netValueMarketPrice\\?":\s*([\d\.]+)'
                      r'.{0,400}?premiumDiscountMarketPrice\\?":\s*"?([+\-\d\.]+)',
                      html)
    if not m:
        return {"ok": False, "note": "鉅亨網頁面解析不到 0050 淨值 JSON"}
    return {"ok": True, "source": "鉅亨網 淨值與折溢價",
            "nav": num(m.group(1)), "premium_pct": num(m.group(2)),
            "date_note": "頁面資料約落後 1 日，需以市價日期驗證"}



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
    return {"ok": True, "source": "TWSE MIS 即時報價",
            "price": num(r.get("pz")), "open": num(r.get("o")),
            "high": num(r.get("h")), "low": num(r.get("l")),
            "prev_close": num(r.get("y")),
            "volume": num(r.get("v")), "odd_lot_shares": num(r.get("ov")),
            "time": r.get("tlong"), "date": r.get("d")}



def fetch_us_markets():
    """前一日美股（yfinance，僅美股）：S&P500、費半、台積電 ADR、加權期貨參考。"""
    try:
        import yfinance as yf
    except Exception as e:
        return {"ok": False, "note": f"yfinance 未安裝：{e}"}
    out = {"ok": True, "source": "yfinance（美股）", "items": {}}
    for sym, name in [("^GSPC", "S&P500"), ("^SOX", "費半 SOX"),
                      ("TSM", "台積電 ADR"), ("^NDX", "Nasdaq 100")]:
        try:
            h = yf.Ticker(sym).history(period="5d", interval="1d", auto_adjust=False)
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


