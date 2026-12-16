# Muse AI 每日自動化執行手冊（MUSE_AI_GUIDE.md）

> 對象：**Muse AI**（排程與 GitHub 推送代理）  
> 目標 Repo：`bgp9352081/us-stock-daily`（`main` 分支，GitHub Pages 從根目錄發布）  
> 原則：**所有自動化腳本一律以本 repo 內的 `src/` 為單一真相源**，不再修改或執行舊的 `~/workspace/tw0050/` 或 `~/workspace/us-stocks/` 副本。

---

## 0. 首次接手／人類改版後的一次性同步檢查（重要）

當使用者將優化後的程式碼推送到 GitHub `main` 後，Muse AI 第一次跑排程前必須先做兩件事：

1. **拉取最新程式碼**：
   ```bash
   cd ~/workspace/us-stock-daily
   git pull --rebase origin main
   ```
2. **確認共用鎖檔 `pages.muse-github-snapshot-sync.json` 與遠端最新 SHA 對齊**：
   - `publish_0050.py` 與 `publish_pages.py` 會檢查遠端 `main` head SHA 是否等於 `pages.muse-github-snapshot-sync.json` 的最後一筆 `commit_sha`。
   - **若人類或外部環境剛推過新 commit 到 `main`**，排程會安全中止（不會強推覆蓋）。此時 Muse AI 需先用 `github call-read-tool --name list_commits` 取得遠端最新 `sha`（並確認無非預期衝突），更新本機 `pages.muse-github-snapshot-sync.json` 的最後一筆 `commit_sha` 後再執行 `--push`。

---

## 1. 每日排程時間表（台北時間 UTC+8）

| 排程 | 執行時機 | 任務內容 | 對應指令 |
| :--- | :--- | :--- | :--- |
| **美股日報** | 週二～週六 **05:30** | 抓 40 檔美股＋加密貨幣收盤價與基本面，更新 `daily_report_*.html` 與首頁 `index.html` | `daily_us_stock_report.py` → `publish_pages.py --push` |
| **0050 盤前** | 週一～週五 **08:15** | 搜集前晚新聞／國安基金／台指期夜盤寫入 `extras`，產出 `01-premarket` 並推送 | `run_0050.py --session premarket` → `publish_0050.py --push` |
| **0050 盤中** | 週一～週五 **11:30** | 查詢盤中零股排行／Goodinfo 即時淨值折溢價寫入 `extras`，產出 `02-intraday`（若有設定 `FUGLE_API_KEY` 自動統計盤中逐筆大戶／散戶買賣力與即時零股，否則用 TWSE MIS 即時價）並推送 | `run_0050.py --session intraday` → `publish_0050.py --push` |
| **0050 收盤** | 週一～週五 **15:30** | 彙整當日籌碼、融資、CNN 恐懼貪婪、MoneyDJ 散戶指標與新聞寫入 `extras`，產出 `03-postmarket`、更新 `0050_history.csv`＋`0050_sentiment.json`＋`0050_chart.json`＋首頁並推送 | `run_0050.py --session postmarket` → `publish_0050.py --push` |

> **休市日規則**：`run_0050.py` 會自動檢查週末與 `fetch_data.py` 休市日表，若非交易日會印出 `跳過：...` 並以 exit code `0` 結束，**此時請勿執行 `publish_0050.py --push`**。

---

## 2. `extras` JSON 補充資料格式（由 Muse AI 搜尋後寫入）

`run_0050.py` 支援透過 `--extras state/extras_YYYY-MM-DD_<session>.json` 傳入公開程式端點難以直接取得的新聞與盤中輔助資料（所有欄位皆選填，**查不到就省略或留 null，絕對不可編造數字**）：

```json
{
  "odd_intraday_shares": 12500000,
  "odd_intraday_ratio": 1.45,
  "odd_intraday_source": "TWSE 盤中零股排行",
  "nav": 86.06,
  "premium_pct": 0.10,
  "nav_source": "Goodinfo / 元大投信即時預估淨值",
  "nsf": "active",
  "nsf_note": "國安基金護盤進行中",
  "news_risk": "mid",
  "news_bullets": "美國 CPI 符合預期，費半反彈 +1.2%",
  "night_futures": "台指期夜盤 +120 點",
  "gov_buy": "昨日八大官股買超 18.5 億元（T+1）",
  "gov_bank_net_bn": 18.5,
  "mtx_retail_ratio": -11.16,
  "mini_micro": "小台 -11.16%（偏空）",
  "news_items": [
    "標題一摘要",
    "標題二摘要"
  ]
}
```

- `nsf` 僅能為：`"active"` / `"standby"` / `"exit"` / `"none"`
- `news_risk` 僅能為：`"high"`（系統性利空擴散）/ `"mid"`（漲跌互見）/ `"low"`（利空鈍化）

---

## 3. 標準執行指令模板（Muse AI 直接照跑）

### A. 0050 單一時段流程（以收盤 `postmarket` 為例，盤前改 `premarket`、盤中改 `intraday`）

