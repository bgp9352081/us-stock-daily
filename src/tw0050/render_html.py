"""0050 深色 HTML 報告產生器（Chart.js 4 互動趨勢圖）。

- 讀取 data/0050_history.csv（嚴格上限今日往前最多 10 年），把圖表資料直接
  內嵌在 HTML <script> 內（本機雙擊與 GitHub Pages 皆無 CORS 問題）。
- 頂部摘要卡片＋固定 4 張圖＋詳細文字分析＋底部最近 15 份報告索引。
- 時間範圍按鈕：近30次 / 近3月 / 近1年 / 近3年 / 最多10年（全部）；
  近30次顯示每一筆三時段變化，近3月以上自動取每日 postmarket 收盤資料
  （當日若尚未收盤則補上當日最新一筆）。
- 缺值繪圖 spanGaps: true；某指標完全無非空值時該折線預設隱藏，
  並在圖下方小字標註「尚無歷史累積資料，將於後續紀錄自動繪製」。
- 核心渲染函式 render_fragment() 同時供兩處使用（共用同一渲染函式）：
  (1) 封存檔 render_html()：完整 HTML 頁面（reports/YYYY/MM/*.html）；
  (2) 首頁內嵌片段 render_embed()：寫入 <repo>/pages/
      0050_latest_embed.html，由 publish_pages.py 的 {tw0050_embed} 插槽
      原樣插入 hub 首頁頂部（hub 維持不變，不覆寫為 0050 報告）。
  片段自給自足：自帶 <style>（全部以 .tw0050-embed 限定作用範圍，
  不污染 hub 其餘部分）、自帶 Chart.js CDN <script> 與內嵌資料 script，
  canvas ID 一律加 tw0050_ 前綴，內嵌 JS 以 IIFE 包裝、不污染全域。
- 注意：圖表資料集帶 _key 欄位，updateCharts() 靠它在切換範圍時
  重新取數；常數參考線（65/80/140/RSI=30）無 _key，改以標籤比對。
"""
import html as htmlmod
import json
import os
import re

# （bootstrap 同 run_0050.py：讓直接執行時也能用 tw0050.* 絕對匯入）
import os as _os
import sys as _sys
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in _sys.path:
    _sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)

from tw0050.update_history import read_history

CHARTJS_CDN = "https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"

BANDS = [
    (80, "🟢", "強烈適合買入", "強烈適合買入（散戶已枯竭＋長線超跌）"),
    (65, "🟡", "適合買入", "適合買入（小額試單）"),
    (45, "⚪", "暫時觀望", "暫時觀望"),
    (25, "🟠", "不建議買入", "不建議買入（散戶子彈仍多、接刀風險高）"),
    (0, "🔴", "強烈觀望", "強烈觀望"),
]

AMMO = {
    "充足": ("🟢", "銀彈充足（瘋狂接刀中）"),
    "消耗中": ("🟡", "銀彈消耗中（買氣轉弱）"),
    "枯竭": ("🔴", "彈盡援絕（買不動／斷頭出清）"),
}

NSF_LABEL = {"未進場": "未進場", "關注會議中": "關注會議中", "授權護盤中": "授權護盤中"}

BADGE_CLS = {"🟢": "green", "🟡": "yellow", "⚪": "gray",
             "🟠": "orange", "🔴": "red"}
BAR_COLOR = {"🟢": "#22c55e", "🟡": "#eab308", "⚪": "#9ca3af",
             "🟠": "#f97316", "🔴": "#ef4444"}

