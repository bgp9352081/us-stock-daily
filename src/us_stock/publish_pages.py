#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日報告發布到 GitHub Pages（由每日 05:30 排程及 0050 發布腳本呼叫）。
設計：首頁（index.html）維持簡潔的三大分類入口（0050 / 每日美股盤後分析報告 / 投資策略回測實驗報告），
每個卡片採 Top-Down 呈現最新關鍵結論，使用者點擊卡片進入各報告頁檢視完整圖表與細節。
"""
import html as _html
import json
import os
import re
import shutil
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))  # src/us_stock
REPO_ROOT = os.path.dirname(os.path.dirname(BASE_DIR))
OUT_DIR = os.path.join(BASE_DIR, "outputs")
PAGES_DIR = os.environ.get("TW0050_PAGES_DIR") or os.path.join(REPO_ROOT, "pages")
MANIFEST_PATH = os.path.join(REPO_ROOT, "pages.manifest")
SYNC_RECORD_PATH = os.environ.get("TW0050_SYNC_RECORD") or os.path.join(
    REPO_ROOT, "pages.muse-github-snapshot-sync.json")
OWNER = "bgp9352081"
REPO = "us-stock-daily"
BRANCH = "main"
GITHUB_CLI = os.environ.get("GITHUB_CLI") or shutil.which("github") \
    or "/opt/hatch/bin/github"

# 僅供舊版或內部參考用，不推送到 repo 根目錄
INTERNAL_ONLY_FILES = {"0050_latest_embed.html"}

INDEX_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>台美股量化報告總覽｜0050・每日美股・策略回測</title>
<style>
* {{ box-sizing: border-box; }}
:root {{
  --bg: #f1f5f9; --card: #ffffff; --text: #0f172a; --muted: #475569;
  --border: #cbd5e1; --accent: #2563eb; --ok-bg: #dcfce7; --ok-tx: #166534;
  --warn-bg: #ffedd5; --warn-tx: #9a3412; --blue-bg: #dbeafe; --blue-tx: #1e40af;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0b1120; --card: #161f33; --text: #f1f5f9; --muted: #94a3b8;
    --border: #26334d; --accent: #60a5fa; --ok-bg: #052e16; --ok-tx: #86efac;
    --warn-bg: #431407; --warn-tx: #fdba74; --blue-bg: #172554; --blue-tx: #93c5fd;
  }}
}}
html[data-theme="dark"] {{
  --bg: #0b1120; --card: #161f33; --text: #f1f5f9; --muted: #94a3b8;
  --border: #26334d; --accent: #60a5fa; --ok-bg: #052e16; --ok-tx: #86efac;
  --warn-bg: #431407; --warn-tx: #fdba74; --blue-bg: #172554; --blue-tx: #93c5fd;
}}
html[data-theme="light"] {{
  --bg: #f1f5f9; --card: #ffffff; --text: #0f172a; --muted: #475569;
  --border: #cbd5e1; --accent: #2563eb; --ok-bg: #dcfce7; --ok-tx: #166534;
  --warn-bg: #ffedd5; --warn-tx: #9a3412; --blue-bg: #dbeafe; --blue-tx: #1e40af;
}}
body {{
  margin: 0; padding: 28px 16px 64px; background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif;
  line-height: 1.65;
}}
.wrap {{ max-width: 1020px; margin: 0 auto; }}
.hub-hdr {{
  display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-start;
  gap: 12px; margin-bottom: 24px; padding-bottom: 16px; border-bottom: 1px solid var(--border);
}}
.hub-hdr h1 {{ font-size: 26px; margin: 0 0 6px; letter-spacing: -0.02em; }}
.hub-hdr .sub {{ color: var(--muted); font-size: 14px; margin: 0; }}
.theme-btn {{
  background: var(--card); color: var(--text); border: 1px solid var(--border);
  border-radius: 999px; padding: 7px 14px; font-size: 13px; font-weight: 600; cursor: pointer;
}}
.theme-btn:hover {{ border-color: var(--accent); }}
.hub-grid {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 18px; align-items: stretch;
}}
.hub-card {{
  display: flex; flex-direction: column; justify-content: space-between;
  background: var(--card); border: 1px solid var(--border); border-radius: 16px;
  padding: 22px 22px 20px; text-decoration: none; color: inherit;
  transition: transform 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease;
}}
.hub-card:hover {{
  transform: translateY(-2px); border-color: var(--accent);
  box-shadow: 0 12px 28px -12px rgba(37, 99, 235, 0.25);
}}
.hub-card .tag {{
  display: inline-block; font-size: 12px; font-weight: 700; border-radius: 999px;
  padding: 3px 11px; margin-bottom: 12px; background: var(--ok-bg); color: var(--ok-tx);
}}
.hub-card .tag.warn {{ background: var(--warn-bg); color: var(--warn-tx); }}
.hub-card .tag.blue {{ background: var(--blue-bg); color: var(--blue-tx); }}
.hub-card h2 {{ margin: 0 0 8px; font-size: 19px; line-height: 1.35; }}
.hub-card .headline {{ font-size: 22px; font-weight: 800; margin: 6px 0 10px; letter-spacing: -0.01em; }}
.hub-card .summary {{ margin: 0 0 10px; font-size: 14px; color: var(--muted); }}
.hub-card .summary strong {{ color: var(--text); }}
.hub-card .meta-line {{ font-size: 12.5px; color: var(--muted); margin: 0; }}
.hub-card .cta {{
  margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--border);
  font-size: 14px; font-weight: 700; color: var(--accent);
  display: flex; justify-content: space-between; align-items: center;
}}
.cta-col {{
  margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--border);
  display: flex; flex-direction: column; gap: 8px;
}}
.sub-cta {{
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 12px; border-radius: 9px; border: 1px solid var(--border);
  background: var(--bg); color: var(--accent); text-decoration: none;
  font-size: 13.5px; font-weight: 700;
}}
.sub-cta:hover {{ border-color: var(--accent); }}
.note {{ color: var(--muted); font-size: 13px; line-height: 1.85; margin-top: 28px; }}
</style>
</head>
<body>
<div class="wrap">
<header class="hub-hdr">
  <div>
    <h1>📊 台美股量化報告總覽</h1>
    <p class="sub">聚焦 Top-Down 核心結論，點擊任一報告卡片即可進入查看完整圖表與量化明細（槓桿 ETF 已全數排除）。</p>
  </div>
  <button type="button" class="theme-btn" id="hubThemeBtn" onclick="toggleHubTheme()">🌓 切換深淺主題</button>
</header>

<main class="hub-grid" aria-label="三大核心報告入口">
  {tw0050_card}

  <a class="hub-card" href="{daily_file}">
    <div>
      <span class="tag {us_tag_cls}">🇺🇸 每日美股盤後分析報告 · {data_date}</span>
      <h2>每日美股盤後分析報告</h2>
      <div class="headline">{regime}｜股票水位 {exposure}%</div>
      <p class="summary"><strong>★ 優先佈局：</strong>{stars}</p>
      <p class="summary">{us_regime_note}</p>
      <p class="meta-line">涵蓋 A/B/C/D 池共 40 檔量化掃描表（支援排序與篩選）｜產生日 {gen_date}</p>
    </div>
    <div class="cta"><span>點入看完整美股分析明細</span><span>→</span></div>
  </a>

  <div class="hub-card">
    <div>
      <span class="tag blue">📈 投資策略回測實驗報告 · 2006–2026（雙市場 20 年實證）</span>
      <h2>投資策略回測實驗報告</h2>
      <div class="headline">{bt_headline}</div>
      <p class="summary">{bt_summary}</p>
      <p class="summary">{tw_bt_summary}</p>
      <p class="meta-line">含台股 0050（乖離＋恐懼貪婪＋MoneyDJ散戶指標）與美股 Top7（200MA 降倉防禦）完整 20 年驗證</p>
    </div>
    <div class="cta-col">
      <a class="sub-cta" href="backtest_0050_20y_report.html"><span>🇹🇼 0050 20年低點＋散戶策略回測</span><span>→</span></a>
      <a class="sub-cta" href="backtest_20y_report.html"><span>🇺🇸 美股 20年多因子動能回測</span><span>→</span></a>
    </div>
  </div>
</main>

<footer class="note">
  排程自動更新：美股日報（台灣時間週二至週六 05:30）、台股 0050（週一至週五 08:15／11:30／15:30）。本站內容為自動化公開數據整理，非投資建議。
</footer>
</div>
<script>
function toggleHubTheme() {{
  var h = document.documentElement;
  var cur = h.getAttribute('data-theme');
  if (!cur) cur = (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
  h.setAttribute('data-theme', cur === 'dark' ? 'light' : 'dark');
}}
</script>
</body>
</html>
"""


