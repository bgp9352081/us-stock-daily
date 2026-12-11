#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日報告發布到 GitHub Pages（由每日 05:30 排程在日報腳本跑完後呼叫）。
流程：
  1. 把最新的 daily_report_YYYY-MM-DD.html 與 backtest_20y_report.html 複製到 pages/，
     並依 daily_report.json 重新產生 pages/index.html（指向最新日報）。
  2. 寫出 NUL 分隔的 manifest（在 pages/ 之外），列出本次快照的全部檔案。
  3. 檢查遠端 main 分支 head SHA 是否與同步紀錄一致（單一寫入者；不一致則中止，需人工核對）。
  4. 執行 `github push-files` 推送；成功後把 commit SHA 寫入同步紀錄
     <pages-dir>.muse-github-snapshot-sync.json（與 source dir 相鄰，不在目錄內）。
前提：儲存庫 bgp9352081/us-stock-daily 已存在且為公開，Muse GitHub App 已安裝並有該 repo 存取權，
      且 GitHub Pages 已在 repo Settings 啟用（Deploy from branch → main）。若前提不符，腳本會明確報錯並退出，
      不會編造網址或假裝成功。
用法（repo 根目錄）：python src/us_stock/publish_pages.py [--push]
      [--pages-dir <repo>/pages] [--out-dir src/us_stock/outputs]
      不帶 --push 時只做檔案準備與 manifest，並印出 push 指令（dry-run）。
      預設以 repo 根目錄推導路徑（pages/、pages.manifest、
      pages.muse-github-snapshot-sync.json）；亦可用環境變數覆寫：
      TW0050_PAGES_DIR、TW0050_SYNC_RECORD、GITHUB_CLI。
"""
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
# GitHub CLI 路徑：可用環境變數 GITHUB_CLI 覆寫；找不到時 fallback 到
# Hatch 內建 CLI（/opt/hatch/bin/github），無需寫死本機路徑。
GITHUB_CLI = os.environ.get("GITHUB_CLI") or shutil.which("github") \
    or "/opt/hatch/bin/github"

INDEX_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>美股量化報告</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; padding: 32px 16px 56px; background: #f4f5f7; color: #1c1c1e;
  font-family: -apple-system, BlinkMacSystemFont, "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif; }}
.wrap {{ max-width: 760px; margin: 0 auto; }}
h1 {{ font-size: 26px; margin: 0 0 6px; }}
.sub {{ color: #6b7280; font-size: 14px; line-height: 1.8; margin-bottom: 24px; }}
.card {{ display: block; background: #fff; border: 1px solid #e5e7eb; border-radius: 14px;
  padding: 20px 22px; margin: 14px 0; text-decoration: none; color: inherit; }}
.card:hover {{ border-color: #2563eb; }}
.card h2 {{ margin: 0 0 8px; font-size: 18px; color: #2563eb; }}
.card p {{ margin: 4px 0; font-size: 14px; line-height: 1.8; color: #374151; }}
.card .tag {{ display: inline-block; font-size: 12px; font-weight: 700; color: #166534;
  background: #dcfce7; border-radius: 999px; padding: 2px 10px; margin-bottom: 8px; }}
.card .tag.warn {{ color: #9a3412; background: #ffedd5; }}
.note {{ color: #6b7280; font-size: 13px; line-height: 1.9; margin-top: 24px; }}
</style>
</head>
<body>
<div class="wrap">
<h1>美股量化報告</h1>
<div class="sub">中長線多因子選股回測與每日盤後分析報告。所有數據由程式實際抓取計算，槓桿 ETF 已全數排除。</div>
{tw0050_embed}{tw0050_section}
<a class="card" href="{daily_file}">
<span class="tag">最新 · 每日更新</span>
<h2>每日美股盤後分析報告 — {gen_date}</h2>
<p>數據截至 {data_date} 收盤。大盤狀態：{regime}，建議股票總水位 {exposure}%。</p>
<p>今日 ★ 推薦：{stars}。完整 40 檔量化掃描表支援排序與關鍵字搜尋。</p>
</a>

<a class="card" href="backtest_20y_report.html">
<span class="tag">20 年回測</span>
<h2>20 年中長線多因子策略回測報告（2006–2026）</h2>
<p>主策略 Top7：CAGR 17.24%、Sharpe 0.939、最大回撤 -28.33%，相對 S&amp;P 500 合成超額報酬 +6.70 個百分點。</p>
<p>含對數淨值曲線、回撤水下圖、年度報酬對比、三大股災壓力測試與倖存者偏差說明。</p>
</a>

<div class="note">每日報告於美股交易日收盤後（台灣時間週二至週六 05:30）自動更新。本站報告為量化掃描與回測結果，非投資建議；歷史績效不代表未來表現。</div>
</div>
</body>
</html>
"""


