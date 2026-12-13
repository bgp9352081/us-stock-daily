"""0050 報告推送腳本（新規格）。

推送內容（每次產出後）：
  (1) data/0050_history.csv
  (2) 當次 HTML 報告：reports/YYYY/MM/YYYY-MM-DD_01-premarket.html /
      _02-intraday.html / _03-postmarket.html
  (3) 根目錄 README.md（最近 30 筆紀錄 Markdown 總表＋HTML 連結）
  (4) 首頁 hub：產生器已寫入 pages/0050_latest_embed.html 與
      pages/0050_latest.json；本腳本只在 0050_latest.json 尚未對應
      本次報告時才回填，再呼叫 publish_pages.py --push（它會重產 hub
      index.html、把 {tw0050_embed} 片段內嵌在頂部，並推送 pages/）。
      ※ 首頁維持 hub、頂部內嵌最新 0050 報告全文（使用者 2026-12-11
        18:01 決定），不把根目錄 index.html 覆寫為 0050 報告。

Commit Message：feat(0050): YYYY-MM-DD [盤前|盤中|收盤] 指數 XX/100｜散戶銀彈：[充足|消耗中|枯竭]

推送流程（避免與 publish_pages.py 互相覆蓋 head）：
  1. 以共用同步紀錄 <repo>/pages.muse-github-snapshot-sync.json
     的最後一筆 commit SHA 檢查遠端 head；不一致就中止、不強推。
  2. 先推 data/ + reports/ + README.md（本腳本），成功後把新 SHA 追加到共用紀錄。
  3. 再呼叫 publish_pages.py --push（它會再檢查 head＝本腳本剛推的 SHA，
     通過後推送 pages/ 快照並更新共用紀錄）。
  4. 任何一步 push 失敗只記錄、不影響報告產出本身。

README.md 合併注意：pages/README.md 是 publish_pages.py 推送到 repo 根目錄的
同一份檔案；本腳本合併後會同步寫回 pages/README.md，讓每天 05:30 的美股
日報推送也帶著合併後的 README，不會把 0050 表格洗掉。

用法（repo 根目錄）：
    python src/tw0050/publish_0050.py --date 2026-12-11 --session close [--push]
預設 dry-run（只產生 staging、印出推送指令，不實際推送）。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

# （bootstrap 同 run_0050.py：讓直接執行時也能用 tw0050.* 絕對匯入）
import os as _os
_SYS_SRC = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _SYS_SRC not in sys.path:
    sys.path.insert(0, _SYS_SRC)
REPO_ROOT = _os.path.dirname(_SYS_SRC)

from tw0050.update_history import read_history

REPO_OWNER = "bgp9352081"
REPO = "us-stock-daily"
BRANCH = "main"
# GitHub CLI 路徑：可用環境變數 GITHUB_CLI 覆寫；找不到時 fallback 到
# Hatch 內建 CLI（/opt/hatch/bin/github），無需寫死本機路徑。
GITHUB_CLI = os.environ.get("GITHUB_CLI") or shutil.which("github") \
    or "/opt/hatch/bin/github"
CSV_PATH = os.path.join(REPO_ROOT, "data", "0050_history.csv")
STAGE_DIR = os.path.join(REPO_ROOT, "publish_stage")
PAGES_DIR = os.environ.get("TW0050_PAGES_DIR") or os.path.join(REPO_ROOT, "pages")
PAGES_SCRIPT = os.path.join(REPO_ROOT, "src", "us_stock", "publish_pages.py")
SYNC_RECORD = os.environ.get("TW0050_SYNC_RECORD") or os.path.join(
    REPO_ROOT, "pages.muse-github-snapshot-sync.json")
SESSION_LABEL = {"premarket": "盤前", "intraday": "盤中", "postmarket": "收盤"}
SESSION_NUM = {"premarket": "01", "intraday": "02", "postmarket": "03"}

README_TABLE_START = "<!-- 0050-latest-start -->"
README_TABLE_END = "<!-- 0050-latest-end -->"


def run_cli(args, timeout=300):
    try:
        r = subprocess.run([GITHUB_CLI] + args, capture_output=True, text=True,
                           timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except FileNotFoundError as e:
        return 127, f"找不到 GITHUB_CLI ({GITHUB_CLI}): {e}"


def remote_head_sha():
    rc, out = run_cli(["call-read-tool", "--name", "list_commits",
                       "--arguments-json", json.dumps(
                           {"owner": REPO_OWNER, "repo": REPO, "perPage": 1,
                            "fields": ["sha"]})])
    if rc != 0:
        return None, out
    m = re.search(r"\b[0-9a-f]{40}\b", out)
    return (m.group(0) if m else None), out


def read_sync_record():
    if os.path.exists(SYNC_RECORD):
        with open(SYNC_RECORD, encoding="utf-8") as f:
            return json.load(f)
    return []


def append_sync_record(new_sha, paths, source_dir):
    record = read_sync_record()
    record.append({"owner": REPO_OWNER, "repo": REPO, "branch": BRANCH,
                   "source_dir": os.path.abspath(source_dir),
                   "commit_sha": new_sha, "paths": sorted(paths)})
    tmp = SYNC_RECORD + ".tmp-" + str(os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SYNC_RECORD)


def read_repo_readme():
    """讀取 repo 根目錄 README.md（get_file_contents；失敗回 None）。"""
    rc, out = run_cli(["call-read-tool", "--name", "get_file_contents",
                       "--arguments-json", json.dumps(
                           {"owner": REPO_OWNER, "repo": REPO,
                            "path": "README.md"})])
    if rc != 0:
        print(f"警告：讀取 repo README.md 失敗：{out[:300]}", flush=True)
        return None
    try:
        d = json.loads(out)
    except Exception:
        return None
    # MCP 回傳格式：content 欄位（可能為 base64 或純文字）
    import base64
    content = d.get("content") or d.get("text") or ""
    if isinstance(content, dict):
        content = content.get("text", "")
    if d.get("encoding") == "base64" or (
            isinstance(content, str) and re.fullmatch(r"[A-Za-z0-9+/=\s]+", content or "")):
        try:
            return base64.b64decode(content).decode("utf-8")
        except Exception:
            pass
    return content if isinstance(content, str) else None


def merge_readme(existing, row, html_relpath):
    """把本次紀錄加入 README 最上方的 0050 最新紀錄表（最近 30 筆），
    保留既有內容不動。existing 為 repo 根目錄 README 現有文字。"""
    date = row["date"]
    sess = SESSION_LABEL[row["session"]]
    price = row.get("price_0050") or ""
    chg = row.get("change_pct") or ""
    score = row.get("total_score") or ""
    verdict = (row.get("buy_signal") or "").replace(",", "，")
    ammo = (row.get("retail_cash_status") or "").replace(",", "，")
    link = f"[報告]({html_relpath})"
    new_line = (f"| {date} | {sess} | {price} | {chg} | {score} | "
                f"{verdict} | {ammo} | {link} |")
    header = ("## 0050 長線低點與散戶銀彈報告 — 最新紀錄\n\n"
              "| 日期 | 時段 | 0050 價格 | 漲跌幅 % | 推薦指數 | 結論 | 散戶銀彈 | 報告 |\n"
              "| --- | --- | --- | --- | --- | --- | --- | --- |\n")
    if existing and README_TABLE_START in existing and README_TABLE_END in existing:
        m = re.search(re.escape(README_TABLE_START) + r"(.*?)"
                      + re.escape(README_TABLE_END), existing, re.S)
        old_block = m.group(1)
        old_lines = [ln for ln in old_block.splitlines()
                     if ln.startswith("| ") and not ln.startswith("| 日期")
                     and not ln.startswith("| ---")]
        old_lines = [ln for ln in old_lines if f"| {date} | {sess} |" not in ln]
        lines = [new_line] + old_lines[:29]
        new_block = (f"\n{README_TABLE_START}\n{header}"
                     + "\n".join(lines) + f"\n{README_TABLE_END}")
        return existing[:m.start()] + new_block + existing[m.end():]
    # 沒有既有表格：在最上方加入
    block = (f"{README_TABLE_START}\n{header}{new_line}\n{README_TABLE_END}\n\n")
    return block + (existing or "")


def main():
    ap = argparse.ArgumentParser(description="0050 報告推送（新規格）")
    ap.add_argument("--date", required=True, help="YYYY-MM-DD")
    ap.add_argument("--session", required=True,
                    choices=["premarket", "intraday", "postmarket"])
    ap.add_argument("--html", default=None,
                    help="本次 HTML 報告路徑（預設 outputs/0050-YYYY-MM-DD-0X-<session>.html）")
    ap.add_argument("--csv", default=CSV_PATH)
    ap.add_argument("--push", action="store_true", help="實際推送（預設 dry-run）")
    args = ap.parse_args()

    date = args.date
    session = args.session
    rid = f"{date}_{session}"
    rows, ok = read_history(args.csv)
    if not ok:
        print(f"錯誤：{args.csv} 表頭不符或不存在", flush=True)
        return 1
    row = next((r for r in rows if r["record_id"] == rid), None)
    if row is None:
        print(f"錯誤：CSV 沒有 {rid} 這一筆", flush=True)
        return 1

    num = SESSION_NUM[session]
    html_name = f"{date}_{num}-{session}.html"
    html_rel = f"reports/{date[:4]}/{date[5:7]}/{html_name}"
    html_src = args.html or os.path.join(REPO_ROOT, "outputs", html_name)
    # 舊檔名（0050- 前綴）也接受
    if not os.path.exists(html_src):
        alt = os.path.join(REPO_ROOT, "outputs", f"0050-{html_name}")
        if os.path.exists(alt):
            html_src = alt
    if not os.path.exists(html_src):
        print(f"錯誤：找不到本次 HTML 報告：{html_src}", flush=True)
        return 1

    score = row.get("total_score") or ""
    ammo = row.get("retail_cash_status") or ""
    commit_msg = (f"feat(0050): {date} {SESSION_LABEL[session]} "
                  f"指數 {score}/100｜散戶銀彈：{ammo}")
    print(f"推送內容：{html_rel}（指數 {score}/100，銀彈 {ammo}）", flush=True)
    print(f"Commit：{commit_msg}", flush=True)

    # ---- 1. staging（先清空舊殘留，避免重複上傳過期檔案）----
    if os.path.exists(STAGE_DIR):
        shutil.rmtree(STAGE_DIR)
    os.makedirs(STAGE_DIR, exist_ok=True)
    data_dst = os.path.join(STAGE_DIR, "data", "0050_history.csv")
    os.makedirs(os.path.dirname(data_dst), exist_ok=True)
    shutil.copy2(args.csv, data_dst)
    chart_json_src = os.path.join(REPO_ROOT, "data", "0050_chart.json")
    if os.path.exists(chart_json_src):
        shutil.copy2(chart_json_src, os.path.join(STAGE_DIR, "data", "0050_chart.json"))
    sent_json_src = os.path.join(REPO_ROOT, "data", "0050_sentiment.json")
    if os.path.exists(sent_json_src):
        shutil.copy2(sent_json_src, os.path.join(STAGE_DIR, "data", "0050_sentiment.json"))
    html_dst = os.path.join(STAGE_DIR, html_rel)
    os.makedirs(os.path.dirname(html_dst), exist_ok=True)
    shutil.copy2(html_src, html_dst)
    # README 合併
    existing_readme = read_repo_readme()
    if existing_readme is None:
        # 退回本地 pages/README.md 或 repo 根目錄 README.md
        local_readme = os.path.join(PAGES_DIR, "README.md")
        root_readme = os.path.join(REPO_ROOT, "README.md")
        if os.path.exists(local_readme):
            existing_readme = open(local_readme, encoding="utf-8").read()
        elif os.path.exists(root_readme):
            existing_readme = open(root_readme, encoding="utf-8").read()
        else:
            existing_readme = ""
        print("提示：改用本地 README.md 作為合併基底。", flush=True)
    merged = merge_readme(existing_readme, row, html_rel)
    readme_dst = os.path.join(STAGE_DIR, "README.md")
    with open(readme_dst, "w", encoding="utf-8") as f:
        f.write(merged)
    # 同步寫回 pages/README.md（讓 05:30 美股推送也帶著合併版）
    # 注意：fresh clone 可能尚無 pages/ 目錄，先建立再寫入
    os.makedirs(PAGES_DIR, exist_ok=True)
    with open(os.path.join(PAGES_DIR, "README.md"), "w", encoding="utf-8") as f:
        f.write(merged)
    print("README.md 已合併（最新 30 筆），並同步寫回 pages/README.md。", flush=True)

    # ---- 2. manifest（NUL 分隔，相對於 staging）----
    paths = []
    for root, _dirs, files in os.walk(STAGE_DIR):
        for fn in files:
            full = os.path.join(root, fn)
            paths.append(os.path.relpath(full, STAGE_DIR))
    paths = sorted(paths)
    manifest = os.path.join(REPO_ROOT, "publish_0050.manifest")
    with open(manifest, "wb") as f:
        for p in paths:
            f.write(p.encode("utf-8") + b"\x00")
    print(f"Manifest：{manifest}（{len(paths)} 個檔案）", flush=True)
    for p in paths:
        print(f"  - {p}", flush=True)

    push_cmd = [GITHUB_CLI, "push-files", "--owner", REPO_OWNER, "--repo", REPO,
                "--branch", BRANCH, "--message", commit_msg,
                "--source-dir", STAGE_DIR, "--paths-file", manifest]
    print("推送指令：", " ".join(push_cmd), flush=True)
    if not args.push:
        print("Dry-run 模式：未推送。如需推送請加 --push。", flush=True)
        return 0

    # ---- 3. head 檢查（共用同步紀錄）----
    record = read_sync_record()
    last_sha = record[-1]["commit_sha"] if record else None
    head_sha, out = remote_head_sha()
    if head_sha is None:
        print(f"錯誤：無法確認遠端 head：{out[:500]}", flush=True)
        return 1
    if last_sha and head_sha != last_sha:
        print(f"中止：遠端 head {head_sha} 與同步紀錄 {last_sha} 不一致，"
              "可能有他人寫入，需人工核對後再推送。", flush=True)
        return 1
    print(f"遠端 head 確認：{head_sha}（與同步紀錄一致）", flush=True)

    # ---- 4. 推送 data/ + reports/ + README.md ----
    r = subprocess.run(push_cmd, capture_output=True, text=True, timeout=600)
    print(r.stdout)
    print(r.stderr, file=sys.stderr)
    if r.returncode != 0:
        print("推送失敗（data/reports/README），同步紀錄未更新；報告產出本身不受影響。", flush=True)
        return 1
    m = re.search(r"\b[0-9a-f]{40}\b", r.stdout + r.stderr)
    if not m:
        print("警告：推送結束但未取得 commit SHA，同步紀錄未更新，請人工核對。", flush=True)
        return 1
    new_sha = m.group(0)
    append_sync_record(new_sha, paths, STAGE_DIR)
    print(f"推送成功，commit {new_sha}，同步紀錄已更新。", flush=True)

    # ---- 5. 首頁 hub：0050_latest.json（產生器已寫入則保留其內容，
    #      只在尚未寫入或不同筆時才以 CSV 列回填），呼叫 publish_pages.py --push ----
    # 產生器（tw0050_report.py）已在產報告時寫入 0050_latest.json 與
    # 0050_latest_embed.html（summary 為核心操作一句話）；本腳本只在
    # 該檔尚未對應本次報告時才回填，避免覆寫產生器的內容。
    # publish_pages.py --push 會重產 hub index.html（{tw0050_embed} 插槽
    # 內嵌最新 0050 報告全文）並推送 pages/ 快照。
    try:
        latest_path = os.path.join(PAGES_DIR, "0050_latest.json")
        existing = None
        if os.path.exists(latest_path):
            try:
                with open(latest_path, encoding="utf-8") as f:
                    existing = json.load(f)
            except Exception:
                existing = None
        if not (isinstance(existing, dict) and existing.get("file") == html_rel):
            summary = row.get("buy_signal") or ""
            latest = {
                "file": html_rel,
                "date": date,
                "session": SESSION_LABEL[session],
                "price": float(row["price_0050"]) if row.get("price_0050") else None,
                "chg_pct": float(row["change_pct"]) if row.get("change_pct") else None,
                "score": int(float(score)) if score != "" else None,
                "verdict": (row.get("buy_signal") or "").replace(",", "，"),
                "ammo": ammo,
                "summary": summary,
            }
            with open(latest_path, "w", encoding="utf-8") as f:
                json.dump(latest, f, ensure_ascii=False, indent=2)
            print(f"0050_latest.json 已更新：{latest_path}", flush=True)
        else:
            print(f"0050_latest.json 已由產生器寫入（{html_rel}），保留原內容。",
                  flush=True)
        r2 = subprocess.run([sys.executable, PAGES_SCRIPT, "--push"],
                            capture_output=True, text=True, timeout=600)
        print(r2.stdout)
        print(r2.stderr, file=sys.stderr)
        if r2.returncode != 0:
            print("提示：publish_pages.py --push 失敗（hub 首頁未更新），"
                  "報告與 CSV 已推送；請人工核對後重試。", flush=True)
    except Exception as e:
        print(f"提示：首頁 hub 更新步驟發生例外：{e}（報告與 CSV 已推送）", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
