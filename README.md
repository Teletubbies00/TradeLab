# TradeLab AI Agent v1.0.0

TradeLab 是個人化 AI 交易研究助理，使用本機 Ollama 與 Qwen3 8B 模型理解自然語言問題，透過 Tool Calling 自主選擇 Python 工具，結合 SQLite 持久化記憶、聊天式交易日誌、客觀績效分析與主客觀個人化診斷，協助交易者整理紀錄與發現行為模式。

本專案使用 Podman 容器執行，不依賴商業雲端 LLM API。

> **安全性提醒**：本系統定位為本機單人研究工具，預設僅綁定 `127.0.0.1:8000` 並啟用寫入請求本機 Origin 檢查，**請勿直接暴露至公開網路**。

## 目前功能（v1.0.0）

- **市場行情監控與通知整合（M6）**：支援可替換行情來源（`ReplayFeed`、`PollingCsvFeed`、`YahooFinanceFeed`）、背景單例 Worker、未收盤 K 線排除、事件去重持久化與 Telegram Bot / 本地模擬通知。
- **Agent 意圖路由與工具恢復（M7 / RC4）**：依任務動態提供工具子集與唯讀權限收斂、有限次數 Tool Call Recovery、資料庫路徑嚴格隔離、多輪回測參數快照繼承與個人化診斷一致性守衛。

- **OHLCV 歷史行情管理與回測實驗室**：支援 `1m`~`1d` CSV 匯入預覽/驗證/防重複/缺口偵測、可擴充市場型態偵測（Fair Value Gap 三根 K 線定義）、FVG 統計研究（觸及率/50%/完全回補率/截尾處理/參考 MFE-MAE）、本地 SVG K 線圖與 FVG 區間標記，以及無前視偏差之可設定規則回測引擎（獨立於真實交易紀錄）。
- **交易研究總覽 Dashboard**：直接由後端計算之績效指標卡、5 張本地化 SVG 圖表（累積淨損益、回撤、商品比較、多空方向、進場小時）、日誌行為摘要與策略研究摘要，無外部 CDN 依賴。
- **個人策略知識庫**：支援策略/研究想法/假設/發現之結構化保存、狀態管理（待整理、待驗證、研究中、已完成研究、暫停或封存）、關鍵字與標籤搜尋、聊天草稿確認與防捏造查詢。
- **三欄式深色 Web 工作空間**：FastAPI + Uvicorn + 本地化 HTML/CSS/Vanilla JS（無外部 CDN 依賴）。
- **多輪自然語言對話與記憶管理**：支援 SQLite 持久化對話 Session（新增、切換、重新命名、確認刪除）、即時顯示使用者訊息、思考中動畫與真實後端 SSE 進度串流。
- **AI 回覆工具列與安全 Markdown 排版**：支援複製、讚/倒讚持久化、安全重新生成（不重複建立草稿）、匯出 Markdown/純文字、原生語音朗讀，以及標題/表格/水平捲動/列表/程式碼區塊渲染。
- **聊天式交易日誌與寫入確認護欄**：完整保留使用者原始敘述、區分操作指令與交易事實、可折疊進階欄位編輯，並須經使用者確認後寫入資料庫。
- **交易日誌管理頁面**：支援單筆、每日與自由反思分類、完整保留原始文字、多筆交易關聯、篩選、編輯與刪除確認。
- **客觀交易績效與個人化 AI 診斷**：計算勝率、期望值、Profit Factor、最大回撤、連續勝敗及時段/方向分組，並結合日誌規則遵守比較與錯誤統計產出診斷（含樣本與因果限制說明）。
- **結構化 Agent Trace 面板**：可即時檢視每輪對話的 Agent Step、Tool Call、Arguments、Observation 與耗時，支援面板收合。
- **Web 交易紀錄管理**：CSV 上傳預覽驗證（不寫入 DB）、後端重驗與 SHA-256 去重匯入、商品/多空/日期篩選、排序與分頁。

## 系統需求與相依套件

- Windows 11 / PowerShell
- Podman（需啟動 `podman machine`）
- Python 3.13（容器映像檔為 `python:3.13-slim`）
- Ollama + `qwen3:8b`
- Python 套件（見 `requirements.txt`）：`fastapi==0.168.3`、`uvicorn==0.58.0`、`python-multipart==0.0.37`、`httpx==0.29.0`

## 環境變數

| 變數名稱 | 預設值 | 說明 |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://172.18.160.1:11435` | 容器連線至宿主機 Ollama 的位址（依實際環境調整） |
| `TRADELAB_MODEL` | `qwen3:8b` | 使用的本機 Ollama 模型名稱 |
| `TRADELAB_DB_PATH` | `data/tradelab.db` | SQLite 資料庫檔案路徑 |
| `TRADELAB_OLLAMA_TIMEOUT` | `120` | Ollama API 請求逾時秒數 |
| `TRADELAB_MAX_AGENT_STEPS` | `5` | 單輪 Agent 最大工具呼叫步數 |
| `TRADELAB_HISTORY_LIMIT` | `20` | 載入多輪對話歷史訊息上限 |

