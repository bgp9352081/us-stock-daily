# AGENTS.md — 0050 監控 ＋ 美股日報／回測（給其他 AI 看的說明書）

> Repo：`bgp9352081/us-stock-daily`（公開），main 分支，GitHub Pages 從根目錄發佈。
> 本檔與 `src/` 由 live 工作區（`~/workspace/tw0050/`、`~/workspace/us-stocks/`）
> 整理而來；live 檔案仍是排程實際執行的版本，改程式請先改這裡、測試通過後
> 再同步回 live 區（或等排程切換到 repo 版，見 §4）。

## 1. 專案總覽與目錄樹

```
.
├── AGENTS.md                  # 本檔
├── requirements.txt           # Python 3.12 直接依賴（yfinance/pandas/numpy/matplotlib）
├── .env.example               # 目前無需任何金鑰；選填變數見該檔
├── .gitignore                 # .env、*.key/*.pem、__pycache__、outputs/、state/、
│                              # publish_stage/、*.manifest、同步紀錄
├── src/
│   ├── tw0050/                # 0050 長線低點與散戶銀彈監控
│   │   ├── run_0050.py        # ★統一主入口（--session/--date/--extras/--dry-run）
│   │   ├── fetch_data.py      # 公開資料抓取（TWSE/期交所/集保/元大/鉅亨/yfinance）
│   │   ├── scoring.py         # 0–100 推薦指數；權重與門檻集中在檔頂常數區
│   │   ├── update_history.py  # data/0050_history.csv 讀寫與 upsert
│   │   ├── render_html.py     # 深色 HTML 報告（Chart.js 4）＋首頁內嵌片段
│   │   ├── backfill_history.py# 回補近 10 年 0050 日收盤價／加權指數（籌碼欄留空）
│   │   └── publish_0050.py    # 推送 data/+reports/+README.md（dry-run 預設）
│   └── us_stock/              # 美股日報與回測
│       ├── daily_us_stock_report.py  # 每日日報（40 檔、★評分、曝險規則）
│       ├── daily_html.py      # 日報 HTML 模板
│       ├── backtest.py        # 5 年回測（Top7 多因子、200MA、VOO 機制）
│       ├── backtest_20y.py    # 20 年回測（SPY→VOO、QQQ→QQQM、SHY→SGOV 拼接）
│       ├── build_backtest_20y_report.py  # 20 年回測 HTML 報告
│       └── publish_pages.py   # 推送 pages/ 快照到 repo 根目錄（GitHub Pages）
├── data/0050_history.csv      # 0050 歷史紀錄（30 欄固定表頭，見 §5）
├── reports/YYYY/MM/*.html     # 已發布的 0050 HTML 報告（勿手改）
├── index.html                 # Hub 首頁（已發布產出，勿手改）
├── README.md                  # 根目錄 README（0050 最新 30 筆表＋美股內容）
└── pages/                     # 本機 staging 目錄（未追蹤；publish_pages.py 用）
    ├── 0050_latest_embed.html # 最新 0050 報告全文片段（插 hub 頂部）
    └── 0050_latest.json       # 最新 0050 摘要卡片（無 embed 時的 fallback）
```

已發布產出（`index.html`、`data/`、`reports/`、`README.md`）絕對不要手改或刪除；
它們由腳本產生＋推送。`outputs/`、`state/`、`publish_stage/` 是本機工作目錄，已忽略。

## 2. 資料流（Data Flow）

### 0050（每天 3 份報告）

```
公開資料源 ──► fetch_data.py ──► build_context() ──► scoring.py ──► HTML/MD/CSV ──► 推送
                 (run_0050.py)      (0–100 分)      (render_html.py)   (publish_*.py)
```