# ---------------------------------------------------------------------------
# 片段專用 CSS（純字串，非 f-string；全部以 .tw0050-embed 限定作用範圍）
# ---------------------------------------------------------------------------
EMBED_CSS = """
.tw0050-embed { background: #0b1220; color: #e5e7eb; border-radius: 14px;
  padding: 20px 18px 24px; margin: 0 0 24px;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }
.tw0050-embed * { box-sizing: border-box; }
.tw0050-embed a { color: #60a5fa; text-decoration: none; }
.tw0050-embed .tw-title { font-size: 20px; margin: 0 0 6px; line-height: 1.4; color: #f9fafb; }
.tw0050-embed .tw-sub { color: #9ca3af; font-size: 13px; line-height: 1.8; margin-bottom: 18px; }
.tw0050-embed .hero { background: #111827; border: 1px solid #1f2937; border-radius: 14px; padding: 20px 22px; margin-bottom: 22px; }
.tw0050-embed .hero .price { font-size: 18px; margin-bottom: 4px; }
.tw0050-embed .hero .price b { font-size: 22px; }
.tw0050-embed .up { color: #4ade80; font-weight: 700; }
.tw0050-embed .down { color: #f87171; font-weight: 700; }
.tw0050-embed .hero .meta { color: #9ca3af; font-size: 14px; margin-bottom: 14px; }
.tw0050-embed .score-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; }
.tw0050-embed .score { font-size: 20px; font-weight: 800; color: #f9fafb; }
.tw0050-embed .badge { display: inline-block; font-size: 14px; font-weight: 700; border-radius: 999px; padding: 4px 12px; }
.tw0050-embed .badge.green { color: #bbf7d0; background: #14532d; }
.tw0050-embed .badge.yellow { color: #fef08a; background: #713f12; }
.tw0050-embed .badge.gray { color: #e5e7eb; background: #374151; }
.tw0050-embed .badge.orange { color: #ffedd5; background: #7c2d12; }
.tw0050-embed .badge.red { color: #fecaca; background: #7f1d1d; }
.tw0050-embed .bar { height: 10px; background: #1f2937; border-radius: 999px; overflow: hidden; margin: 6px 0 14px; }
.tw0050-embed .bar > div { height: 100%; border-radius: 999px; }
.tw0050-embed .ammo { font-size: 15px; margin-bottom: 10px; }
.tw0050-embed .oneline { font-size: 15px; line-height: 1.9; margin: 8px 0; }
.tw0050-embed .levels { font-size: 14px; color: #d1d5db; margin: 8px 0 0; }
.tw0050-embed .levels code { background: #1f2937; border: 1px solid #374151; border-radius: 6px; padding: 1px 6px; font-size: 13px; color: #fbbf24; }
.tw0050-embed h2 { font-size: 19px; margin: 30px 0 12px; color: #f9fafb; }
.tw0050-embed h3 { font-size: 16px; margin: 22px 0 8px; color: #f3f4f6; }
.tw0050-embed p, .tw0050-embed li { font-size: 15px; line-height: 1.9; }
.tw0050-embed ul { margin: 6px 0; padding-left: 22px; }
.tw0050-embed table { width: 100%; border-collapse: collapse; background: #111827; font-size: 14px; }
.tw0050-embed th, .tw0050-embed td { border: 1px solid #374151; padding: 10px 12px; text-align: left; line-height: 1.7; vertical-align: top; }
.tw0050-embed th { background: #1f2937; color: #f9fafb; }
.tw0050-embed td.num { text-align: center; font-weight: 700; white-space: nowrap; }
.tw0050-embed .total td { font-weight: 800; background: #451a03; }
.tw0050-embed .note { color: #9ca3af; font-size: 13px; line-height: 1.9; margin-top: 24px; }
.tw0050-embed .warn { color: #fbbf24; font-weight: 700; }
.tw0050-embed .chart-note { color: #9ca3af; font-size: 13px; margin: 6px 0 0; }
.tw0050-embed .chart-block { background: #111827; border: 1px solid #1f2937; border-radius: 14px; padding: 16px 16px 10px; margin-bottom: 18px; }
.tw0050-embed .chart-block h3 { margin: 0 0 10px; }
.tw0050-embed .chart-wrap { position: relative; height: 300px; }
.tw0050-embed .range-row { display: flex; flex-wrap: wrap; gap: 8px; margin: 4px 0 18px; }
.tw0050-embed .range-row button { background: #1f2937; color: #e5e7eb; border: 1px solid #374151; border-radius: 999px;
  padding: 6px 14px; font-size: 14px; cursor: pointer; }
.tw0050-embed .range-row button.active { background: #2563eb; border-color: #2563eb; color: #fff; font-weight: 700; }
.tw0050-embed ul.index li { margin-bottom: 4px; }
.tw0050-embed ul.index a { color: #60a5fa; text-decoration: none; }
.tw0050-embed .full-link { display: inline-block; margin: 0 0 16px; padding: 8px 16px; background: #2563eb;
  color: #fff; border-radius: 999px; font-size: 14px; font-weight: 700; }
@media (max-width: 560px) { .tw0050-embed .chart-wrap { height: 260px; } .tw0050-embed .tw-title { font-size: 18px; } }
"""