## 1. 準備 Ollama 與 Podman

```powershell
ollama pull qwen3:8b
podman machine start
```

確認容器可連線至本機 Ollama API（例如使用 `host.containers.internal:11434` 或 Windows portproxy 位址）：

```powershell
$OllamaUrl = "http://172.18.160.1:11435"
Invoke-RestMethod "$OllamaUrl/api/tags"
```

## 2. 建立 Podman Image

```powershell
podman build -t tradelab:v0.4.0-m5 -f Containerfile .
```

## 3. 啟動 Web UI（預設模式）

方式一：使用 PowerShell 啟動腳本（支援 Windows PowerShell 5.1，會自動檢查 Podman Machine 狀態、容器名稱與 Port 衝突及 Ollama 連線）：

```powershell
.\scripts\start_web.ps1 -OllamaUrl "http://172.18.160.1:11435"
```

若本機 Port 8000 已被其他服務佔用，可改用 `-Port` 與 `-ContainerName` 指定其他連接埠與容器名稱：

```powershell
.\scripts\start_web.ps1 -Port 8001 -ContainerName tradelab-web-2 -OllamaUrl "http://172.18.160.1:11435"
```

方式二：直接執行 Podman 指令：

```powershell
podman run --rm -it `
  -p 127.0.0.1:8000:8000 `
  -e "OLLAMA_BASE_URL=$OllamaUrl" `
  -e TRADELAB_DB_PATH=/app/data/tradelab.db `
  -v "${PWD}\data:/app/data:rw" `
  tradelab:v0.4.0-m5
```

啟動後於瀏覽器開啟：`http://127.0.0.1:8000`

### CLI 模式（向後相容）

```powershell
podman run --rm -it `
  -e "OLLAMA_BASE_URL=$OllamaUrl" `
  -e TRADELAB_DB_PATH=/app/data/experiment.db `
  -v "${PWD}\data:/app/data:ro" `
  tradelab:v0.4.0-m5 `
  python -m app.main
```

## 4. 執行測試與 Benchmark

### 單元與 API 自動化測試（Mock / 暫存資料庫）

```powershell
podman run --rm `
  -v "${PWD}\tests:/app/tests:ro" `
  -v "${PWD}\data:/app/data:ro" `
  tradelab:v0.4.0-m5 `
  python -m unittest discover -s tests -p "test_*.py" -v
```

預期輸出：`Ran 35 tests ... OK`

### 真實 Qwen3 8B 12 題 Benchmark 回歸測試

```powershell
podman run --rm `
  -e "OLLAMA_BASE_URL=$OllamaUrl" `
  -e TRADELAB_DB_PATH=/app/data/experiment.db `
  -v "${PWD}\tests:/app/tests:rw" `
  -v "${PWD}\data:/app/data:ro" `
  tradelab:v0.4.0-m5 `
  python -m tests.run_benchmark v0.4.0-m5-retest
```

## 5. 除錯方式

- **無法連線至 Podman socket**：確認已執行 `podman machine start`。
- **Web UI 顯示 Ollama 離線**：檢查本機 Ollama 是否運行，並確認 `OLLAMA_BASE_URL` 指向容器可存取的 IP/Port（Windows 常見為 `host.containers.internal:11434` 或 portproxy 位址）。
- **SQLite 權限或鎖定錯誤**：確認 `-v "${PWD}\data:/app/data:rw"` 為可寫掛載，且未同時用其他程式獨占鎖定資料庫。

## 技術文件

- [正式專案開發計畫](docs/FINAL_PROJECT_PLAN.md)
- [系統架構設計](docs/ARCHITECTURE.md)
- [Web API 規格](docs/API_SPEC.md)
- [開發紀錄與測試結果](docs/DEVELOPMENT_LOG.md)
- [Assignment 3 技術與實驗文件](docs/ASSIGNMENT3.md)


---

## 6. M6 市場監控與 Telegram Bot 設定說明（繁體中文）

### 1. 建置與啟動 M6 容器
```powershell
podman build -t tradelab:v0.4.0-m6 .
.\scripts\start_web.ps1 -Image tradelab:v0.4.0-m6
```
若需傳入 Telegram 設定，可先於 PowerShell 設定環境變數後再執行啟動腳本（勿將真實 Token 寫入 Git 或 `.env.example`）：
```powershell
$env:TELEGRAM_BOT_TOKEN="你的_Bot_Token"
$env:TELEGRAM_CHAT_ID="你的_Chat_ID"
.\scripts\start_web.ps1 -Image tradelab:v0.4.0-m6
```

### 2. 建立與取得 Telegram Bot Token 與 Chat ID
1. 在 Telegram 搜尋 **`@BotFather`**，發送 `/newbot` 並依指示設定機器人名稱與 username，取得 **`TELEGRAM_BOT_TOKEN`**（格式如 `123456789:AAH...`）。
2. 在 Telegram 搜尋你剛建立的 Bot，點選 **Start**（或傳送任意一則訊息給它，否則 Bot 無法主動發訊息給你）。
3. 在瀏覽器開啟 `https://api.telegram.org/bot<你的Token>/getUpdates`，於回傳 JSON 中找到 `"chat":{"id": 123456789}`，該數字即為 **`TELEGRAM_CHAT_ID`**。
4. 若未設定這兩個環境變數，TradeLab 會自動啟用**本地模擬通知（`simulated`）**，所有觸發的 FVG 通知仍會記錄於「市場監控 -> 通知歷史紀錄」，不會漏失測試驗證。