| 步驟 | 內容 |
| --- | --- |
| 抓取 | TWSE STOCK_DAY（0050 日線，13 個月算 240MA）、T86（0050 三大法人）、BFI82U（全市場三大法人，舊式端點、回傳最新日為準）、MI_MARGN（大盤融資融券，當日約 19:00 後公布）、TWT53U（盤後零股）、FunSTX 籌碼表（維持率＋外資台指期淨空單）、HiStock 集保股權分散表（週）、鉅亨網淨值／折溢價、TWSE MIS 即時價（盤中）、yfinance（美股／^TWII，**0050 日線不用 yfinance**，2026-12-11 實測 yfinance 抓不到 0050.TW） |
| 補充 | worker（排程）先以 browser.search 抓新聞／國安基金／淨值，寫入 `state/extras_YYYY-MM-DD_<session>.json`，再以 `--extras` 傳入；無 extras 時用預設值（國安基金 active、消息面 mid） |
| 評分 | `scoring.py`：維度 1 散戶銀彈 40 分（零股 12／折溢價 10／融資 8／維持率 5／集保 5）、維度 2 技術面 25 分（均線乖離 12／RSI 6／KD 4／量能 3）、維度 3 法人籌碼 20 分（外資 0050 8／外資全市場 4／投信 4／期貨空單 4）、維度 4 國安基金＋消息面 15 分（9＋6）；燈號 80+ 🟢／65+ 🟡／45+ ⚪／25+ 🟠／否則 🔴 |
| 產出 | `outputs/YYYY-MM-DD_0X-<session>.{md,json,html}`；CSV upsert（見 §5）；`pages/0050_latest_embed.html`＋`pages/0050_latest.json` |
| 推送 | `publish_0050.py`：先推 `data/`＋`reports/`＋`README.md`（commit `feat(0050): YYYY-MM-DD [盤前\|盤中\|收盤] 指數 XX/100｜散戶銀彈：[充足\|消耗中\|枯竭]`），再呼叫 `publish_pages.py --push` 推 `pages/`；兩步皆以共用同步紀錄 `pages.muse-github-snapshot-sync.json` 檢查遠端 head，不一致就中止、不強推 |

### 美股日報（每天 1 份）

```
yfinance（40 檔行情＋基本面）──► daily_us_stock_report.py ──► outputs/daily_report_*.{json,md,html}
        ──► publish_pages.py：pages/ 快照（index.html＋最新日報＋backtest_20y_report.html
            ＋0050 embed）──► github push-files 到 repo 根目錄
```

回測：`backtest.py`（5 年）、`backtest_20y.py`（20 年，拼接見檔頭註解），
皆為月度再平衡、多因子 Top7、200MA 過濾、VOO 機制、單邊成本 0.1%。
**槓桿 ETF 嚴格排除**（AVGG、GGLL、MSFU、NVDL、SOXL、TSLL、TSMX）；
C 池衛星配置上限 15%。

## 3. 本機執行與測試指令

```bash
# 安裝依賴（Python 3.12）
pip install -r requirements.txt

# 0050：重跑 2026-12-11 收盤報告（只在本機產出，不推送、不動 repo 的 data/）
python src/tw0050/run_0050.py --session postmarket --date 2026-12-11 --dry-run \
    --extras ~/workspace/tw0050/state/extras_2026-12-11_close.json \
    --out-dir /tmp/verify_0050
# 產出在 /tmp/verify_0050：*.md、*.json、*.html、0050_history.csv（副本）、
# 0050_latest_embed.html、0050_latest.json、state/（tdcc 快照）

# 0050：單獨跑 HTML 產生器（需先有 CSV 列＋分析節次 JSON）
python src/tw0050/render_html.py --date 2026-12-11 --session postmarket \
    --sections state/sections_2026-12-11.json \
    --support "85.70（今日低點） / 80.00（整數關卡）" \
    --resist "91.10（前一日收盤） / 92.79（20MA）" \
    --core-line "..." --csv data/0050_history.csv --out-dir outputs/

# 0050 推送 dry-run（印出 staging＋推送指令，不推送）
python src/tw0050/publish_0050.py --date 2026-12-11 --session postmarket
# 美股 Pages 推送 dry-run（需先有 outputs/daily_report_*.html＋backtest_20y_report.html）
python src/us_stock/publish_pages.py [--push]

# 美股日報（會真的抓 yfinance、寫入 src/us_stock/outputs/；不加 --push 不推送）
python src/us_stock/daily_us_stock_report.py
# 回測（耗時較長，僅在需要時重跑；不需重跑完整回測來驗證整理）
python src/us_stock/backtest.py
python src/us_stock/backtest_20y.py
```

路徑一律以 repo 根目錄推導（`Path(__file__).resolve().parents[2]`）；
可用環境變數覆寫：`GITHUB_CLI`（預設 `which github`，找不到時 `/opt/hatch/bin/github`）、
`TW0050_PAGES_DIR`、`TW0050_SYNC_RECORD`。目前無需任何 API Key。

## 4. 排程設定說明

| 排程 | 時間（Asia/Taipei） | 觸發指令（目前：live 工作區版） |
| --- | --- | --- |
| 0050 盤前 | 週一至週五 08:15 | 抓新聞／寫 extras → `tw0050_report.py --session pre` → `publish_0050.py --push` |
| 0050 盤中 | 週一至週五 11:30 | 同上，`--session intra` |
| 0050 收盤 | 週一至週五 15:30 | 同上，`--session close` |
| 美股日報 | 週二至週六 05:30 | `daily_us_stock_report.py` → `publish_pages.py --push` |