# ---------------------------------------------------------------------------
# 封存頁外殼 CSS（純字串；只管 body/.wrap/回首頁連結，元件樣式在 EMBED_CSS）
# ---------------------------------------------------------------------------
PAGE_CSS = """
* { box-sizing: border-box; }
body { margin: 0; padding: 28px 14px 56px; background: #0b1220; color: #e5e7eb;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }
.wrap { max-width: 780px; margin: 0 auto; }
.back { font-size: 14px; margin: 0 0 14px; }
.back a { color: #60a5fa; text-decoration: none; }
"""

# ---------------------------------------------------------------------------
# 片段內嵌 JS（純字串，非 f-string；以 token 取代，避免 f-string 大括號逃逸）
# token：__TW0050_PREFIX__（canvas/rangeRow ID 前綴）、__TW0050_DATA__（圖表資料
# JSON）、__TW0050_HAS__（各指標有無資料 JSON）。整個包在 IIFE，不污染全域；
# Chart.js 載入失敗時直接 return，文字內容仍可正常顯示。
# ---------------------------------------------------------------------------
FRAGMENT_JS_TEMPLATE = """(function() {
if (typeof Chart === "undefined") return;
const R = __TW0050_DATA__;
const HAS = __TW0050_HAS__;
const SESSION_ZH = {"premarket": "盤前", "intraday": "盤中", "postmarket": "收盤"};
Chart.defaults.color = "#9ca3af";
Chart.defaults.borderColor = "rgba(255,255,255,0.08)";
Chart.defaults.font.family = "-apple-system, BlinkMacSystemFont, 'PingFang TC', 'Microsoft JhengHei', sans-serif";

function indicesFor(range) {
  const n = R.date.length;
  if (range === "30") return Array.from({length: Math.min(30, n)}, (_, i) => n - Math.min(30, n) + i);
  const days = {"3m": 92, "1y": 365, "3y": 1096, "10y": 3653}[range];
  const last = new Date(R.date[n - 1]);
  const cutoff = new Date(last); cutoff.setDate(cutoff.getDate() - days);
  const idx = [];
  for (let i = 0; i < n; i++) {
    if (new Date(R.date[i]) < cutoff) continue;
    if (R.session[i] === "postmarket") idx.push(i);
  }
  if (R.session[n - 1] !== "postmarket" && !idx.includes(n - 1)) idx.push(n - 1);
  return idx;
}
function labelsFor(idx, range) {
  return idx.map(i => {
    const d = R.date[i].slice(5);
    return R.session[i] === "postmarket" ? d : d + " " + (SESSION_ZH[R.session[i]] || R.session[i]);
  });
}
function pick(idx, key) { return idx.map(i => R[key][i]); }
function constLine(idx, v) { return idx.map(() => v); }
const charts = {};
function buildCharts(idx, labels) {
  const common = {responsive: true, maintainAspectRatio: false,
    interaction: {mode: "index", intersect: false},
    plugins: {legend: {labels: {boxWidth: 12, font: {size: 12}}}}};
  charts.c1 = new Chart(document.getElementById("__TW0050_PREFIX__ch1"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "0050 股價（元）", _key: "price", data: pick(idx, "price"), borderColor: "#60a5fa", backgroundColor: "#60a5fa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2},
      {label: "買入推薦指數", _key: "score", data: pick(idx, "score"), borderColor: "#fbbf24", backgroundColor: "#fbbf24", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.score},
      {label: "65 分試單線", data: constLine(idx, 65), borderColor: "#eab308", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1},
      {label: "80 分積極加碼線", data: constLine(idx, 80), borderColor: "#22c55e", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1}
    ]},
    options: Object.assign({}, common, {scales: {
      y: {type: "linear", position: "left", title: {display: true, text: "股價（元）"}},
      y1: {type: "linear", position: "right", min: 0, max: 100, grid: {drawOnChartArea: false}, title: {display: true, text: "指數"}}
    }})});
  charts.c2 = new Chart(document.getElementById("__TW0050_PREFIX__ch2"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "大盤融資維持率 %", _key: "maint", data: pick(idx, "maint"), borderColor: "#f87171", backgroundColor: "#f87171", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.maint},
      {label: "140% 斷頭警戒線", data: constLine(idx, 140), borderColor: "#ef4444", borderDash: [6, 4], yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 1},
      {label: "小台散戶多空比 %", _key: "mtx", data: pick(idx, "mtx"), borderColor: "#a78bfa", backgroundColor: "#a78bfa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.mtx},
      {label: "0050 折溢價 %", _key: "prem", data: pick(idx, "prem"), borderColor: "#34d399", backgroundColor: "#34d399", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.prem},
      {label: "零股成交量（股）", _key: "odd", data: pick(idx, "odd"), borderColor: "#fbbf24", backgroundColor: "rgba(251,191,36,0.25)", yAxisID: "y1", type: "bar", spanGaps: true, hidden: !HAS.odd}
    ]},
    options: Object.assign({}, common, {scales: {
      y: {type: "linear", position: "left", title: {display: true, text: "%"}},
      y1: {type: "linear", position: "right", grid: {drawOnChartArea: false}, title: {display: true, text: "零股（股）"}}
    }})});
  charts.c3 = new Chart(document.getElementById("__TW0050_PREFIX__ch3"), {type: "bar",
    data: {labels: labels, datasets: [
      {label: "大戶買賣超（張）", _key: "whale", data: pick(idx, "whale"), backgroundColor: "#60a5fa", yAxisID: "y", hidden: !HAS.whale},
      {label: "散戶買賣超（張）", _key: "retail", data: pick(idx, "retail"), backgroundColor: "#f472b6", yAxisID: "y", hidden: !HAS.retail},
      {label: "外資買賣超（張）", _key: "foreign", data: pick(idx, "foreign"), backgroundColor: "#34d399", yAxisID: "y", hidden: !HAS.foreign},
      {label: "八大官股買賣超（億元）", _key: "gov", data: pick(idx, "gov"), type: "line", borderColor: "#fbbf24", backgroundColor: "#fbbf24", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.gov}
    ]},
    options: Object.assign({}, common, {scales: {
      y: {type: "linear", position: "left", title: {display: true, text: "張"}},
      y1: {type: "linear", position: "right", grid: {drawOnChartArea: false}, title: {display: true, text: "億元"}}
    }})});
  charts.c4 = new Chart(document.getElementById("__TW0050_PREFIX__ch4"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "20MA 乖離 %", _key: "b20", data: pick(idx, "b20"), borderColor: "#60a5fa", backgroundColor: "#60a5fa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.b20},
      {label: "60MA 乖離 %", _key: "b60", data: pick(idx, "b60"), borderColor: "#a78bfa", backgroundColor: "#a78bfa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.b60},
      {label: "240MA 乖離 %", _key: "b240", data: pick(idx, "b240"), borderColor: "#34d399", backgroundColor: "#34d399", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.b240},
      {label: "RSI(14)", _key: "rsi", data: pick(idx, "rsi"), borderColor: "#fbbf24", backgroundColor: "#fbbf24", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.rsi},
      {label: "RSI=30 超賣線", data: constLine(idx, 30), borderColor: "#ef4444", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1}
    ]},
    options: Object.assign({}, common, {scales: {
      y: {type: "linear", position: "left", title: {display: true, text: "乖離 %"}},
      y1: {type: "linear", position: "right", min: 0, max: 100, grid: {drawOnChartArea: false}, title: {display: true, text: "RSI"}}
    }})});
}
function updateCharts(range) {
  const idx = indicesFor(range);
  const labels = labelsFor(idx, range);
  [charts.c1, charts.c2, charts.c3, charts.c4].forEach(c => {
    c.data.labels = labels;
    c.data.datasets.forEach((d) => {
      if (d._key) d.data = pick(idx, d._key);
      else if (d.label.indexOf("65 分") >= 0) d.data = constLine(idx, 65);
      else if (d.label.indexOf("80 分") >= 0) d.data = constLine(idx, 80);
      else if (d.label.indexOf("140%") >= 0) d.data = constLine(idx, 140);
      else if (d.label.indexOf("RSI=30") >= 0) d.data = constLine(idx, 30);
    });
    c.update();
  });
}
document.getElementById("__TW0050_PREFIX__rangeRow").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-range]");
  if (!b) return;
  document.querySelectorAll("#__TW0050_PREFIX__rangeRow button").forEach(x => x.classList.remove("active"));
  b.classList.add("active");
  updateCharts(b.dataset.range);
});
const idx0 = indicesFor("30");
buildCharts(idx0, labelsFor(idx0, "30"));
})();"""