```bash
cd ~/workspace/us-stock-daily
git pull --rebase origin main

TODAY=$(TZ=Asia/Taipei date +%F)

# 1. 產出報告、更新 data/0050_history.csv、data/0050_chart.json、pages/0050_latest_embed.html
python src/tw0050/run_0050.py \
  --session postmarket \
  --date "$TODAY" \
  --extras "state/extras_${TODAY}_postmarket.json"

# 2. 僅在有產生當日報告時推送（會依序推 data/ + reports/ + README.md，再呼叫 publish_pages.py --push 更新首頁）
python src/tw0050/publish_0050.py --date "$TODAY" --session postmarket --push
```

### B. 每日美股盤後流程（週二至週六 05:30）

```bash
cd ~/workspace/us-stock-daily
git pull --rebase origin main

# 1. 抓取 40 檔美股與 ^IRX 計算 Top-Down 報告（寫入 src/us_stock/outputs/）
python src/us_stock/daily_us_stock_report.py

# 2. 更新首頁 index.html 與美股最新報表並推送到 GitHub Pages
python src/us_stock/publish_pages.py --push
```

### C. 選填：使用 FinMind（完全免費）或 FinLab VIP 補齊歷史空白籌碼欄

```bash
cd ~/workspace/us-stock-daily
# 推薦免費方案（免額外套件、免 Token 即可跑，設定免費 FINMIND_API_TOKEN 可升至 600 次/小時）：
.venv/bin/python src/tw0050/backfill_finmind.py --refresh-chart-json

# 若另有 FinLab VIP 帳號想補齊集保／折溢價歷史：
export FINLAB_API_TOKEN="你的_FinLab_VIP_Token"
.venv/bin/python src/tw0050/backfill_finlab.py --dry-run
.venv/bin/python src/tw0050/backfill_finlab.py
```

---

## 4. 給 Muse AI 的注意事項（嚴守紀律）

1. **禁止手動修改已發布產出**：不要手改 `index.html`、`data/0050_history.csv`、`data/0050_chart.json`、`data/0050_sentiment.json`、`reports/`，一律交由上述腳本產生。
2. **禁止推送內部暫存檔**：`publish_pages.py` 已自動排除 `0050_latest_embed.html`，且 `publish_0050.py` 會在每次推送前清空 `publish_stage/`，勿手動把 `pages/` 或 `outputs/` 提交到根目錄。
3. **缺值誠實原則**：若盤中或盤後抓取失敗（例如 15:30 時融資餘額尚未於 19:00 公布、CNN 恐懼貪婪／MoneyDJ 暫時無法連線、或國安基金無新消息），維持程式預設的 `⚠️` 與中性計分，**絕不自行推算或編造任何未取得的數字**。
4. **首頁結構與圖表**：`index.html` 為簡潔的三欄 Top-Down 入口頁（0050、每日美股盤後分析報告、雙市場 20 年投資策略回測實驗報告），點進各卡片後才會展開完整圖表（0050 共 5 張同步縮放圖表均疊加白色 0050 股價）與明細。
5. **回測重跑頻率**：`backtest.py` / `backtest_20y.py` / `src/tw0050/backtest_0050_20y.py` 不需每天重跑，僅在調整選股與低點評分權重或每季更新時再重新執行即可。
6. **依賴檢查**：CNN Fear & Greed API 須搭配 `curl_cffi` 模擬 Chrome TLS 指紋，請確保虛擬環境已安裝 `requirements.txt`（含 `curl_cffi`）。
7. **盤中逐筆大戶／散戶買賣力（`FUGLE_API_KEY`）**：若要於 `11:30` 盤中自動統計逐筆大戶（≥10 張）／散戶（≤5 張）買賣超、全盤外盤比與即時零股，請於執行環境或本機 `.env` 設定 `FUGLE_API_KEY`（**嚴禁將真實 Key 寫入任何追蹤檔案或 Git commit**）。

---

## 5. 直接貼給 Muse AI 的切換提示詞

> 已將最新版程式碼更新至 GitHub `bgp9352081/us-stock-daily`（`main` 分支）。請於下次排程開始前先執行以下初始化同步，並自此改以 Repo 內程式碼為唯一執行版本：
>
> 1. 進入 repo 目錄執行 `git pull --rebase origin main`，確認安裝完整依賴：`pip install -r requirements.txt`（確保包含 `curl_cffi`）。
> 2. 以 `github call-read-tool --name list_commits` 取得遠端 `main` 最新 `sha`，更新 `pages.muse-github-snapshot-sync.json` 的最新一筆 `commit_sha`，以免觸發防覆蓋保護中止。
> 3. 之後所有每日排程（美股 05:30、台股 0050 盤前 08:15／盤中 11:30／收盤 15:30）一律依 `MUSE_AI_GUIDE.md` 第 1～4 節指令執行 `src/` 腳本並 `--push`（0050 收盤會自動納入 CNN 恐懼貪婪、MoneyDJ 散戶指標與 `data/0050_sentiment.json` / `0050_chart.json` 更新，並保持 `index.html` 三大入口卡片總覽）。