**待切換（排程改版建議，尚未執行）：**排程先在 repo 目錄執行
`git pull --rebase origin main`，再執行 repo 內腳本，例如 0050 收盤：

```bash
cd ~/workspace/us-stock-daily && git pull --rebase origin main \
  && ~/workspace/tw0050/venv/bin/python src/tw0050/run_0050.py --session postmarket \
  && ~/workspace/tw0050/venv/bin/python src/tw0050/publish_0050.py --date $(date +%F) --session postmarket --push
```

`--session` 對應：`premarket`→內部 `pre`、`intraday`→`intra`、`postmarket`→`close`；
CSV `record_id` 與檔名使用 `premarket/intraday/postmarket`（見 §5）。
台股休市日不產報告、不推送。

## 5. 資料欄位契約（Schema）——不能任意破壞的介面

### `data/0050_history.csv`（UTF-8，固定 30 欄，絕對不能改名／改順序）

```
record_id,date,session,timestamp,price_0050,change_pct,twii,total_score,
score_retail,score_tech,score_chip,score_news,retail_cash_status,buy_signal,
whale_net_lots,retail_net_lots,odd_lot_shares,premium_discount_pct,
margin_maint_ratio,margin_balance_chg_bn,mtx_retail_ratio,tdcc_small_pct,
tdcc_whale_pct,foreign_net_lots,gov_bank_net_bn,bias_20ma,bias_60ma,
bias_240ma,rsi_14,nsf_status
```

- `record_id`：`YYYY-MM-DD_premarket`／`_intraday`／`_postmarket`，唯一鍵；同日同時段重跑覆寫該列，其餘附加、按日期排序。
- 數值欄位只放純數字（無 `%`、無單位）；文字欄位不可含半形逗號；抓不到留空，**絕不編造**。
- `retail_cash_status` 限定：`充足`／`消耗中`／`枯竭`。
- `nsf_status` 限定：`未進場`／`關注會議中`／`授權護盤中`。
- 單位：`price_0050` 元；`change_pct`、`premium_discount_pct`、`bias_*`、`rsi_14` 為 %／點數；
  `twii` 點；`whale_net_lots`、`retail_net_lots`、`foreign_net_lots` 為股數（`whale` 為三大法人合計股數）；
  `odd_lot_shares` 股；`margin_maint_ratio` %；`margin_balance_chg_bn`、`gov_bank_net_bn` 億元；
  `mtx_retail_ratio`、`tdcc_small_pct`、`tdcc_whale_pct` 為 %／百分點。
- 歷史回補：只回補近 10 年 0050 日收盤價／加權指數，籌碼欄位留空。

### `pages/0050_latest.json`（首頁摘要卡片）

```json
{"file": "reports/2026/12/2026-12-11_03-postmarket.html",
 "date": "2026-12-11", "session": "收盤", "price": 86.15, "chg_pct": -5.43,
 "score": 44, "verdict": "不建議買入（散戶子彈仍多、接刀風險高）",
 "ammo": "銀彈充足（瘋狂接刀中）", "summary": "核心操作一句話"}
```

- `session` 為中文時段名（盤前／盤中／收盤）；`score` 為程式版總分；
  `ammo` 為 `AMMO[retail_cash_status]` 的中文說明；`summary` 為 `core_line`。
- 產生器已寫入時 `publish_0050.py` 保留其內容，只在尚未對應本次報告時才以 CSV 列回填。

### 日報 JSON 摘要（`outputs/YYYY-MM-DD_0X-<session>.json`）

`{"date", "session": "pre"|"intra"|"close"（內部代碼）, "session_label": "盤前"|"盤中"|"收盤",
"gen_time", "price", "score", "stage", "band": [燈號, 結論, 建議],
"scores": {"dim1": [...det...], "dim2": [...], "dim3": [...], "dim4": [...],
"s1": 10, "s2": 19, "s3": 6, "s4": 9}, "file": "2026-12-11_03-postmarket.md"}`

## 6. 目前已知限制與待辦（Known Issues / TODO）

### 抓不到／會延遲的欄位（皆以 ⚠️ 標註，改以替代指標交叉推估，絕不編造）