def band_for(score):
    if score is None:
        return ("⚪", "尚未評分", "尚未評分")
    for lo, light, short, full in BANDS:
        if score >= lo:
            return (light, short, full)
    return ("🔴", "強烈觀望", "強烈觀望")


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def chart_data(csv_path, latest_date):
    """讀取 CSV，回傳（圖表資料 dict，最新一筆 row）。
    圖表資料嚴格上限 latest_date 往前最多 10 年。"""
    rows, ok = read_history(csv_path)
    if not ok:
        raise ValueError(f"{csv_path} 表頭不符或不存在")
    from datetime import date as _date, timedelta
    cutoff = latest_date - timedelta(days=365 * 10 + 3)
    rows = [r for r in rows if r["date"] <= latest_date.isoformat()
            and _date.fromisoformat(r["date"]) >= cutoff]
    data = {
        "date": [r["date"] for r in rows],
        "session": [r["session"] for r in rows],
        "price": [_num(r["price_0050"]) for r in rows],
        "score": [_num(r["total_score"]) for r in rows],
        "maint": [_num(r["margin_maint_ratio"]) for r in rows],
        "mtx": [_num(r["mtx_retail_ratio"]) for r in rows],
        "prem": [_num(r["premium_discount_pct"]) for r in rows],
        "odd": [_num(r["odd_lot_shares"]) for r in rows],
        "whale": [_num(r["whale_net_lots"]) for r in rows],
        "retail": [_num(r["retail_net_lots"]) for r in rows],
        "foreign": [_num(r["foreign_net_lots"]) for r in rows],
        "gov": [_num(r["gov_bank_net_bn"]) for r in rows],
        "b20": [_num(r["bias_20ma"]) for r in rows],
        "b60": [_num(r["bias_60ma"]) for r in rows],
        "b240": [_num(r["bias_240ma"]) for r in rows],
        "rsi": [_num(r["rsi_14"]) for r in rows],
    }
    latest = rows[-1] if rows else None
    return data, latest, rows