def run_cli(args):
    r = subprocess.run([GITHUB_CLI] + args, capture_output=True, text=True, timeout=300)
    return r.returncode, r.stdout + r.stderr


def regime_text(market):
    voo = market["VOO"]
    qqqm = market["QQQM"]
    if voo.get("above_ma200") is False:
        return "轉弱防禦"
    if qqqm.get("above_ma200") is False or (voo.get("dd_52w_pct") or 0) < -10:
        return "多頭回檔"
    return "多頭續強"


def main():
    do_push = "--push" in sys.argv
    # 允許以參數覆寫路徑（預設以上方 repo 根目錄推導值為準）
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
    shutil.copy2(os.path.join(OUT_DIR, "backtest_20y_report.html"),
                 os.path.join(PAGES_DIR, "backtest_20y_report.html"))
    shutil.copy2(os.path.join(OUT_DIR, latest_daily),
                 os.path.join(PAGES_DIR, latest_daily))
    # ---- 0050 最新報告（置於最上方）----
    # 若 pages/ 有 0050_latest_embed.html（最新報告全文片段），直接內嵌；
    # 否則退回 0050_latest.json 的摘要卡片。
    tw0050_embed = ""
    tw0050_section = ""
    tw0050_embed_path = os.path.join(PAGES_DIR, "0050_latest_embed.html")
    if os.path.exists(tw0050_embed_path):
        with open(tw0050_embed_path, encoding="utf-8") as f:
            tw0050_embed = f.read()
    tw0050_meta_path = os.path.join(PAGES_DIR, "0050_latest.json")
    if not tw0050_embed and os.path.exists(tw0050_meta_path):
        with open(tw0050_meta_path, encoding="utf-8") as f:
            t = json.load(f)
        sc = t["score"]
        light = "🟢" if sc >= 80 else "🟡" if sc >= 65 else "⚪" if sc >= 45 else "🟠" if sc >= 25 else "🔴"
        ammo_light = {"充足": "🟢", "消耗中": "🟡", "枯竭": "🔴"}.get(t.get("ammo", ""), "")
        tw0050_section = (
            '<a class="card" href="{file}">\n'
            '<span class="tag warn">0050 · 長線低點監控</span>\n'
            "<h2>0050 長線低點與散戶銀彈報告 — {date} {session}</h2>\n"
            "<p>0050 收 {price} 元（{chg:+.2f}%），買入推薦指數 <b>{score} / 100</b> "
            "{light} {verdict}。散戶銀彈：{ammo_light} {ammo}。</p>\n"
            "<p>{summary}</p>\n"
            "</a>\n"
        ).format(file=t["file"], date=t["date"], session=t["session"],
                 price=t["price"], chg=t["chg_pct"], score=t["score"],
                 light=light, verdict=t["verdict"], ammo=t["ammo"],
                 ammo_light=ammo_light, summary=t["summary"])
    index_html = INDEX_TEMPLATE.format(
        daily_file=latest_daily, gen_date=gen_date, data_date=data_date,
        regime=regime_text(market), exposure=market["equity_exposure_pct"],
        stars=stars_txt, tw0050_section=tw0050_section,
        tw0050_embed=tw0050_embed)
    with open(os.path.join(PAGES_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)
    print("pages/ 已更新：index.html、backtest_20y_report.html、" + latest_daily, flush=True)

    # ---- 3. Manifest（NUL 分隔，位於 pages/ 之外）----
    files = sorted(f for f in os.listdir(PAGES_DIR)
                   if os.path.isfile(os.path.join(PAGES_DIR, f)))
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