- **0050 淨值／折溢價**：Yahoo 台灣報價頁無法抓取；現以鉅亨網淨值頁（內嵌 JSON，約落後 1 日）＋worker 提供的 Goodinfo 淨值（`extras`）為準；2026-12-11 收盤 extras 為 NAV 86.06／溢價 +0.10%。
- **大盤融資維持率**：FunSTX 籌碼表約落後 1 日；2026-12-11 19:50 仍只有 12-10 的 161.31%。
- **當日融資餘額變化**：證交所約 19:00 後才公布，15:30 收盤報告只能用前一日（12-10：大盤 +42.03 億元；0050 +3.74%）。
- **盤中大戶／散戶精確張數**：券商 App 內部資料，無公開來源；改以零股量／折溢價／小台散戶多空比／融資餘額交叉推估。
- **八大官股當日流向**：T+1 才有，收盤報告用前一交易日。
- **小台／微台散戶多空比**：期交所 T+1 公布；收盤報告用前一日（12-10：小台 -11.16%、微台 +34.71%，微台受法人空單扭曲、勿直接解讀）。
- **集保週資料**：每週更新，無上週對照時給中性分；2026-12-11 首次以 HiStock 抓到 1–5 張散戶比率 57.64%／千張大戶 22.44%。
- **BFI82U／鉅亨 NAV／FunSTX 是「最新值」端點**：跑過去日期時仍回傳最新資料，只有價格／技術面會回到指定日期（見下）。

### 已知問題（誠實紀錄）

- **程式版評分 44/100 vs 手動版 42/100（2026-12-11 收盤，同 🟠 區間）**：
  手動試算列 dim2 技術面 18／dim3 法人 5；程式版 dim2 19／dim3 6。
  差異在 MA 子分 band 閾值（程式用平均乖離 -10.20%→10/12，手動 -10.20%→9/12 左右）
  與期貨子分 band 閾值（外資空單減少 3,348 口，程式 4/4、手動 3/4）。
  CSV 保留手動 42；程式重跑一律出 44。**這是預期差異，不是重構 bug。**
  另：程式列 bias_240ma -7.24% vs 手動 -7.25%，0.01pp 四捨五入差異，無實質影響。
- **build_context 日期過濾 bug（已在本重構版修復；live 版仍未修）**：
  `fetch_stock_day_months()` 以月為單位回傳，含請求日之後的當月資料；
  live 版 `build_context()` 未過濾就直接算技術面，跑過去日期會誤用今天收盤價
  （2026-12-10 測試曾誤算為 86.15／53 分）。本重構版已在 `run_0050.py`
  加 `daily = {d: v for d, v in daily.items() if d <= date}`；驗證：重跑
  `--date 2026-12-10 --dry-run` 正確算出 91.10／50 分，同日 12-11 重跑仍為 86.15／44 分、
  MD 與修復前完全一致。live 版 `~/workspace/tw0050/tw0050_report.py` 需另外同步此一行修正。
  另：`record_id` 時段映射 bug（曾寫出 `2026-12-10_close` 錯誤列）已修，
  本次驗證 `--date 2026-12-10` 正確寫入 `2026-12-10_postmarket`。
- **Chart.js 範圍切換曾因 datasets 缺少 `_key` 不同步**（切範圍只換 labels、不換 data），已修；
  本次驗證：live 版與重構版 HTML 除 `gen_time` 外完全一致。
- **程式列的小台散戶多空比（mtx_retail_ratio）目前留空**：12-11 當日未公布、程式不沿用前一日；
  手動列曾填 12-10 的 -11.16%。如需沿用前一日值，需另改 `build_context()` 的期貨段落。
- **yfinance 不可用於 0050 日線**（2026-12-11 實測 "possibly delisted"）；0050 日線一律走 TWSE STOCK_DAY。
- **美股日報重跑會有即時資料漂移**：收盤價／評級不變（2026-12-11 重跑仍為 ★ AAPL、PFE，
  曝險 50%），但 Trailing/Forward P/E（yfinance 基本面即時更新）與 BTC/ETH（24 小時交易）
  會與 05:30 的 live 版有小差異；屬預期現象。

### TODO

- [ ] 排程切換為 repo 版（§4 的 `git pull --rebase`＋`src/tw0050/run_0050.py`），並同步日期過濾修正回 live 版。
- [ ] 2026-12-14（一）首批自動化報告（08:15／11:30／15:30）驗證：確認三時段 extras 流程與推送正常。
- [ ] 統一程式版與手動版的 MA／期貨子分 band 閾值（44 vs 42 差異的根因），由使用者決定採用哪一版。
- [ ] 評估小台散戶多空比沿用前一日值的規則（目前程式列留空）。
- [ ] `backtest.py`／`backtest_20y.py` 的 `daily_html.py` 依賴與輸出路徑改為 repo 相對路徑（目前複製為原樣，仍以自身目錄為基準）。