def _series_has_data(data, key):
    return any(v is not None for v in data[key])


def render_fragment(row, data, sections, support, resist, core_line,
                    index_links, gen_time, title_date, session_label,
                    archive_href=None, id_prefix="tw0050_"):
    """核心渲染函式：產出自給自足的報告片段（HTML 字串）。

    row：當次紀錄 dict（CSV 欄位）；data：chart_data 回傳的圖表資料；
    sections：[(標題, HTML 內文)] ×5；index_links：[(標籤, 相對連結)]。
    archive_href：封存檔的 repo 相對路徑（例如 reports/2026/12/...html），
    給「看完整報告」連結用；為 None 時不顯示該連結（封存頁本身即全文）。
    片段包含：標題＋摘要卡＋評分表＋4 張互動圖＋詳細分析 5 節＋歷史索引＋
    資料來源／免責聲明，以及自帶的 <style>、Chart.js CDN 與內嵌資料 script。
    """
    score = _num(row.get("total_score"))
    light, short_verdict, full_verdict = band_for(score)
    ammo_key = (row.get("retail_cash_status") or "").strip()
    ammo_light, ammo_txt = AMMO.get(ammo_key, ("⚪", "尚未判定"))
    price = _num(row.get("price_0050"))
    chg = _num(row.get("change_pct"))
    twii = _num(row.get("twii"))
    buy_signal = (row.get("buy_signal") or "").strip() or short_verdict

    def _fmt(v, dec=2, suffix=""):
        return f"{v:,.{dec}f}{suffix}" if v is not None else "—"

    chg_cls = "down" if (chg or 0) < 0 else "up"
    chg_txt = f"{chg:+.2f}%" if chg is not None else "—"
    score_txt = f"{int(score)}" if score is not None else "—"
    score_pct = int(score) if score is not None else 0
    badge_cls = BADGE_CLS.get(light, "gray")
    bar_color = BAR_COLOR.get(light, "#9ca3af")
    s_retail = _num(row.get("score_retail"))
    s_tech = _num(row.get("score_tech"))
    s_chip = _num(row.get("score_chip"))
    s_news = _num(row.get("score_news"))

    def _s(v):
        return f"{int(v)}" if v is not None else "—"

    # 各指標在 10 年窗內是否有任何非空值（決定折線是否預設隱藏）
    has = {k: _series_has_data(data, k) for k in
           ["price", "score", "maint", "mtx", "prem", "odd", "whale",
            "retail", "foreign", "gov", "b20", "b60", "b240", "rsi"]}
    missing_notes = {
        "c2": [n for n, k in [("大盤融資維持率", "maint"), ("小台散戶多空比", "mtx"),
                              ("0050 折溢價", "prem"), ("零股成交量", "odd")]
               if not has[k]],
        "c3": [n for n, k in [("大戶買賣超", "whale"), ("散戶買賣超", "retail"),
                              ("外資買賣超", "foreign"), ("八大官股買賣超", "gov")]
               if not has[k]],
        "c4": [n for n, k in [("20MA 乖離", "b20"), ("60MA 乖離", "b60"),
                              ("240MA 乖離", "b240"), ("RSI(14)", "rsi")]
               if not has[k]],
    }

    def _note(items):
        if not items:
            return ""
        return ('<p class="chart-note">⚠️ ' + "、".join(items)
                + ' 尚無歷史累積資料，將於後續紀錄自動繪製。</p>')

    sections_html = ""
    for title, body in sections:
        sections_html += f"<h2>{htmlmod.escape(title)}</h2>\n{body}\n"

    index_html = ""
    if index_links:
        items = "\n".join(
            f'<li><a href="{htmlmod.escape(href)}">{htmlmod.escape(label)}</a></li>'
            for label, href in index_links)
        index_html = ("<h2>📚 歷史報告索引（最近 15 份）</h2>\n<ul class=\"index\">\n"
                      + items + "\n</ul>")

    full_link = ""
    if archive_href:
        full_link = (f'<p><a class="full-link" href="{htmlmod.escape(archive_href)}">'
                     f'看完整報告 →</a></p>\n')

    data_json = json.dumps(data, ensure_ascii=False)
    has_json = json.dumps(has, ensure_ascii=False)
    js = (FRAGMENT_JS_TEMPLATE
          .replace("__TW0050_PREFIX__", id_prefix)
          .replace("__TW0050_DATA__", data_json)
          .replace("__TW0050_HAS__", has_json))

    body = f"""<div class="tw0050-embed">
<h2 class="tw-title">0050 長線低點與散戶銀彈報告｜{title_date} {session_label}</h2>
<div class="tw-sub">產生時間：{gen_time} (UTC+8)｜資料來源：證交所公開資料、集保、期交所、元大投信（詳見文末）</div>
{full_link}
<div class="hero">
  <div class="price">0050 {session_label} <b>{_fmt(price)}</b> 元 <span class="{chg_cls}">{chg_txt}</span></div>
  <div class="meta">加權指數 {_fmt(twii)} 點</div>
  <div class="score-row"><span class="score">買入推薦指數 {score_txt} / 100</span><span class="badge {badge_cls}">{light} {short_verdict}</span></div>
  <div class="bar"><div style="width:{score_pct}%; background:{bar_color};"></div></div>
  <div class="ammo">散戶還有沒有錢買：<b>{ammo_light} {ammo_txt}</b></div>
  <p class="oneline">{htmlmod.escape(core_line)}</p>
  <p class="levels">關鍵觀察價位：支撐 <code>{htmlmod.escape(support)}</code>｜壓力 <code>{htmlmod.escape(resist)}</code></p>
</div>

<h2>📊 評分拆解總表</h2>
<table>
<tr><th>評估維度</th><th>得分</th><th>滿分</th></tr>
<tr><td><b>散戶銀彈消耗度（核心）</b></td><td class="num">{_s(s_retail)}</td><td class="num">40</td></tr>
<tr><td>技術面與長線位階</td><td class="num">{_s(s_tech)}</td><td class="num">25</td></tr>
<tr><td>大戶與法人籌碼</td><td class="num">{_s(s_chip)}</td><td class="num">20</td></tr>
<tr><td>國安基金與消息面</td><td class="num">{_s(s_news)}</td><td class="num">15</td></tr>
<tr class="total"><td>總計</td><td class="num">{score_txt}</td><td class="num">100</td></tr>
</table>

<h2>📈 趨勢圖（互動）</h2>
<div class="range-row" id="{id_prefix}rangeRow">
  <button data-range="30" class="active">近30次</button>
  <button data-range="3m">近3月</button>
  <button data-range="1y">近1年</button>
  <button data-range="3y">近3年</button>
  <button data-range="10y">最多10年</button>
</div>

<div class="chart-block">
  <h3>① 0050 股價 vs 買入推薦指數</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch1"></canvas></div>
  <p class="chart-note">虛線：65 分小額試單線、80 分積極加碼線。指數僅自 2026-12-11 起每日累積，早期僅有股價。</p>
</div>

<div class="chart-block">
  <h3>② 散戶銀彈消耗趨勢</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch2"></canvas></div>
  {_note(missing_notes["c2"])}
  <p class="chart-note">紅色虛線為大盤融資維持率 140% 斷頭警戒線。圖例點選可開關各指標。</p>
</div>

<div class="chart-block">
  <h3>③ 大戶與法人籌碼流向</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch3"></canvas></div>
  {_note(missing_notes["c3"])}
  <p class="chart-note">買賣超單位：張（官股為億元）。正值＝買超、負值＝賣超。</p>
</div>

<div class="chart-block">
  <h3>④ 長線技術位階</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch4"></canvas></div>
  {_note(missing_notes["c4"])}
  <p class="chart-note">RSI=30 為超賣參考線；乖離率為負代表股價在均線之下。</p>
</div>

<h2>🔍 詳細分析</h2>
{sections_html}

{index_html}

<div class="note">資料來源與時間：0050 價量與均線/RSI 為證交所 STOCK_DAY 日線；三大法人為證交所 T86/BFI82U；零股為證交所 TWT53U／盤中零股排行；融資為證交所 MI_MARGN／openapi（個股）；維持率與外資期貨空單為 FunSTX 籌碼表；集保週資料為 HiStock 集保戶股權分散表；淨值／折溢價為元大投信即時預估淨值（Goodinfo 交叉）；美股為 yfinance；國安基金／消息面為公開新聞（由排程代理於執行時查詢）。未取得的數據皆標註 ⚠️，絕不編造。</div>
<div class="note">免責聲明：本報告為自動化公開數據整理與策略評分，僅供個人長期投資紀律參考，不構成投資建議。</div>
</div>"""

    return ("<style>\n" + EMBED_CSS + "\n</style>\n"
            + body + "\n"
            + f'<script src="{CHARTJS_CDN}"></script>\n'
            + "<script>\n" + js + "\n</script>\n")


