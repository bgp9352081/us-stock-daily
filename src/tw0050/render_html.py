"""0050 深色 Top-Down HTML 報告產生器（Chart.js 4 互動趨勢圖＋共用外部資料檔）。

設計重點（Top-Down 結論優先）：
- 最上方即為「決策結論總覽卡」：買入推薦指數（0–100 進度條＋燈號）、散戶銀彈狀態、
  0050 現價與漲跌幅、核心操作一句話、關鍵支撐／壓力價位與四維得分一覽。
- 產物瘦身：HTML 內僅內嵌最近 30 筆輕量 JSON（`R_RECENT`，供本機雙擊 `file://` 立即開圖），
  完整 10 年歷史資料抽離至單一共用 `data/0050_chart.json`，切換「近3月／近1年／近3年／最多10年」
  時才按需 `fetch()` 載入並受惠瀏覽器快取，單檔 HTML 從 ~294 KB 降至 ~24 KB。
- 共用渲染核心 `render_fragment()` 同時輸出：
  (1) 封存頁 `render_html()`（reports/YYYY/MM/*.html，頂部含正確 ../../../index.html 導覽列）
  (2) 首頁內嵌片段 `render_embed()`（pages/0050_latest_embed.html）
- 防護：`</` 轉義為 `<\\/` 防止 JSON 內嵌截斷 XSS；`build_index_links()` 同時掃描 `reports/` 與 `out_dir`。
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

BADGE_CLS = {"🟢": "green", "🟡": "yellow", "⚪": "gray",
             "🟠": "orange", "🔴": "red"}
BAR_COLOR = {"🟢": "#22c55e", "🟡": "#eab308", "⚪": "#9ca3af",
             "🟠": "#f97316", "🔴": "#ef4444"}

# ---------------------------------------------------------------------------
# 片段專用 CSS（全部以 .tw0050-embed 限定作用範圍，自適應 Hub 主題）
# ---------------------------------------------------------------------------
EMBED_CSS = """
.tw0050-embed {
  background: #0f172a; color: #e2e8f0; border: 1px solid #1e293b; border-radius: 16px;
  padding: 22px 20px 26px; margin: 0 0 24px;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif;
}
.tw0050-embed * { box-sizing: border-box; }
.tw0050-embed a { color: #60a5fa; text-decoration: none; }
.tw0050-embed a:hover { text-decoration: underline; }
.tw0050-embed .tw-hdr { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 14px; }
.tw0050-embed .tw-title { font-size: 21px; margin: 0 0 4px; line-height: 1.35; color: #f8fafc; font-weight: 800; }
.tw0050-embed .tw-sub { color: #94a3b8; font-size: 13px; line-height: 1.7; }
.tw0050-embed .full-link { display: inline-block; padding: 7px 14px; background: #2563eb;
  color: #fff; border-radius: 999px; font-size: 13px; font-weight: 700; white-space: nowrap; }
.tw0050-embed .full-link:hover { background: #1d4ed8; text-decoration: none; }

/* Top-Down 決策結論卡 */
.tw0050-embed .exec-card {
  background: linear-gradient(135deg, #111c33 0%, #172542 100%);
  border: 1px solid #2b3b5c; border-radius: 14px; padding: 20px; margin-bottom: 18px;
}
.tw0050-embed .exec-top { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 12px; }
.tw0050-embed .score-pill { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.tw0050-embed .score-num { font-size: 32px; font-weight: 900; color: #f8fafc; letter-spacing: -0.02em; line-height: 1; }
.tw0050-embed .score-den { font-size: 14px; color: #94a3b8; font-weight: 600; }
.tw0050-embed .badge { display: inline-block; font-size: 13px; font-weight: 700; border-radius: 999px; padding: 4px 12px; }
.tw0050-embed .badge.green { color: #bbf7d0; background: #14532d; }
.tw0050-embed .badge.yellow { color: #fef08a; background: #713f12; }
.tw0050-embed .badge.gray { color: #e2e8f0; background: #334155; }
.tw0050-embed .badge.orange { color: #ffedd5; background: #7c2d12; }
.tw0050-embed .badge.red { color: #fecaca; background: #7f1d1d; }
.tw0050-embed .px-box { text-align: right; }
.tw0050-embed .px-box .price { font-size: 20px; font-weight: 800; color: #f8fafc; }
.tw0050-embed .px-box .meta { color: #94a3b8; font-size: 12.5px; }
.tw0050-embed .up { color: #4ade80; font-weight: 700; }
.tw0050-embed .down { color: #f87171; font-weight: 700; }
.tw0050-embed .bar { height: 9px; background: #1e293b; border-radius: 999px; overflow: hidden; margin: 4px 0 14px; }
.tw0050-embed .bar > div { height: 100%; border-radius: 999px; }

.tw0050-embed .oneline-box {
  background: rgba(15, 23, 42, 0.72); border-left: 4px solid #3b82f6;
  border-radius: 8px; padding: 12px 14px; margin: 0 0 14px; font-size: 15px; line-height: 1.75; color: #f1f5f9;
}
.tw0050-embed .exec-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 10px; }
.tw0050-embed .mini-stat { background: rgba(15, 23, 42, 0.55); border: 1px solid #26334d; border-radius: 10px; padding: 10px 12px; }
.tw0050-embed .mini-stat .k { font-size: 11.5px; color: #94a3b8; margin-bottom: 3px; font-weight: 600; }
.tw0050-embed .mini-stat .v { font-size: 14px; font-weight: 700; color: #f8fafc; line-height: 1.45; }
.tw0050-embed .mini-stat code { background: #1e293b; border-radius: 5px; padding: 1px 5px; font-size: 12.5px; color: #fbbf24; }

.tw0050-embed .dim-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 8px; margin-top: 12px; }
.tw0050-embed .dim-chip { background: #111827; border: 1px solid #1e293b; border-radius: 9px; padding: 8px 10px; font-size: 12.5px; }
.tw0050-embed .dim-chip .d-top { display: flex; justify-content: space-between; font-weight: 700; margin-bottom: 5px; }
.tw0050-embed .dim-chip .d-bar { height: 5px; background: #1e293b; border-radius: 999px; overflow: hidden; }
.tw0050-embed .dim-chip .d-bar > div { height: 100%; background: #3b82f6; border-radius: 999px; }

.tw0050-embed h2 { font-size: 18px; margin: 28px 0 12px; color: #f8fafc; border-bottom: 1px solid #1e293b; padding-bottom: 6px; }
.tw0050-embed h3 { font-size: 15.5px; margin: 18px 0 8px; color: #f1f5f9; }
.tw0050-embed p, .tw0050-embed li { font-size: 14.5px; line-height: 1.85; }
.tw0050-embed ul { margin: 6px 0; padding-left: 20px; }
.tw0050-embed .analysis-card { background: #111827; border: 1px solid #1e293b; border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; }
.tw0050-embed .analysis-card h3 { margin: 0 0 8px; color: #93c5fd; font-size: 15.5px; }
.tw0050-embed table { width: 100%; border-collapse: collapse; background: #111827; font-size: 14px; border-radius: 10px; overflow: hidden; }
.tw0050-embed th, .tw0050-embed td { border: 1px solid #26334d; padding: 9px 12px; text-align: left; line-height: 1.6; vertical-align: top; }
.tw0050-embed th { background: #1e293b; color: #f8fafc; }
.tw0050-embed td.num { text-align: center; font-weight: 700; white-space: nowrap; }
.tw0050-embed .total td { font-weight: 800; background: #451a03; }
.tw0050-embed .note { color: #94a3b8; font-size: 12.5px; line-height: 1.85; margin-top: 18px; }
.tw0050-embed .chart-note { color: #94a3b8; font-size: 12.5px; margin: 6px 0 0; }
.tw0050-embed .chart-block { background: #111827; border: 1px solid #1e293b; border-radius: 14px; padding: 14px 16px 10px; margin-bottom: 16px; }
.tw0050-embed .chart-block h3 { margin: 0 0 10px; }
.tw0050-embed .chart-wrap { position: relative; height: 290px; user-select: none; touch-action: pan-y; cursor: crosshair; }
.tw0050-embed .drag-box { position: absolute; top: 0; bottom: 0; background: rgba(59, 130, 246, 0.22);
  border-left: 1px solid #60a5fa; border-right: 1px solid #60a5fa; pointer-events: none; display: none; z-index: 4; }
.tw0050-embed .range-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 4px 0 10px; }
.tw0050-embed .range-row button, .tw0050-embed .zoom-row button {
  background: #1e293b; color: #e2e8f0; border: 1px solid #334155; border-radius: 999px;
  padding: 6px 13px; font-size: 13px; cursor: pointer; font-weight: 600;
}
.tw0050-embed .range-row button.active { background: #2563eb; border-color: #2563eb; color: #fff; font-weight: 700; }
.tw0050-embed .zoom-row {
  display: flex; flex-wrap: wrap; gap: 7px; align-items: center;
  background: #111827; border: 1px solid #1e293b; border-radius: 12px;
  padding: 8px 12px; margin: 0 0 14px; font-size: 12.5px; color: #94a3b8;
}
.tw0050-embed .zoom-row button:hover, .tw0050-embed .range-row button:hover { border-color: #60a5fa; }
.tw0050-embed .zoom-row input[type="date"] {
  background: #0f172a; color: #e2e8f0; border: 1px solid #334155; border-radius: 7px;
  padding: 4px 8px; font-size: 12.5px; color-scheme: dark;
}
.tw0050-embed .zoom-hint { font-size: 12px; color: #94a3b8; margin: 0 0 14px; }
.tw0050-embed .chart-status { font-size: 12px; color: #94a3b8; margin-left: auto; }
.tw0050-embed ul.index { columns: 2; column-gap: 24px; }
.tw0050-embed ul.index li { margin-bottom: 4px; break-inside: avoid; }
@media (max-width: 600px) {
  .tw0050-embed { padding: 16px 14px 22px; }
  .tw0050-embed .chart-wrap { height: 250px; }
  .tw0050-embed .px-box { text-align: left; }
  .tw0050-embed ul.index { columns: 1; }
}
"""

PAGE_CSS = """
* { box-sizing: border-box; }
body { margin: 0; padding: 20px 14px 56px; background: #0b1120; color: #e2e8f0;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }
.wrap { max-width: 920px; margin: 0 auto; }
.topnav { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
  background: #111827; border: 1px solid #1e293b; border-radius: 12px; padding: 10px 14px; margin-bottom: 16px; font-size: 13.5px; }
.topnav a { color: #60a5fa; text-decoration: none; font-weight: 600; }
.topnav a:hover { text-decoration: underline; }
.topnav .links { display: flex; flex-wrap: wrap; gap: 14px; }
"""

# ---------------------------------------------------------------------------
# 片段內嵌 JS：預設用 30 筆 R_RECENT 立即畫圖；切換長天期時按需載入共用 JSON
# ---------------------------------------------------------------------------
FRAGMENT_JS_TEMPLATE = """(function() {
if (typeof Chart === "undefined") return;
const R_RECENT = __TW0050_DATA__;
const HAS = __TW0050_HAS__;
const CHART_URL = __TW0050_CHART_URL__;
const PFX = "__TW0050_PREFIX__";
const SESSION_ZH = {"premarket": "盤前", "intraday": "盤中", "postmarket": "收盤"};
let R_FULL = null;
const view = { R: R_RECENT, idx: [], spanDays: 30, baseRange: "30" };

Chart.defaults.color = "#94a3b8";
Chart.defaults.borderColor = "rgba(148,163,184,0.12)";
Chart.defaults.font.family = "-apple-system, BlinkMacSystemFont, 'PingFang TC', 'Microsoft JhengHei', sans-serif";

async function ensureFullSeries() {
  if (R_FULL) return R_FULL;
  if (!CHART_URL) return R_RECENT;
  const st = document.getElementById(PFX + "chartStatus");
  if (st) st.textContent = "載入長天期歷史資料中…";
  try {
    const res = await fetch(CHART_URL, { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    R_FULL = await res.json();
    if (st) st.textContent = "已載入 " + R_FULL.date.length + " 筆歷史紀錄";
    return R_FULL;
  } catch (err) {
    if (st) st.textContent = "本機預覽或離線模式僅顯示最近 30 筆（網站部署可看 10 年）";
    return R_RECENT;
  }
}

function indicesForPreset(R, range) {
  const n = R.date.length;
  if (range === "30" || n <= 30) return Array.from({length: Math.min(30, n)}, (_, i) => n - Math.min(30, n) + i);
  const days = {"3m": 92, "1y": 365, "3y": 1096, "10y": 3653}[range] || 3653;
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

function indicesForDates(R, sDate, eDate) {
  const idx = [];
  const d0 = new Date(sDate), d1 = new Date(eDate);
  const span = (d1 - d0) / 86400000;
  for (let i = 0; i < R.date.length; i++) {
    const d = R.date[i];
    if (d < sDate || d > eDate) continue;
    if (span <= 60 || R.session[i] === "postmarket" || i === R.date.length - 1) idx.push(i);
  }
  return idx;
}

function labelsFor(R, idx) {
  return idx.map(i => {
    const d = R.date[i];
    return R.session[i] === "postmarket" ? d : d + " " + (SESSION_ZH[R.session[i]] || R.session[i]);
  });
}

function formatXTick(val) {
  const lbl = this.getLabelForValue(val) || "";
  if (!lbl) return "";
  if (view.spanDays > 365) return lbl.slice(0, 7);   // YYYY-MM
  if (view.spanDays > 120) return lbl.slice(2, 10);  // YY-MM-DD
  return lbl.slice(5);                               // MM-DD (含盤前/盤中)
}

function pick(R, idx, key) { return idx.map(i => R[key][i]); }
function constLine(idx, v) { return idx.map(() => v); }
const charts = {};

function syncDateInputs() {
  if (!view.idx.length) return;
  const sEl = document.getElementById(PFX + "startDate");
  const eEl = document.getElementById(PFX + "endDate");
  const st = document.getElementById(PFX + "chartStatus");
  const d0 = view.R.date[view.idx[0]];
  const d1 = view.R.date[view.idx[view.idx.length - 1]];
  view.spanDays = Math.max(1, Math.round((new Date(d1) - new Date(d0)) / 86400000));
  if (sEl) {
    sEl.min = view.R.date[0]; sEl.max = view.R.date[view.R.date.length - 1];
    sEl.value = d0;
  }
  if (eEl) {
    eEl.min = view.R.date[0]; eEl.max = view.R.date[view.R.date.length - 1];
    eEl.value = d1;
  }
  if (st) st.textContent = d0 + " ～ " + d1 + "（共 " + view.idx.length + " 筆）";
}

function buildCharts(R, idx) {
  view.R = R; view.idx = idx;
  syncDateInputs();
  const labels = labelsFor(R, idx);
  const xScale = {
    ticks: { maxTicksLimit: 9, autoSkip: true, maxRotation: 0, callback: formatXTick }
  };
  const common = {responsive: true, maintainAspectRatio: false, animation: {duration: 180},
    interaction: {mode: "index", intersect: false},
    plugins: {legend: {labels: {boxWidth: 12, font: {size: 12}}}}};
  charts.c1 = new Chart(document.getElementById(PFX + "ch1"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "0050 股價（還原元）", _key: "price", data: pick(R, idx, "price"), borderColor: "#60a5fa", backgroundColor: "#60a5fa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2},
      {label: "買入推薦指數", _key: "score", data: pick(R, idx, "score"), borderColor: "#fbbf24", backgroundColor: "#fbbf24", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.score},
      {label: "65 分試單線", data: constLine(idx, 65), borderColor: "#eab308", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1},
      {label: "80 分積極加碼線", data: constLine(idx, 80), borderColor: "#22c55e", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1}
    ]},
    options: Object.assign({}, common, {scales: {
      x: xScale,
      y: {type: "linear", position: "left", title: {display: true, text: "股價（元）"}},
      y1: {type: "linear", position: "right", min: 0, max: 100, grid: {drawOnChartArea: false}, title: {display: true, text: "指數"}}
    }})});
  charts.c2 = new Chart(document.getElementById(PFX + "ch2"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "0050 股價趨勢（元）", _key: "price", data: pick(R, idx, "price"), borderColor: "rgba(248,250,252,0.85)", backgroundColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", spanGaps: true, pointRadius: 0, borderWidth: 1.8, order: 0},
      {label: "大盤融資維持率 %", _key: "maint", data: pick(R, idx, "maint"), borderColor: "#f87171", backgroundColor: "#f87171", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.maint},
      {label: "140% 斷頭警戒線", data: constLine(idx, 140), borderColor: "#ef4444", borderDash: [6, 4], yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 1},
      {label: "小台散戶多空比 %", _key: "mtx", data: pick(R, idx, "mtx"), borderColor: "#a78bfa", backgroundColor: "#a78bfa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.mtx},
      {label: "0050 折溢價 %", _key: "prem", data: pick(R, idx, "prem"), borderColor: "#34d399", backgroundColor: "#34d399", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.prem},
      {label: "零股成交量（股）", _key: "odd", data: pick(R, idx, "odd"), borderColor: "#fbbf24", backgroundColor: "rgba(251,191,36,0.25)", yAxisID: "y1", type: "bar", spanGaps: true, hidden: !HAS.odd}
    ]},
    options: Object.assign({}, common, {scales: {
      x: xScale,
      y: {type: "linear", position: "left", title: {display: true, text: "%"}},
      y1: {type: "linear", position: "right", grid: {drawOnChartArea: false}, title: {display: true, text: "零股（股）"}},
      yPrice: {type: "linear", position: "right", display: false, grid: {drawOnChartArea: false}}
    }})});
  charts.c3 = new Chart(document.getElementById(PFX + "ch3"), {type: "bar",
    data: {labels: labels, datasets: [
      {label: "0050 股價趨勢（元）", _key: "price", data: pick(R, idx, "price"), type: "line", borderColor: "rgba(248,250,252,0.85)", backgroundColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", spanGaps: true, pointRadius: 0, borderWidth: 1.8, order: 0},
      {label: "大戶買賣超（張）", _key: "whale", data: pick(R, idx, "whale"), backgroundColor: "#60a5fa", yAxisID: "y", hidden: !HAS.whale},
      {label: "散戶買賣超（張）", _key: "retail", data: pick(R, idx, "retail"), backgroundColor: "#f472b6", yAxisID: "y", hidden: !HAS.retail},
      {label: "外資買賣超（張）", _key: "foreign", data: pick(R, idx, "foreign"), backgroundColor: "#34d399", yAxisID: "y", hidden: !HAS.foreign},
      {label: "八大官股買賣超（億元）", _key: "gov", data: pick(R, idx, "gov"), type: "line", borderColor: "#fbbf24", backgroundColor: "#fbbf24", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.gov}
    ]},
    options: Object.assign({}, common, {scales: {
      x: xScale,
      y: {type: "linear", position: "left", title: {display: true, text: "張"}},
      y1: {type: "linear", position: "right", grid: {drawOnChartArea: false}, title: {display: true, text: "億元"}},
      yPrice: {type: "linear", position: "right", display: false, grid: {drawOnChartArea: false}}
    }})});
  charts.c4 = new Chart(document.getElementById(PFX + "ch4"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "0050 股價趨勢（元）", _key: "price", data: pick(R, idx, "price"), borderColor: "rgba(248,250,252,0.85)", backgroundColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", spanGaps: true, pointRadius: 0, borderWidth: 1.8, order: 0},
      {label: "20MA 乖離 %", _key: "b20", data: pick(R, idx, "b20"), borderColor: "#60a5fa", backgroundColor: "#60a5fa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.b20},
      {label: "60MA 乖離 %", _key: "b60", data: pick(R, idx, "b60"), borderColor: "#a78bfa", backgroundColor: "#a78bfa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.b60},
      {label: "240MA 乖離 %", _key: "b240", data: pick(R, idx, "b240"), borderColor: "#34d399", backgroundColor: "#34d399", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.b240},
      {label: "RSI(14)", _key: "rsi", data: pick(R, idx, "rsi"), borderColor: "#fbbf24", backgroundColor: "#fbbf24", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.rsi},
      {label: "RSI=30 超賣線", data: constLine(idx, 30), borderColor: "#ef4444", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1}
    ]},
    options: Object.assign({}, common, {scales: {
      x: xScale,
      y: {type: "linear", position: "left", title: {display: true, text: "乖離 %"}},
      y1: {type: "linear", position: "right", min: 0, max: 100, grid: {drawOnChartArea: false}, title: {display: true, text: "RSI"}},
      yPrice: {type: "linear", position: "right", display: false, grid: {drawOnChartArea: false}}
    }})});
  charts.c5 = new Chart(document.getElementById(PFX + "ch5"), {type: "line",
    data: {labels: labels, datasets: [
      {label: "0050 股價趨勢（元）", _key: "price", data: pick(R, idx, "price"), borderColor: "rgba(248,250,252,0.85)", backgroundColor: "rgba(248,250,252,0.85)", yAxisID: "yPrice", spanGaps: true, pointRadius: 0, borderWidth: 1.8, order: 0},
      {label: "CNN 恐懼貪婪指數", _key: "fg", data: pick(R, idx, "fg"), borderColor: "#f59e0b", backgroundColor: "#f59e0b", yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.fg},
      {label: "極度恐懼線 (25)", data: constLine(idx, 25), borderColor: "#ef4444", borderDash: [6, 4], yAxisID: "y1", spanGaps: true, pointRadius: 0, borderWidth: 1},
      {label: "MoneyDJ 散戶買進 %", _key: "mdj_buy", data: pick(R, idx, "mdj_buy"), borderColor: "#f472b6", backgroundColor: "#f472b6", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 1.8, hidden: !HAS.mdj_buy},
      {label: "MoneyDJ 散戶賣出 %", _key: "mdj_sell", data: pick(R, idx, "mdj_sell"), borderColor: "#34d399", backgroundColor: "#34d399", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 1.8, hidden: !HAS.mdj_sell},
      {label: "散戶買賣淨差 %", _key: "mdj_net", data: pick(R, idx, "mdj_net"), borderColor: "#60a5fa", backgroundColor: "#60a5fa", yAxisID: "y", spanGaps: true, pointRadius: 0, borderWidth: 2, hidden: !HAS.mdj_net}
    ]},
    options: Object.assign({}, common, {scales: {
      x: xScale,
      y: {type: "linear", position: "left", title: {display: true, text: "散戶指標 %"}},
      y1: {type: "linear", position: "right", min: 0, max: 100, grid: {drawOnChartArea: false}, title: {display: true, text: "恐懼貪婪"}},
      yPrice: {type: "linear", position: "right", display: false, grid: {drawOnChartArea: false}}
    }})});
}

function redrawCharts(R, idx) {
  if (!idx || idx.length < 2) return;
  view.R = R; view.idx = idx;
  syncDateInputs();
  const labels = labelsFor(R, idx);
  [charts.c1, charts.c2, charts.c3, charts.c4, charts.c5].filter(Boolean).forEach(c => {
    c.data.labels = labels;
    c.data.datasets.forEach((d) => {
      if (d._key) d.data = pick(R, idx, d._key);
      else if (d.label.indexOf("65 分") >= 0) d.data = constLine(idx, 65);
      else if (d.label.indexOf("80 分") >= 0) d.data = constLine(idx, 80);
      else if (d.label.indexOf("140%") >= 0) d.data = constLine(idx, 140);
      else if (d.label.indexOf("RSI=30") >= 0) d.data = constLine(idx, 30);
      else if (d.label.indexOf("極度恐懼") >= 0) d.data = constLine(idx, 25);
    });
    c.update();
  });
}

function clearPresetHighlight() {
  document.querySelectorAll("#" + PFX + "rangeRow button").forEach(x => {
    x.classList.remove("active");
    x.setAttribute("aria-pressed", "false");
  });
}

async function applyPreset(range) {
  view.baseRange = range;
  const R = (range === "30") ? R_RECENT : await ensureFullSeries();
  redrawCharts(R, indicesForPreset(R, range));
}

async function zoomStep(factor) {
  let R = view.R;
  let cur = view.idx;
  if (factor > 1 && R === R_RECENT && CHART_URL) {
    const full = await ensureFullSeries();
    if (full !== R_RECENT) {
      const d0 = R.date[cur[0]], d1 = R.date[cur[cur.length - 1]];
      R = full;
      cur = indicesForDates(R, d0, d1);
    }
  }
  const fullPool = indicesForDates(R, R.date[0], R.date[R.date.length - 1]);
  const sPos = Math.max(0, fullPool.indexOf(cur[0]));
  const ePos = Math.max(sPos + 1, fullPool.indexOf(cur[cur.length - 1]));
  const len = ePos - sPos + 1;
  const newLen = Math.max(10, Math.min(fullPool.length, Math.round(len * factor)));
  const mid = (sPos + ePos) / 2;
  let ns = Math.round(mid - newLen / 2);
  let ne = ns + newLen - 1;
  if (ns < 0) { ns = 0; ne = Math.min(fullPool.length - 1, newLen - 1); }
  if (ne >= fullPool.length) { ne = fullPool.length - 1; ns = Math.max(0, ne - newLen + 1); }
  clearPresetHighlight();
  redrawCharts(R, fullPool.slice(ns, ne + 1));
}

function panStep(dir) {
  const R = view.R, cur = view.idx;
  const fullPool = indicesForDates(R, R.date[0], R.date[R.date.length - 1]);
  const sPos = Math.max(0, fullPool.indexOf(cur[0]));
  const ePos = Math.max(sPos + 1, fullPool.indexOf(cur[cur.length - 1]));
  const len = ePos - sPos + 1;
  const shift = Math.max(2, Math.round(len * 0.25)) * dir;
  let ns = sPos + shift, ne = ePos + shift;
  if (ns < 0) { ns = 0; ne = Math.min(fullPool.length - 1, len - 1); }
  if (ne >= fullPool.length) { ne = fullPool.length - 1; ns = Math.max(0, ne - len + 1); }
  clearPresetHighlight();
  redrawCharts(R, fullPool.slice(ns, ne + 1));
}

async function applyCustomDates() {
  const sEl = document.getElementById(PFX + "startDate");
  const eEl = document.getElementById(PFX + "endDate");
  if (!sEl || !eEl || !sEl.value || !eEl.value) return;
  const d0 = sEl.value <= eEl.value ? sEl.value : eEl.value;
  const d1 = sEl.value <= eEl.value ? eEl.value : sEl.value;
  const R = await ensureFullSeries();
  const idx = indicesForDates(R, d0, d1);
  if (idx.length >= 2) {
    clearPresetHighlight();
    redrawCharts(R, idx);
  }
}

function attachDragZoom(chartKey, canvasId) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || !canvas.parentElement) return;
  const wrap = canvas.parentElement;
  const box = document.createElement("div");
  box.className = "drag-box";
  wrap.appendChild(box);
  let startX = null;

  canvas.addEventListener("pointerdown", (e) => {
    const ch = charts[chartKey];
    if (!ch || !ch.chartArea) return;
    const rect = canvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    if (x < ch.chartArea.left || x > ch.chartArea.right) return;
    startX = x;
    box.style.left = x + "px";
    box.style.width = "0px";
    box.style.display = "block";
    canvas.setPointerCapture(e.pointerId);
  });

  canvas.addEventListener("pointermove", (e) => {
    if (startX === null) return;
    const rect = canvas.getBoundingClientRect();
    const ch = charts[chartKey];
    const x = Math.max(ch.chartArea.left, Math.min(ch.chartArea.right, e.clientX - rect.left));
    box.style.left = Math.min(startX, x) + "px";
    box.style.width = Math.abs(x - startX) + "px";
  });

  function endDrag(e) {
    if (startX === null) return;
    const rect = canvas.getBoundingClientRect();
    const ch = charts[chartKey];
    const x2 = Math.max(ch.chartArea.left, Math.min(ch.chartArea.right, e.clientX - rect.left));
    const x1 = startX;
    startX = null;
    box.style.display = "none";
    if (Math.abs(x2 - x1) < 12) return;
    const xScale = ch.scales.x;
    const iA = Math.max(0, Math.min(view.idx.length - 1, Math.round(xScale.getValueForPixel(Math.min(x1, x2)))));
    const iB = Math.max(0, Math.min(view.idx.length - 1, Math.round(xScale.getValueForPixel(Math.max(x1, x2)))));
    if (iB - iA >= 3) {
      clearPresetHighlight();
      redrawCharts(view.R, view.idx.slice(iA, iB + 1));
    }
  }
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", () => { startX = null; box.style.display = "none"; });
  canvas.addEventListener("dblclick", () => {
    const btn = document.querySelector("#" + PFX + "rangeRow button[data-range='" + view.baseRange + "']");
    if (btn) btn.click();
    else applyPreset(view.baseRange);
  });
}

document.getElementById(PFX + "rangeRow").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-range]");
  if (!b) return;
  clearPresetHighlight();
  b.classList.add("active");
  b.setAttribute("aria-pressed", "true");
  applyPreset(b.dataset.range);
});
document.getElementById(PFX + "zoomIn").addEventListener("click", () => zoomStep(0.6));
document.getElementById(PFX + "zoomOut").addEventListener("click", () => zoomStep(1.7));
document.getElementById(PFX + "panLeft").addEventListener("click", () => panStep(-1));
document.getElementById(PFX + "panRight").addEventListener("click", () => panStep(1));
document.getElementById(PFX + "zoomReset").addEventListener("click", () => {
  const btn = document.querySelector("#" + PFX + "rangeRow button[data-range='" + view.baseRange + "']");
  if (btn) btn.click();
  else applyPreset("30");
});
document.getElementById(PFX + "startDate").addEventListener("change", applyCustomDates);
document.getElementById(PFX + "endDate").addEventListener("change", applyCustomDates);

const idx0 = indicesForPreset(R_RECENT, "30");
buildCharts(R_RECENT, idx0);
attachDragZoom("c1", PFX + "ch1");
attachDragZoom("c2", PFX + "ch2");
attachDragZoom("c3", PFX + "ch3");
attachDragZoom("c4", PFX + "ch4");
attachDragZoom("c5", PFX + "ch5");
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


def _slice_data(data: dict, n: int) -> dict:
    """擷取最近 n 筆序列化資料供內嵌（約 3–4 KB）。"""
    total = len(data.get("date", []))
    if total <= n:
        return data
    start = total - n
    return {k: v[start:] for k, v in data.items()}


def chart_data(csv_path, latest_date, sentiment_path=None):
    """讀取 CSV（與 sidecar 0050_sentiment.json），回傳（圖表資料 dict，最新一筆 row，原始列列表）。
    圖表資料嚴格上限 latest_date 往前最多 10 年。"""
    rows, ok = read_history(csv_path)
    if not ok:
        raise ValueError(f"{csv_path} 表頭不符或不存在")
    from datetime import date as _date, timedelta
    cutoff = latest_date - timedelta(days=365 * 10 + 3)
    rows = [r for r in rows if r["date"] <= latest_date.isoformat()
            and _date.fromisoformat(r["date"]) >= cutoff]
    if sentiment_path is None:
        sentiment_path = os.path.join(os.path.dirname(os.path.abspath(csv_path)), "0050_sentiment.json")
    fg_hist, mdj_hist = {}, {}
    if sentiment_path and os.path.exists(sentiment_path):
        try:
            s_obj = json.load(open(sentiment_path, encoding="utf-8"))
            fg_hist = s_obj.get("fear_greed") or {}
            mdj_hist = s_obj.get("moneydj_retail") or {}
        except Exception:
            pass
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
        "fg": [_num((fg_hist.get(r["date"]) or {}).get("score")) for r in rows],
        "mdj_buy": [_num((mdj_hist.get(r["date"]) or {}).get("buy_pct")) for r in rows],
        "mdj_sell": [_num((mdj_hist.get(r["date"]) or {}).get("sell_pct")) for r in rows],
        "mdj_net": [_num((mdj_hist.get(r["date"]) or {}).get("net_pct")) for r in rows],
    }
    latest = rows[-1] if rows else None
    return data, latest, rows


def export_chart_json(csv_path, out_json_path, latest_date, sentiment_path=None):
    """輸出精簡版 10 年共用圖表 JSON 供所有 HTML 按需載入（避免每檔重複內嵌 ~270 KB）。"""
    data, _latest, _rows = chart_data(csv_path, latest_date, sentiment_path=sentiment_path)
    os.makedirs(os.path.dirname(os.path.abspath(out_json_path)), exist_ok=True)
    with open(out_json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return out_json_path


def _series_has_data(data, key):
    return any(v is not None for v in data[key])


def render_fragment(row, data, sections, support, resist, core_line,
                    index_links, gen_time, title_date, session_label,
                    archive_href=None, id_prefix="tw0050_",
                    chart_json_url=None):
    """核心渲染函式（Top-Down 結構）：頂部結論決策卡 → 四維拆解 → 4 張互動圖 → 詳細分析 5 節 → 索引。"""
    score = _num(row.get("total_score"))
    light, short_verdict, _full_verdict = band_for(score)
    ammo_key = (row.get("retail_cash_status") or "").strip()
    ammo_light, ammo_txt = AMMO.get(ammo_key, ("⚪", "尚未判定"))
    price = _num(row.get("price_0050"))
    chg = _num(row.get("change_pct"))
    twii = _num(row.get("twii"))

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

    def _pct(v, m):
        return int(round((v / m) * 100)) if v is not None and m > 0 else 0

    has = {k: _series_has_data(data, k) for k in
           ["price", "score", "maint", "mtx", "prem", "odd", "whale",
            "retail", "foreign", "gov", "b20", "b60", "b240", "rsi",
            "fg", "mdj_buy", "mdj_sell", "mdj_net"]}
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
        "c5": [n for n, k in [("CNN 恐懼貪婪", "fg"), ("MoneyDJ 散戶買進%", "mdj_buy"),
                              ("MoneyDJ 散戶賣出%", "mdj_sell")]
               if not has[k]],
    }

    def _note(items):
        if not items:
            return ""
        return ('<p class="chart-note">⚠️ ' + "、".join(items)
                + ' 尚無歷史累積資料，將於後續紀錄自動繪製。</p>')

    sections_html = ""
    for title, body in sections:
        sections_html += f'<div class="analysis-card"><h3>{htmlmod.escape(title)}</h3>\n{body}</div>\n'

    index_html = ""
    if index_links:
        items = "\n".join(
            f'<li><a href="{htmlmod.escape(href)}">{htmlmod.escape(label)}</a></li>'
            for label, href in index_links)
        index_html = ("<h2>📚 歷史報告索引（最近 15 份）</h2>\n<ul class=\"index\">\n"
                      + items + "\n</ul>")

    full_link = ""
    if archive_href:
        full_link = (f'<a class="full-link" href="{htmlmod.escape(archive_href)}">'
                     f'看完整封存報告 →</a>')

    recent_data = _slice_data(data, 30)
    data_json = json.dumps(recent_data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    has_json = json.dumps(has, ensure_ascii=False).replace("</", "<\\/")
    if chart_json_url is None:
        chart_json_url = "data/0050_chart.json" if archive_href else "../../../data/0050_chart.json"
    chart_url_json = json.dumps(chart_json_url, ensure_ascii=False).replace("</", "<\\/")

    js = (FRAGMENT_JS_TEMPLATE
          .replace("__TW0050_PREFIX__", id_prefix)
          .replace("__TW0050_DATA__", data_json)
          .replace("__TW0050_HAS__", has_json)
          .replace("__TW0050_CHART_URL__", chart_url_json))

    body = f"""<div class="tw0050-embed" id="tw0050-full">
<div class="tw-hdr">
  <div>
    <h2 class="tw-title">🇹🇼 0050 長線低點與散戶銀彈報告｜{htmlmod.escape(title_date)} {htmlmod.escape(session_label)}</h2>
    <div class="tw-sub">產生時間：{htmlmod.escape(gen_time)} (UTC+8)｜資料來源：證交所、集保、期交所、元大投信（已分割還原）</div>
  </div>
  {full_link}
</div>

<div class="exec-card">
  <div class="exec-top">
    <div class="score-pill">
      <span class="score-num">{score_txt}<span class="score-den"> / 100</span></span>
      <span class="badge {badge_cls}">{light} {htmlmod.escape(short_verdict)}</span>
      <span class="badge gray">{ammo_light} {htmlmod.escape(ammo_txt)}</span>
    </div>
    <div class="px-box">
      <div class="price">0050 <b>{_fmt(price)}</b> 元 <span class="{chg_cls}">{chg_txt}</span></div>
      <div class="meta">加權指數 {_fmt(twii)} 點</div>
    </div>
  </div>
  <div class="bar"><div style="width:{score_pct}%; background:{bar_color};"></div></div>
  <div class="oneline-box"><b>核心操作結論：</b>{htmlmod.escape(core_line)}</div>
  <div class="exec-grid">
    <div class="mini-stat"><div class="k">支撐觀察價位</div><div class="v"><code>{htmlmod.escape(support)}</code></div></div>
    <div class="mini-stat"><div class="k">壓力觀察價位</div><div class="v"><code>{htmlmod.escape(resist)}</code></div></div>
  </div>
  <div class="dim-strip">
    <div class="dim-chip"><div class="d-top"><span>散戶銀彈（含 MoneyDJ）</span><span>{_s(s_retail)} / 40</span></div><div class="d-bar"><div style="width:{_pct(s_retail, 40)}%"></div></div></div>
    <div class="dim-chip"><div class="d-top"><span>技術面（強化乖離）</span><span>{_s(s_tech)} / 25</span></div><div class="d-bar"><div style="width:{_pct(s_tech, 25)}%"></div></div></div>
    <div class="dim-chip"><div class="d-top"><span>大戶與法人籌碼</span><span>{_s(s_chip)} / 15</span></div><div class="d-bar"><div style="width:{_pct(s_chip, 15)}%"></div></div></div>
    <div class="dim-chip"><div class="d-top"><span>恐懼貪婪與國安消息</span><span>{_s(s_news)} / 20</span></div><div class="d-bar"><div style="width:{_pct(s_news, 20)}%"></div></div></div>
  </div>
</div>

<h2>📈 互動趨勢圖（支援短／中／10 年切換與同步縮放）</h2>
<div class="range-row" id="{id_prefix}rangeRow">
  <button type="button" data-range="30" aria-pressed="true" class="active">近30次</button>
  <button type="button" data-range="3m" aria-pressed="false">近3月</button>
  <button type="button" data-range="1y" aria-pressed="false">近1年</button>
  <button type="button" data-range="3y" aria-pressed="false">近3年</button>
  <button type="button" data-range="10y" aria-pressed="false">最多10年</button>
  <span class="chart-status" id="{id_prefix}chartStatus">預設顯示最近 30 筆</span>
</div>
<div class="zoom-row" aria-label="時間區間縮放與平移控制">
  <button type="button" id="{id_prefix}zoomIn">＋ 放大</button>
  <button type="button" id="{id_prefix}zoomOut">－ 縮小</button>
  <button type="button" id="{id_prefix}panLeft">◀ 較早</button>
  <button type="button" id="{id_prefix}panRight">▶ 較新</button>
  <button type="button" id="{id_prefix}zoomReset">重置</button>
  <span>自訂區間：</span>
  <input type="date" id="{id_prefix}startDate" aria-label="起始日期">
  <span>～</span>
  <input type="date" id="{id_prefix}endDate" aria-label="結束日期">
</div>
<p class="zoom-hint">💡 提示：可直接在任一圖表上<strong>水平拖曳框選放大</strong>（或雙擊圖表重置），5 張圖表將同步縮放；長天期自動顯示 <code>YYYY-MM</code> 年份標籤。</p>

<div class="chart-block">
  <h3>① 0050 股價（已分割還原）vs 買入推薦指數</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch1" role="img" aria-label="0050 股價與買入推薦指數走勢圖"></canvas></div>
  <p class="chart-note">虛線：65 分小額試單線、80 分積極加碼線；2025-06-18 前歷史股價已依 1 拆 4 還原。</p>
</div>

<div class="chart-block">
  <h3>② 散戶銀彈消耗趨勢（疊加 0050 股價）</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch2" role="img" aria-label="散戶銀彈消耗趨勢圖"></canvas></div>
  {_note(missing_notes["c2"])}
  <p class="chart-note">白線為 0050 股價趨勢（元，滑鼠懸停可看精確價格）；紅色虛線為大盤融資維持率 140% 斷頭警戒線。</p>
</div>

<div class="chart-block">
  <h3>③ 大戶與法人籌碼流向（疊加 0050 股價）</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch3" role="img" aria-label="大戶與法人籌碼流向圖"></canvas></div>
  {_note(missing_notes["c3"])}
  <p class="chart-note">白線為 0050 股價趨勢（元）；買賣超單位：張（八大官股為億元），正值＝買超、負值＝賣超。</p>
</div>

<div class="chart-block">
  <h3>④ 長線技術位階（疊加 0050 股價）</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch4" role="img" aria-label="長線技術位階與乖離率圖"></canvas></div>
  {_note(missing_notes["c4"])}
  <p class="chart-note">白線為 0050 股價趨勢（元）；RSI=30 為超賣參考線，乖離率為負代表股價位於均線之下。</p>
</div>

<div class="chart-block">
  <h3>⑤ 恐懼貪婪指數 & MoneyDJ 散戶指標（疊加 0050 股價）</h3>
  <div class="chart-wrap"><canvas id="{id_prefix}ch5" role="img" aria-label="CNN 恐懼貪婪與 MoneyDJ 散戶指標走勢圖"></canvas></div>
  {_note(missing_notes["c5"])}
  <p class="chart-note">白線為 0050 股價趨勢（元）；CNN 恐懼貪婪 ≤25 為極度恐懼（紅虛線），MoneyDJ 散戶買賣淨差為負表示散戶大舉殺出。</p>
</div>

<h2>🔍 詳細分析拆解（依 5 大維度）</h2>
{sections_html}

<h2>📊 評分拆解明細表</h2>
<table>
<tr><th>評估維度</th><th>得分</th><th>滿分</th></tr>
<tr><td><b>散戶銀彈消耗度（含 MoneyDJ 散戶指標）</b></td><td class="num">{_s(s_retail)}</td><td class="num">40</td></tr>
<tr><td>技術面與長線乖離位階</td><td class="num">{_s(s_tech)}</td><td class="num">25</td></tr>
<tr><td>大戶與法人籌碼</td><td class="num">{_s(s_chip)}</td><td class="num">15</td></tr>
<tr><td>恐懼貪婪與國安消息面</td><td class="num">{_s(s_news)}</td><td class="num">20</td></tr>
<tr class="total"><td>總計</td><td class="num">{score_txt}</td><td class="num">100</td></tr>
</table>

{index_html}

<div class="note">資料來源與時間：0050 價量與均線/RSI 為證交所 STOCK_DAY 日線（已還原分割）；三大法人為證交所 T86/BFI82U；零股為證交所 TWT53U／盤中零股排行；融資為證交所 MI_MARGN／openapi（個股）；維持率與外資期貨空單為 FunSTX 籌碼表；集保週資料為 HiStock 集保戶股權分散表；淨值／折溢價為 Goodinfo 當日淨值；美股為 yfinance；國安基金／消息面為公開新聞。未取得的數據皆標註 ⚠️，絕不編造。</div>
<div class="note">免責聲明：本報告為自動化公開數據整理與策略評分，僅供個人長期投資紀律參考，不構成投資建議。</div>
</div>"""

    return ("<style>\n" + EMBED_CSS + "\n</style>\n"
            + body + "\n"
            + f'<script src="{CHARTJS_CDN}" crossorigin="anonymous" referrerpolicy="no-referrer"></script>\n'
            + "<script>\n" + js + "\n</script>\n")


def render_html(row, data, sections, support, resist, core_line, index_links,
                gen_time, title_date, session_label):
    """封存檔：完整 HTML 頁面（reports/YYYY/MM/*.html），頂部帶正確 ../../../index.html 導覽列。"""
    frag = render_fragment(row, data, sections, support, resist, core_line,
                           index_links, gen_time, title_date, session_label,
                           archive_href=None, chart_json_url="../../../data/0050_chart.json")
    return ("<!DOCTYPE html>\n<html lang=\"zh-Hant\">\n<head>\n"
            "<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>0050 長線低點與散戶銀彈報告｜{htmlmod.escape(title_date)} {htmlmod.escape(session_label)}</title>\n"
            "<style>\n" + PAGE_CSS + "\n</style>\n</head>\n<body>\n"
            "<div class=\"wrap\">\n"
            "<nav class=\"topnav\" aria-label=\"頁面導覽\">"
            "<a href=\"../../../index.html\">← 回台美股總覽首頁</a>"
            "<div class=\"links\">"
            "<a href=\"../../../backtest_0050_20y_report.html\">0050 20年回測</a>"
            "<a href=\"../../../backtest_20y_report.html\">美股 20年回測</a>"
            "</div></nav>\n"
            + frag +
            "</div>\n</body>\n</html>\n")


def render_embed(row, data, sections, support, resist, core_line, index_links,
                 gen_time, title_date, session_label, archive_href):
    """首頁內嵌片段：與封存檔共用 render_fragment()，資料指向根目錄相對路徑 data/0050_chart.json。"""
    return render_fragment(row, data, sections, support, resist, core_line,
                           index_links, gen_time, title_date, session_label,
                           archive_href=archive_href,
                           chart_json_url="data/0050_chart.json")


SESSION_ZH_PY = {"premarket": "盤前", "intraday": "盤中", "postmarket": "收盤"}
SESSION_NUM_PY = {"premarket": "01", "intraday": "02", "postmarket": "03"}


def build_index_links(out_dir, current_repo_path, limit=15, base=None):
    """最近 15 份 HTML 報告的相對連結（同時掃描 repo/reports/ 與 out_dir，並去重排序）。"""
    import glob
    seen = {}
    search_globs = [
        os.path.join(REPO_ROOT, "reports", "*", "*", "*_0[123]-*.html"),
    ]
    if out_dir:
        search_globs.append(os.path.join(out_dir, "*_0[123]-*.html"))
    for pattern in search_globs:
        for p in glob.glob(pattern):
            fname = os.path.basename(p)
            m = re.match(r"(\d{4})-(\d{2})-(\d{2})_0(\d)-(\w+)\.html", fname)
            if not m:
                continue
            seen[fname] = f"reports/{m.group(1)}/{m.group(2)}/{fname}"
    cands = sorted(seen.items(), reverse=True)
    links = []
    cur_dir = base if base is not None else os.path.dirname(current_repo_path)
    for fname, repo_path in cands[:limit]:
        rel = os.path.relpath(repo_path, cur_dir) if cur_dir else repo_path
        label = fname.replace(".html", "").replace("_", " ")
        links.append((label, rel))
    return links


def main():
    import argparse
    import datetime as dt
    ap = argparse.ArgumentParser(description="0050 深色 HTML 報告產生器")
    ap.add_argument("--date", required=True)
    ap.add_argument("--session", required=True,
                    choices=["premarket", "intraday", "postmarket"])
    ap.add_argument("--sections", required=True,
                    help="分析節次 JSON：[{title, body}]（body 為 HTML）")
    ap.add_argument("--support", required=True)
    ap.add_argument("--resist", required=True)
    ap.add_argument("--core-line", required=True)
    ap.add_argument("--csv", default=os.path.join(REPO_ROOT, "data", "0050_history.csv"))
    ap.add_argument("--out-dir", default=os.path.join(REPO_ROOT, "outputs"))
    ap.add_argument("--gen-time", default=None)
    ap.add_argument("--embed-out", default=None,
                    help="同時把首頁內嵌片段寫到此路徑（例如 <repo>/pages/0050_latest_embed.html）")
    ap.add_argument("--chart-json-out", default=os.path.join(REPO_ROOT, "data", "0050_chart.json"),
                    help="共用 10 年圖表 JSON 輸出路徑")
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
    target_d = dt.date.fromisoformat(args.date)
    data, _latest, _rows = chart_data(args.csv, target_d)
    if args.chart_json_out:
        export_chart_json(args.csv, args.chart_json_out, target_d)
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


def sections_to_html(items):
    """把 sec1-sec5 的 Markdown 風格字串轉成 <ul><li>…</li></ul>。"""
    lis = []
    for s in items:
        esc = htmlmod.escape(s)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        lis.append(f"<li>{esc}</li>")
    return "<ul>\n" + "\n".join(lis) + "\n</ul>"


if __name__ == "__main__":
    import sys
    sys.exit(main())