def _esc(s):
    return _html.escape(str(s)) if s is not None else ""


def run_cli(args):
    r = subprocess.run([GITHUB_CLI] + args, capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout + r.stderr


def regime_text(market):
    voo = market["VOO"]
    qqqm = market["QQQM"]
    if voo.get("above_ma200") is False:
        return "轉弱防禦", "warn", "VOO 跌破 200MA，股票倉位降至 50%，其餘停泊 SGOV。"
    if qqqm.get("above_ma200") is False or (voo.get("dd_52w_pct") or 0) < -10:
        return "多頭回檔", "warn", "VOO 站上 200MA 但動能降溫，僅分批佈局達標標的。"
    return "多頭續強", "", "VOO 與 QQQM 皆站上 200MA，可維持 100% 股票水位。"


def _build_tw0050_card(meta: dict) -> str:
    if not meta:
        return (
            '<div class="hub-card"><div><span class="tag warn">🇹🇼 0050 監控</span>'
            '<h2>0050 長線低點與散戶銀彈報告</h2>'
            '<p class="summary">尚未產生最新 0050 摘要，請先執行 <code>src/tw0050/run_0050.py</code>。</p>'
            '</div></div>'
        )
    sc = meta.get("score")
    light = "🟢" if (sc or 0) >= 80 else "🟡" if (sc or 0) >= 65 else "⚪" if (sc or 0) >= 45 else "🟠" if (sc or 0) >= 25 else "🔴"
    chg = meta.get("chg_pct")
    chg_txt = f"{float(chg):+.2f}%" if chg is not None else "—"
    tag_cls = "" if (sc or 0) >= 65 else "warn"
    href = _esc(meta.get("file", "#"))
    return (
        f'<a class="hub-card" href="{href}">'
        '<div>'
        f'<span class="tag {tag_cls}">🇹🇼 0050 最新結論 · {_esc(meta.get("date"))} {_esc(meta.get("session"))}</span>'
        '<h2>0050 長線低點與散戶銀彈報告</h2>'
        f'<div class="headline">{light} 指數 {_esc(sc)}/100｜{_esc(meta.get("price"))} 元 ({_esc(chg_txt)})</div>'
        f'<p class="summary"><strong>買入結論：</strong>{_esc(meta.get("verdict"))}｜<strong>散戶銀彈：</strong>{_esc(meta.get("ammo"))}</p>'
        f'<p class="summary">{_esc(meta.get("summary"))}</p>'
        '<p class="meta-line">內含 10 年可縮放 5 合 1 互動趨勢圖（股價／散戶銀彈／法人籌碼／技術乖離／恐懼貪婪）</p>'
        '</div>'
        '<div class="cta"><span>點入看 0050 完整圖表與分析</span><span>→</span></div>'
        '</a>'
    )


def _read_tw0050_backtest_summary(repo_root: str) -> str:
    tw_json = os.path.join(repo_root, "src", "tw0050", "outputs", "backtest_0050_20y_results.json")
    if os.path.exists(tw_json):
        try:
            with open(tw_json, encoding="utf-8") as f:
                d = json.load(f)
            fw0 = d["forward_returns"][0]
            w = d["strategies"]["weighted_dca"]
            return (
                f"<strong>0050 20年驗證：</strong>評分 ≥75 買區未來 1 年平均報酬 "
                f"{fw0['avg_252']:+.2f}%（勝率 {fw0['win_252']:.1f}%），"
                f"動態加碼定投 XIRR {w['xirr_pct']:.2f}%。"
            )
        except Exception:
            pass
    return "<strong>0050 20年驗證：</strong>整合強化 MA 乖離、恐懼貪婪與 MoneyDJ 散戶結構之 2006–2026 長線實證。"


def _read_backtest_headline(out_dir: str) -> tuple:
    bt_json = os.path.join(out_dir, "backtest_20y_results.json")
    if os.path.exists(bt_json):
        try:
            with open(bt_json, encoding="utf-8") as f:
                d = json.load(f)
            m = d["results"]["20年多因子 Top7（主）"]
            sp = d["results"]["S&P 500 合成 (SPY/VOO) Buy&Hold"]
            headline = f"CAGR {m['cagr_pct']}%｜MDD {m['mdd_pct']}%"
            summary = (f"<strong>核心驗證：</strong>20 年 Top7 主策略 Sharpe {m['sharpe']}，"
                       f"相對 S&P 500 超額 +{d['excess_cagr_vs_sp500_pct']} 個百分點，"
                       f"最大回撤從 {sp['mdd_pct']}% 減半至 {m['mdd_pct']}%。")
            return headline, summary
        except Exception:
            pass
    return (
        "CAGR 17.24%｜MDD -28.33%",
        "<strong>核心驗證：</strong>20 年 Top7 主策略 Sharpe 0.939，相對 S&amp;P 500 超額 +6.70 個百分點，空頭最大回撤約為大盤一半。"
    )


def main():
    do_push = "--push" in sys.argv
    import argparse
    _ap = argparse.ArgumentParser(add_help=False)
    _ap.add_argument("--pages-dir", default=None)
    _ap.add_argument("--out-dir", default=None)
    _ap.add_argument("--sync-record", default=None)
    _ap.add_argument("--manifest", default=None)
    _known, _ = _ap.parse_known_args()
    global PAGES_DIR, OUT_DIR, SYNC_RECORD_PATH, MANIFEST_PATH
    if _known.pages_dir:
        PAGES_DIR = _known.pages_dir
    if _known.out_dir:
        OUT_DIR = _known.out_dir
    if _known.sync_record:
        SYNC_RECORD_PATH = _known.sync_record
    if _known.manifest:
        MANIFEST_PATH = _known.manifest

    # ---- 1. 找出最新日報 ----
    daily_files = sorted(
        f for f in os.listdir(OUT_DIR)
        if re.match(r"daily_report_\d{4}-\d{2}-\d{2}\.html$", f))
    if not daily_files:
        print("錯誤：outputs/ 沒有 daily_report_YYYY-MM-DD.html", flush=True)
        sys.exit(1)
    latest_daily = daily_files[-1]
    gen_date = latest_daily[len("daily_report_"):-len(".html")]
    with open(os.path.join(OUT_DIR, "daily_report.json"), encoding="utf-8") as f:
        report = json.load(f)
    data_date = report["data_date"]
    market = report["market"]
    stars = [k for k, v in report["tickers"].items() if v.get("grade") == "★"]
    stars_txt = "、".join(stars) if stars else "無（今日無達標標的，未硬湊）"
    print(f"最新日報：{latest_daily}（產生日 {gen_date}，數據日期 {data_date}）", flush=True)

    # ---- 2. 準備 pages/ ----
    os.makedirs(PAGES_DIR, exist_ok=True)
    bt_src = os.path.join(OUT_DIR, "backtest_20y_report.html")
    if os.path.exists(bt_src):
        shutil.copy2(bt_src, os.path.join(PAGES_DIR, "backtest_20y_report.html"))
    bt_0050_src = os.path.join(REPO_ROOT, "backtest_0050_20y_report.html")
    if os.path.exists(bt_0050_src):
        shutil.copy2(bt_0050_src, os.path.join(PAGES_DIR, "backtest_0050_20y_report.html"))
    shutil.copy2(os.path.join(OUT_DIR, latest_daily),
                 os.path.join(PAGES_DIR, latest_daily))

    tw0050_meta = {}
    tw0050_meta_path = os.path.join(PAGES_DIR, "0050_latest.json")
    if os.path.exists(tw0050_meta_path):
        with open(tw0050_meta_path, encoding="utf-8") as f:
            tw0050_meta = json.load(f)
    tw0050_card = _build_tw0050_card(tw0050_meta)

    bt_headline, bt_summary = _read_backtest_headline(OUT_DIR)
    tw_bt_summary = _read_tw0050_backtest_summary(REPO_ROOT)
    regime, us_tag_cls, us_regime_note = regime_text(market)
    index_html = INDEX_TEMPLATE.format(
        daily_file=_esc(latest_daily),
        gen_date=_esc(gen_date),
        data_date=_esc(data_date),
        regime=_esc(regime),
        us_tag_cls=us_tag_cls,
        us_regime_note=_esc(us_regime_note),
        exposure=_esc(market["equity_exposure_pct"]),
        stars=_esc(stars_txt),
        tw0050_card=tw0050_card,
        bt_headline=bt_headline,
        bt_summary=bt_summary,
        tw_bt_summary=tw_bt_summary,
    )
    with open(os.path.join(PAGES_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)
    print("pages/ 已更新：index.html、backtest_20y_report.html、" + latest_daily, flush=True)

    # ---- 3. Manifest（NUL 分隔，位於 pages/ 之外；排除內部組裝檔）----
    files = sorted(f for f in os.listdir(PAGES_DIR)
                   if f not in INTERNAL_ONLY_FILES and os.path.isfile(os.path.join(PAGES_DIR, f)))
    with open(MANIFEST_PATH, "wb") as f:
        for name in files:
            f.write(name.encode("utf-8") + b"\x00")
    print(f"Manifest：{MANIFEST_PATH}（{len(files)} 個檔案：{', '.join(files)}）", flush=True)

    push_cmd = [GITHUB_CLI, "push-files", "--owner", OWNER, "--repo", REPO,
                "--branch", BRANCH, "--message", f"Update daily report {gen_date}",
                "--source-dir", PAGES_DIR, "--paths-file", MANIFEST_PATH]
    print("推送指令：", " ".join(push_cmd), flush=True)
    if not do_push:
        print("Dry-run 模式：未推送。如需推送請加 --push。", flush=True)
        return 0

    # ---- 4. 檢查遠端 head 是否與同步紀錄一致 ----
    record = []
    if os.path.exists(SYNC_RECORD_PATH):
        with open(SYNC_RECORD_PATH, encoding="utf-8") as f:
            record = json.load(f)
    last_sha = record[-1]["commit_sha"] if record else None
    rc, out = run_cli(["call-read-tool", "--name", "list_commits",
                       "--arguments-json", json.dumps(
                           {"owner": OWNER, "repo": REPO, "perPage": 1,
                            "fields": ["sha"]})])
    head_sha = None
    m = re.search(r"\b[0-9a-f]{40}\b", out)
    if m:
        head_sha = m.group(0)
    if rc != 0 or head_sha is None:
        print(f"錯誤：無法確認遠端 {OWNER}/{REPO}@{BRANCH} 的 head（repo 可能不存在或無存取權）。"
              "請先確認儲存庫已建立、App 已授權該 repo、Pages 已啟用。", flush=True)
        print(out[:500], flush=True)
        sys.exit(1)
    if last_sha and head_sha != last_sha:
        print(f"中止：遠端 head {head_sha} 與同步紀錄 {last_sha} 不一致，"
              "可能有他人寫入，需人工核對後再推送。", flush=True)
        sys.exit(1)
    print(f"遠端 head 確認：{head_sha}（與同步紀錄一致）", flush=True)

    # ---- 5. 推送 ----
    r = subprocess.run(push_cmd, capture_output=True, text=True, timeout=600)
    print(r.stdout)
    print(r.stderr, file=sys.stderr)
    if r.returncode != 0:
        print("推送失敗，同步紀錄未更新。", flush=True)
        sys.exit(1)
    m = re.search(r"\b[0-9a-f]{40}\b", r.stdout + r.stderr)
    if not m:
        print("警告：推送指令結束但未取得 commit SHA，同步紀錄未更新，請人工核對遠端狀態。", flush=True)
        sys.exit(1)
    new_sha = m.group(0)
    entry = {"owner": OWNER, "repo": REPO, "branch": BRANCH,
             "source_dir": os.path.abspath(PAGES_DIR),
             "commit_sha": new_sha, "paths": files}
    record.append(entry)
    tmp = SYNC_RECORD_PATH + ".tmp-" + str(os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SYNC_RECORD_PATH)
    print(f"推送成功，commit {new_sha}，同步紀錄已更新：{SYNC_RECORD_PATH}", flush=True)
    print(f"公開網址（需 Pages 已啟用）：https://{OWNER}.github.io/{REPO}/", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