def render_html(row, data, sections, support, resist, core_line, index_links,
                gen_time, title_date, session_label):
    """封存檔：完整 HTML 頁面（reports/YYYY/MM/*.html），與內嵌片段共用
    render_fragment()（archive_href=None，故不顯示「看完整報告」連結）。"""
    frag = render_fragment(row, data, sections, support, resist, core_line,
                           index_links, gen_time, title_date, session_label,
                           archive_href=None)
    return ("<!DOCTYPE html>\n<html lang=\"zh-Hant\">\n<head>\n"
            "<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>0050 長線低點與散戶銀彈報告｜{title_date} {session_label}</title>\n"
            "<style>\n" + PAGE_CSS + "\n</style>\n</head>\n<body>\n"
            "<div class=\"wrap\">\n"
            "<p class=\"back\"><a href=\"../../index.html\">← 回首頁</a></p>\n"
            + frag +
            "</div>\n</body>\n</html>\n")


def render_embed(row, data, sections, support, resist, core_line, index_links,
                 gen_time, title_date, session_label, archive_href):
    """首頁內嵌片段：與封存檔共用 render_fragment()，archive_href 為封存檔
    的 repo 相對路徑（供「看完整報告」連結）。"""
    return render_fragment(row, data, sections, support, resist, core_line,
                           index_links, gen_time, title_date, session_label,
                           archive_href=archive_href)