### 3. 行情來源與注意事項
- **歷史回放（`replay`）**：使用已匯入之 OHLCV 資料集逐步回放，適合離線驗證 FVG 偵測與通知格式。
- **CSV 輪詢（`polling_csv`）**：定期讀取指定 CSV 檔案並自動排除尾端未收盤 K 線。
- **Yahoo Finance（`yahoo_finance`）**：公開延遲行情，請輸入 Yahoo 代碼（例如那斯達克期貨 `NQ=F`、黃金期貨 `GC=F`）；預設僅檢查已收盤 K 線，通知僅代表型態成立，不構成交易建議。


---

## 7. TradeLab v1.0.0 正式版本啟動與測試指南

### 建置與啟動（PowerShell 5.1）
```powershell
podman build -t tradelab:v1.0.0 .
.\scripts\start_web.ps1 -Image tradelab:v1.0.0
```
啟動後請於本機瀏覽器開啟：`http://127.0.0.1:8000`（預設僅對 `127.0.0.1` 開放，請勿直接暴露於公開網路）。

### 測試指令
```powershell
# 本機完整單元與 API 測試（70 項）
python -m unittest discover -s tests -p "test_*.py" -v

# Podman 容器內完整測試（70 項）
podman run --rm `
  -v "${PWD}/tests:/app/tests:ro" `
  -v "${PWD}/data/experiment_trades.csv:/app/data/experiment_trades.csv:ro" `
  tradelab:v1.0.0 python -m unittest discover -s tests -p "test_*.py" -v
```

### 已知問題與研究限制
- **本機 8B 模型文字偏差**：`qwen3:8b` 自由文字偶爾會出現指標誤讀或過度推論；系統已透過後端確定性計算與一致性守衛（個人化診斷、回測比較）攔截並提供確定性表格，但仍建議以表格數據為準。
- **非預設回測參數比較摘要**：`compare_backtest_runs` 表格固定並列主要指標與參數差異列，若兩次回測修改了非主要展示欄位的細部參數，建議同時核對完整 `parameters` JSON。
- **日誌 AI 推論與人工確認**：聊天產生的日誌與策略草稿可能包含 AI 整理摘要，**所有正式寫入皆須經使用者確認**，不得將 AI 整理內容直接等同於使用者原話。
- **樣本數與統計推論限制**：少數交易或單次回測樣本僅供研究參考，不可推論因果關係或宣稱策略長期有效。
- **OHLCV 回測限制**：日內 K 線缺乏完整逐筆路徑，同根 K 線同時觸及停損停利時採保守規則並記錄歧義事件；回測結果完全獨立於真實交易紀錄。
- **公開行情延遲**：`YahooFinanceFeed` 提供之公開行情具延遲性且僅供研究監控參考，不可當作交易所即時報價。
- **真實 Telegram 送達未驗證**：因未於公開測試環境配置正式私人 Bot Token，Telegram 通知僅完成本地 `simulated` 與 Mock API 驗證，真實線上送達需由使用者自行填入 `TELEGRAM_BOT_TOKEN` 與 `TELEGRAM_CHAT_ID` 後手動測試。

### 期末文件索引
- [正式版本變更日誌（CHANGELOG）](CHANGELOG.md)
- [開發紀錄](docs/DEVELOPMENT_LOG.md)
- [系統架構設計](docs/ARCHITECTURE.md)
- [Web API 規格](docs/API_SPEC.md)
- [期末專案正式開發計畫](docs/FINAL_PROJECT_PLAN.md)
- [期末技術報告草稿（含技術選型表）](docs/TECHNICAL_REPORT.md)
- [期末正式整合測試與架構比較報告](docs/FINAL_INTEGRATION_TEST_REPORT.md)
