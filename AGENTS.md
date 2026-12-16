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
│   │   ├── render_html.py     # Top-Down 深色 HTML 報告（Chart.js 4＋共用 0050_chart.json）
│   │   ├── backfill_history.py# 回補近 10 年 0050 日收盤價（含 1拆4 分割還原）／加權指數
│   │   ├── backfill_finmind.py# ★免費推薦：用 FinMind v4 Open API 回補 10 年三大法人／融資／小台散戶多空比
│   │   ├── backfill_finlab.py # 選填：以 FinLab VIP 回補歷史籌碼與折溢價欄位
│   │   ├── backtest_0050_20y.py # 0050 20 年低點與散戶銀彈回測（MA乖離＋恐懼貪婪＋MoneyDJ邏輯）
│   │   └── publish_0050.py    # 推送 data/+reports/+README.md（dry-run 預設）
│   └── us_stock/              # 美股日報與回測
│       ├── daily_us_stock_report.py  # 每日日報（40 檔、★評分、曝險規則）
│       ├── daily_html.py      # 日報 HTML 模板
│       ├── backtest.py        # 5 年回測（Top7 多因子、200MA、VOO 機制）
│       ├── backtest_20y.py    # 20 年回測（SPY→VOO、QQQ→QQQM、SHY→SGOV 拼接）
│       ├── build_backtest_20y_report.py  # 20 年回測 HTML 報告
│       └── publish_pages.py   # 推送 pages/ 快照到 repo 根目錄（GitHub Pages）
├── data/
│   ├── 0050_history.csv       # 0050 歷史紀錄（30 欄固定表頭，已分割還原，見 §5）
│   ├── 0050_chart.json        # 共用 10 年圖表 JSON（供 HTML 長天期按需載入，大幅縮減網頁體積）
│   └── 0050_sentiment.json    # Sidecar 情緒指標 JSON（CNN Fear & Greed＋MoneyDJ ZBM 大盤散戶指標）
├── backtest_0050_20y_report.html # 0050 20 年長線低點與散戶策略回測互動報告
├── backtest_20y_report.html      # 美股 20 年多因子動能回測互動報告
├── reports/YYYY/MM/*.html     # 已發布的 0050 HTML 報告（勿手改）
├── tests/test_suite.py        # 標準庫單元測試與契約檢查（python3 -m unittest discover -s tests）
├── MUSE_AI_GUIDE.md           # 給 Muse AI 每日排程執行的操作手冊與提示詞範本
├── index.html                 # 簡潔三大卡片總覽 Hub 首頁（0050／美股日報／20年回測入口，勿手改）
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
| 抓取 | TWSE STOCK_DAY（0050 日線，13 個月算 240MA）、T86（0050 三大法人）、BFI82U（全市場三大法人，舊式端點／RWD）、MI_MARGN（大盤融資融券，當日約 19:00 後公布）、TWT53U（盤後零股）、FunSTX 籌碼表（維持率＋外資台指期淨空單）、HiStock 集保股權分散表（週）、Goodinfo 淨值／折溢價（extras 優先、程式自抓備援，鉅亨落後值已停用）、**Fugle MarketData 盤中逐筆**（`FUGLE_API_KEY` 選填，統計盤中大戶 ≥10 張／散戶 ≤5 張買賣力、外盤比、五檔失衡與即時零股）、**CNN Fear & Greed Index**（`curl_cffi` chrome TLS）、**MoneyDJ ZBM 大盤散戶指標**（買進／賣出／淨差＋近90日）、TWSE MIS 即時價（盤中）、yfinance（美股／^TWII，**0050 日線不用 yfinance**） |
| 補充 | worker（排程）先以 browser.search 抓新聞／國安基金／淨值，寫入 `state/extras_YYYY-MM-DD_<session>.json`，再以 `--extras` 傳入；無 extras 時用預設值（國安基金 none、消息面 mid） |
| 評分 | `scoring.py`：維度 1 散戶銀彈 40 分（零股 10／折溢價 8／融資 6／維持率 5／集保 5／**MoneyDJ 散戶淨差 6**）、維度 2 技術面 25 分（**強化均線乖離 14**／RSI 5／KD 3／量能 3）、維度 3 法人籌碼 15 分（外資 0050 6／外資全市場 3／投信 3／期貨空單 3）、維度 4 恐懼貪婪與國安消息 20 分（**CNN 恐懼貪婪 8**／國安基金 7／消息面 5）；燈號 80+ 🟢／65+ 🟡／45+ ⚪／25+ 🟠／否則 🔴 |
| 產出 | `outputs/YYYY-MM-DD_0X-<session>.{md,json,html}`；CSV upsert（固定 30 欄見 §5）；`data/0050_sentiment.json`；`data/0050_chart.json`（5 合 1 圖表均疊加白色 0050 股價）；`pages/0050_latest_embed.html`＋`pages/0050_latest.json` |
| 推送 | `publish_0050.py`：先推 `data/`（含 `0050_history.csv`、`0050_chart.json`、`0050_sentiment.json`）＋`reports/`＋`README.md`，再呼叫 `publish_pages.py --push` 推 `pages/`；兩步皆以共用同步紀錄 `pages.muse-github-snapshot-sync.json` 檢查遠端 head，不一致就中止、不強推 |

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
`TW0050_PAGES_DIR`、`TW0050_SYNC_RECORD`、`FUGLE_API_KEY`（選填，寫於未追蹤之 `.env`，啟用盤中逐筆大戶／散戶買賣力與盤中即時零股；若未設定則自動退回 TWSE MIS＋中性計分）。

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
- 單位：`price_0050` 元（已依 2025-06-18 的 1 拆 4 分割向後還原）；`change_pct`、`premium_discount_pct`、`bias_*`、`rsi_14` 為 %／點數；
  `twii` 點；`whale_net_lots`、`retail_net_lots`、`foreign_net_lots` 為**張數**（T86 股數 ÷ 1,000 四捨五入；`whale` 為三大法人合計張數）；
  `odd_lot_shares` 股；`margin_maint_ratio` %；`margin_balance_chg_bn`、`gov_bank_net_bn` 億元；
  `mtx_retail_ratio`、`tdcc_small_pct`、`tdcc_whale_pct` 為 %／百分點。
- 歷史回補：公開源（`backfill_history.py` ＋ 免費 `backfill_finmind.py`）可補齊近 10 年 0050 分割還原收盤價、加權指數、三大法人、全市場融資變化與小台散戶多空比（8.5+ 年）；集保與折溢價若需補齊歷史可選用 `backfill_finlab.py`（VIP）。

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

- **0050 淨值／折溢價**：Yahoo 台灣報價頁無法抓取；統一用 Goodinfo 當日淨值：worker 以 `extras` 帶入為主、程式自抓 Goodinfo 為備援，抓不到以中性計分；鉅亨網落後一日淨值已停用（2026-12-16 同日與 Goodinfo 差 6 分）；2026-12-11 收盤 extras 為 NAV 86.06／溢價 +0.10%。
- **大盤融資維持率**：FunSTX 籌碼表約落後 1 日；2026-12-11 19:50 仍只有 12-10 的 161.31%。
- **當日融資餘額變化**：證交所約 19:00 後才公布，15:30 收盤報告只能用前一日（12-10：大盤 +42.03 億元；0050 +3.74%）。
- **盤中大戶／散戶精確張數**：券商 App 內部資料，無公開來源；改以零股量／折溢價／小台散戶多空比／融資餘額交叉推估。
- **八大官股當日流向**：T+1 才有，收盤報告用前一交易日。
- **小台／微台散戶多空比**：期交所 T+1 公布；收盤報告用前一日（12-10：小台 -11.16%、微台 +34.71%，微台受法人空單扭曲、勿直接解讀）。
- **集保週資料**：每週更新，無上週對照時給中性分；2026-12-11 首次以 HiStock 抓到 1–5 張散戶比率 57.64%／千張大戶 22.44%。
- **BFI82U／Goodinfo NAV／FunSTX 是「最新值」端點**：跑過去日期時仍回傳最新資料，只有價格／技術面會回到指定日期（見下）。

### 已知問題（誠實紀錄）

- **已修復（2026-12-12 優化）**：
  - 美股日報 `daily_us_stock_report.py` 先對混入 `BTC-USD`/`ETH-USD` 週末 NaN 的 DataFrame 執行 `pct_change()` 導致週一報酬變 `NaN` 的 bug（改為逐檔先 `dropna()` 再算報酬，並接入 `^IRX` 動態無風險利率）。
  - 0050 歷史 CSV 未還原 2025-06-18（1 拆 4）分割導致 `-74.78%` 假斷崖（已以 `backfill_history.py --recalc-splits` 還原並修正均線／RSI）。
  - `run_0050.py` 盤中模式未接入 MIS 即時價與寫死空頭文案／`None` TypeError bug。
  - `render_html.py` 封存頁回首頁 `../../index.html` 404 錯誤、誤掃暫存 `outputs/`、與重複內嵌 10 年 294 KB JSON 問題（已抽離 `data/0050_chart.json` 並全面改版為 Top-Down 結論優先版面）。
  - `publish_pages.py` 洩漏 `0050_latest_embed.html` 到根目錄與 `publish_0050.py` 未清空 `publish_stage/` 問題。
- **程式版評分 44/100 vs 手動版 42/100（2026-12-11 收盤，同 🟠 區間）**：
  CSV 保留手動 42；程式重跑出 44（MA 與期貨子分 band 閾值差異，屬預期差異）。
- **build_context 日期過濾與 RWD BFI82U**：已修復並接上支援歷史日期之 TWSE RWD BFI82U 端點；但 Goodinfo NAV／HiStock 集保仍為最新值端點，跑過去日期若偵測日期晚於目標日會自動轉為中性分以防時間穿越。
- **yfinance 不可用於 0050 日線**（2026-12-11 實測 "possibly delisted"）；0050 日線一律走 TWSE STOCK_DAY。

### TODO

- [x] 修復美股週一 NaN、0050 分割還原、封存頁 404 與 HTML Top-Down 改版瘦身。
- [ ] 排程切換為 repo 版（`git pull --rebase` ＋ `src/tw0050/run_0050.py`），請依 `MUSE_AI_GUIDE.md` 執行。
- [ ] 若日後需補齊歷史集保週資料或折溢價，可考慮 FinMind Sponsor 或 FinLab VIP 執行回補。
- [ ] 統一程式版與手動版的 MA／期貨子分 band 閾值（44 vs 42）。