# ---------------------------------------------------------------------------
# CLI：用 CSV 當次紀錄＋分析節次 JSON 產生深色 HTML 報告（與內嵌片段）
# 用法（repo 根目錄）：
#   python src/tw0050/render_html.py --date 2026-12-11 --session postmarket \
#       --sections state/sections_2026-12-11.json \
#       --support "85.70（今日低點） / 80.00（整數關卡）" \
#       --resist "91.10（前一日收盤） / 92.79（20MA）" \
#       --core-line "今天是散戶瘋搶、法人倒貨的下跌段，不要重壓；等零股退潮、融資縮手、法人賣壓收斂再分批。" \
#       [--embed-out <repo>/pages/0050_latest_embed.html]
# ---------------------------------------------------------------------------
SESSION_ZH_PY = {"premarket": "盤前", "intraday": "盤中", "postmarket": "收盤"}
SESSION_NUM_PY = {"premarket": "01", "intraday": "02", "postmarket": "03"}


def build_index_links(out_dir, current_repo_path, limit=15, base=None):
    """最近 15 份 HTML 報告的相對連結。
    base 為連結的基準目錄（預設為 current_repo_path 所在的 reports/YYYY/MM/，
    供封存頁使用；傳 "" 表示以 repo 根目錄為基準，供首頁內嵌片段使用，
    因為片段是插在根目錄的 hub index.html 裡）。"""
    import glob
    import re
    cands = []
    for p in glob.glob(os.path.join(out_dir, "*_0[123]-*.html")):
        fname = os.path.basename(p)
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})_0(\d)-(\w+)\.html", fname)
        if not m:
            continue
        repo_path = f"reports/{m.group(1)}/{m.group(2)}/{fname}"
        cands.append((fname, repo_path))
    cands.sort(reverse=True)
    links = []
    cur_dir = base if base is not None else os.path.dirname(current_repo_path)
    for fname, repo_path in cands[:limit]:
        rel = os.path.relpath(repo_path, cur_dir)
        label = fname.replace(".html", "").replace("_", " ")
        links.append((label, rel))
    return links


def main():
    import argparse
    import datetime as dt
    import json
    ap = argparse.ArgumentParser(description="0050 深色 HTML 報告產生器")
    ap.add_argument("--date", required=True)
    ap.add_argument("--session", required=True,
                    choices=["premarket", "intraday", "postmarket"])
    ap.add_argument("--sections", required=True,
                    help="分析節次 JSON：[{title, body}]（body 為 HTML）")
    ap.add_argument("--support", required=True)
    ap.add_argument("--resist", required=True)
    ap.add_argument("--core-line", required=True)
    ap.add_argument("--csv", default=os.path.join(REPO_ROOT, "data",
                                                 "0050_history.csv"))
    ap.add_argument("--out-dir", default=os.path.join(REPO_ROOT, "outputs"))
    ap.add_argument("--gen-time", default=None)
    ap.add_argument("--embed-out", default=None,
                    help="同時把首頁內嵌片段寫到此路徑"
                         "（例如 <repo>/pages/0050_latest_embed.html）")
    args = ap.parse_args()

    rows, ok = read_history(args.csv)
    if not ok:
        print(f"錯誤：{args.csv} 表頭不符或不存在", flush=True)
        return 1
    rid = f"{args.date}_{args.session}"
    row = next((r for r in rows if r["record_id"] == rid), None)
    if row is None:
        print(f"錯誤：CSV 沒有 {rid} 這一筆", flush=True)
        return 1
    data, _latest, _rows = chart_data(
        args.csv, dt.date.fromisoformat(args.date))
    with open(args.sections, encoding="utf-8") as f:
        secs = json.load(f)
    sections = [(s["title"], s["body"]) for s in secs]
    num = SESSION_NUM_PY[args.session]
    html_name = f"{args.date}_{num}-{args.session}.html"
    repo_path = f"reports/{args.date[:4]}/{args.date[5:7]}/{html_name}"
    index_links = build_index_links(args.out_dir, repo_path)
    gen_time = args.gen_time or dt.datetime.now(
        dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    html = render_html(row, data, sections, args.support, args.resist,
                       args.core_line, index_links, gen_time,
                       args.date, SESSION_ZH_PY[args.session])
    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(args.out_dir, html_name)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML 報告已產生：{out_path}", flush=True)
    print(f"0050 {row.get('price_0050')} 元｜推薦指數 {row.get('total_score')}/100｜"
          f"銀彈 {row.get('retail_cash_status')}｜圖表資料 {len(data['date'])} 筆", flush=True)
    if args.embed_out:
        # 內嵌片段插在 hub 首頁（repo 根目錄），歷史索引連結須以根目錄為基準
        index_links_root = build_index_links(args.out_dir, repo_path, base="")
        embed = render_embed(row, data, sections, args.support, args.resist,
                             args.core_line, index_links_root, gen_time,
                             args.date, SESSION_ZH_PY[args.session],
                             archive_href=repo_path)
        embed_path = os.path.expanduser(args.embed_out)
        os.makedirs(os.path.dirname(embed_path), exist_ok=True)
        with open(embed_path, "w", encoding="utf-8") as f:
            f.write(embed)
        print(f"首頁內嵌片段已產生：{embed_path}", flush=True)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())


def sections_to_html(items):
    """把 sec1-sec5 的 Markdown 風格字串轉成 <ul><li>…</li></ul>。"""
    lis = []
    for s in items:
        esc = htmlmod.escape(s)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        lis.append(f"<li>{esc}</li>")
    return "<ul>\n" + "\n".join(lis) + "\n</ul>"
