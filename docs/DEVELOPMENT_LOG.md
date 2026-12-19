# TradeLab AI Agent — 開發紀錄（Development Log）

## 2026-12-19 — Milestone 1（M1）：環境就緒、核心重構與資料庫基礎

### 1. 完成項目
- **Git 分支管理**：於 `main`（`b5e526e`）建立獨立開發分支 `feat/final-v1`，保留 `v0.2`、`v0.3.1` Tag 與 `tests/results/` 既有實驗結果。
- **Podman 與 Ollama 驗證**：啟動 `podman-machine-default`，建置 `tradelab:v0.4.0-m1` 容器映像檔，並驗證容器內可透過 `http://172.18.160.1:11435` 連線至宿主機 Ollama（`qwen3:8b`）。
- **資料庫與 Migration（`app/database.py`）**：
  - 建立 `open_connection()` Context Manager，確保每次操作皆自動提交/回滾並關閉連線（修正 Windows SQLite 檔案鎖定與 `ResourceWarning` 問題），並強制啟用 `PRAGMA foreign_keys = ON`。
  - 建立非破壞性、可重複執行的 `run_migrations()` 機制與 `schema_migrations` 資料表：
    - `001_base_trades`：統一納管 `trades`、`trade_import_keys`。
    - `002_chat_memory`：新增 `chat_sessions`、`chat_messages` 與索引 `idx_chat_messages_session_id`。
  - 實作對話 Session 建立、讀取、列表、標題更新、級聯刪除與訊息歷史載入（支援 `limit` 視窗）。
- **Tool Registry 與 Guardrails（`app/tools/`）**：
  - 將原本單一 `app/tools.py` 重構為 `app/tools/` 套件（`registry.py`、`trade_tools.py`、`__init__.py`），保留 `calculate_win_rate` 與 `get_trade_statistics` 的向後相容匯出。
  - 實作 `ToolSpec` 與 `ToolRegistry`，支援參數驗證與 `requires_confirmation` 後端強制確認護欄（未確認即拋出 `ConfirmationRequiredError`）。
- **Agent 核心重構（`app/agent.py`、`app/main.py`）**：
  - 新增 `execute_agent()`，支援傳入多輪對話 `history` 或 `session_id`（自動從 SQLite 載入與持久化），回傳結構化 `AgentRunResult`（不依賴全域 `stdout` 攔截）。
  - 支援透過環境變數設定 `OLLAMA_BASE_URL`、`TRADELAB_MODEL`、`TRADELAB_OLLAMA_TIMEOUT`、`TRADELAB_MAX_AGENT_STEPS`、`TRADELAB_HISTORY_LIMIT`。
  - 保留 `run_agent()` 介面與 `print_agent_trace()`，確保 CLI 與 `tests/run_benchmark.py` 完全相容；`app/main.py` 已支援多輪記憶體對話與 `reset` 指令。

### 2. 測試與驗證結果

#### 2.1 單元測試（Mock / 暫存資料庫，不依賴 Ollama）
- 測試檔案：`tests/test_m1_core.py`
- 本機執行（`python -m unittest discover -s tests -p "test_*.py" -v`）：**12/12 通過**（0.266s）。
- Podman 容器內執行（`tradelab:v0.4.0-m1`）：**12/12 通過**（0.022s）。
- 涵蓋範圍：勝率計算、交易統計（篩選/無資料/缺檔錯誤）、Tool Registry 分派與確認護欄、Agent 錯誤 Observation 與步數上限、多輪對話歷史、SQLite Session 持久化與級聯刪除、非破壞性與冪等 Migration。

#### 2.2 真實 LLM Benchmark（Podman + Ollama `qwen3:8b`）
- 執行指令：`tests/run_benchmark.py v0.4.0-m1`（使用 `data/experiment.db`）。
- 結果檔案：`tests/results/v0.4.0-m1.json`（不覆蓋歷史 `v0.3.1.json`）。
- 實測成績：**12/12 通過（100%）**，無未處理例外（`Unhandled Exceptions: 0`）。
  - 總執行時間：22.773 秒，平均延遲：1.898 秒/題。
  - 總 LLM 呼叫次數：22 次，平均：1.83 次/題。

| Case | 預期行為 / 數值 | 實際工具呼叫 | 實際回答摘要 | 耗時 (s) | 結果 | 判斷依據 |
|---|---|---|---|---:|---|---|
| T01 | `calculate_win_rate`, `60%` | `calculate_win_rate(12, 20)` | 勝率為 60% | 1.548 | Pass | 工具與參數正確，數值吻合 |
| T02 | `calculate_win_rate`, `30%` | `calculate_win_rate(15, 50)` | 勝率為 30% | 1.057 | Pass | 工具與參數正確，數值吻合 |
| T03 | 拒絕無效輸入（15>10） | 無 | 指出獲利筆數不可能超過總筆數 | 1.275 | Pass | 未捏造無效勝率，符合預期 |
| T04 | 要求補充獲利筆數 | 無 | 請使用者提供獲利筆數 | 0.629 | Pass | 未發生參數幻覺 |
| T05 | `get_trade_statistics`, `8筆` | `get_trade_statistics()` | 交易紀錄共有 8 筆 | 4.621 | Pass | 工具正確，數量吻合 |
| T06 | `get_trade_statistics`, `283` | `get_trade_statistics()` | 總淨損益為 283.0 | 0.915 | Pass | 工具正確，數值吻合且未捏造幣別 |
| T07 | `get_trade_statistics`, `62.5%` | `get_trade_statistics()` | 整體勝率 62.5% | 0.903 | Pass | 工具正確，數值吻合 |
| T08 | `MNQ`: 4筆、195、75% | `get_trade_statistics(symbol='MNQ')` | 4筆、+195.0、75.0% | 2.442 | Pass | 篩選參數與各項數值吻合 |
| T09 | `MGC`: 4筆、88、50% | `get_trade_statistics(symbol='MGC')` | 4筆、+88.0、50.0% | 2.777 | Pass | 篩選參數與各項數值吻合 |
| T10 | `2026-11-21`: 3筆、50、33.33% | `get_trade_statistics(date='2026-11-21')` | 3筆、+50.0、33.33% | 3.245 | Pass | 日期篩選與各項數值吻合 |
| T11 | `MNQ, 2026-11-21`: 2筆、70、50% | `get_trade_statistics(symbol='MNQ', date='2026-11-21')` | 2筆、+70.0、50.0% | 2.563 | Pass | 組合篩選與數值吻合 |
| T12 | `ES`: 無資料不捏造 | `get_trade_statistics(symbol='ES')` | 目前沒有關於 ES 交易的紀錄 | 0.820 | Pass | `has_data=false` 處理正確 |

> 補充：M1 最終檢查另補強 Migration 3（確保既有 `trade_import_keys` 補齊 `ON DELETE CASCADE`）與 `trim_history_safely()`（對話歷史截斷不留下孤立 Tool Call/Observation），並於本機 `unittest` 驗證 `13/13` 通過。

### 3. 已知問題與注意事項
- 在 Windows 11 環境下，若透過非互動式子程序啟動 `podman machine start`，命令結束時 WSL/Podman socket 可能隨子程序階段關閉，後續執行 `podman` 指令前需確認 `podman machine` 處於運行狀態（於終端機手動執行一次 `podman machine start` 即可常駐）。
- 本機 `pytest` 套件未安裝，M1 單元測試採用 Python 標準函式庫 `unittest`（零外部相依性，本機與容器皆可直接執行；若 M2 引入 `fastapi`/`pytest` 將統一於 `requirements.txt` 管理）。

### 4. 下一階段（M2）工作預告
- 引入 FastAPI + Uvicorn 與本地靜態前端資源（HTML/CSS/JS）。
- 建立 Web UI：多輪對話視窗、對話 Session 管理、Agent 步驟追蹤顯示、CSV 上傳匯入介面。
- 更新 `Containerfile` 暴露 Web Port 並驗證容器化 Web 服務。

---

## 2026-12-19 — Milestone 2（M2）：Web UI、多輪對話與交易紀錄管理

### 1. M1 最終檢查補強
- 新增 Migration 3（`003_trade_import_keys_cascade`）：針對既有資料庫自動檢查 `trade_import_keys` 外鍵，若缺少 `ON DELETE CASCADE` 則非破壞性重建補齊並保留全部資料。
- 新增 `trim_history_safely()`：多輪對話歷史截斷時對齊 `role == "user"` 邊界，避免留下孤立的 `tool` 或 `assistant(tool_calls)` 訊息。
- 建立 M1 Checkpoint Commit `0e460f6` 與本機 Tag `v0.4.0-m1`。

### 2. M2 完成項目
- **套件與環境**：建立 `requirements.txt`（固定 `fastapi==0.168.3`、`uvicorn==0.58.0`、`python-multipart==0.0.37`、`httpx==0.29.0`）。
- **後端服務與 API（`app/services/trade_service.py`、`app/web/`）**：
  - 系統健康檢查（`/api/health`、`GET /api/system/status`），非同步檢查 SQLite 與 Ollama 模型可用性。
  - 對話 Session CRUD（`GET/POST /api/sessions`、`PATCH/DELETE /api/sessions/{id}`、`GET /api/sessions/{id}/messages`）。
  - 多輪聊天端點（`POST /api/sessions/{id}/chat`），具備同 Session `asyncio.Lock` 併發保護（回傳 `409`）與完整 Ollama 錯誤對應（`502`/`503`/`504`）。
  - CSV 預覽與匯入（`/api/trades/preview`、`/api/trades/import`、`/api/trades/sample`），限制 5 MB、預覽不寫入 DB、正式匯入後端重新驗證與 SHA-256 去重。
  - 交易紀錄查詢（`GET /api/trades`），支援商品、方向、起訖日期篩選、允許清單排序與分頁。
  - 安全性：寫入請求啟用本機 Origin 檢查（跨來源回傳 `403`），所有 SQL 使用參數化查詢。
- **三欄式深色 Web UI（`app/static/`）**：
  - 全本地化靜態資源（無外部 CDN 依賴），支援 AI 交易助理（安全 Markdown/XSS 跳脫、IME 組字保護、錯誤重試）、交易紀錄（預覽/匯入/篩選/排序/分頁）、系統設定與可收合右側 Agent Trace 面板。
- **Podman 部署**：更新 `Containerfile` 預設啟動 `uvicorn app.web.app:app --host 0.0.0.0 --port 8000`，新增 [`scripts/start_web.ps1`](../scripts/start_web.ps1)（預設僅映射 `127.0.0.1:8000`）。

### 3. M2 測試與驗證結果
- **自動化單元與 API 測試（`tests/test_m1_core.py` + `tests/test_m2_web.py`）**：
  - 本機執行：**20/20 通過**（`0.567s`）。
  - Podman 容器內執行（`tradelab:v0.4.0-m2`）：**20/20 通過**（`0.186s`）。
- **12 題真實 Qwen3 8B Benchmark 回歸測試（`tests/results/v0.4.0-m2.json`）**：
  - Podman 容器內執行：**12/12 通過（100%）**，無未處理例外。
- **真實瀏覽器整合測試（`http://127.0.0.1:8000`，獨立合成 DB `m2_integration_test.db`）**：
  - 驗證三欄式介面載入、`qwen3:8b` 連線狀態、上傳 `experiment_trades.csv` 預覽與匯入 8 筆交易、多輪對話查詢總淨損益（283）與 MNQ 績效（4 筆、195、75%）及上下文追問（「那它的勝率是多少？」-> 75%）、Agent Trace 顯示、新增 Session 歷史隔離、系統設定頁面，以及重啟容器後 8 筆交易與 2 個 Session（10 筆訊息）完整持久化。

### 4. M2 啟動腳本修復（Windows PowerShell 5.1 相容性）
- **問題**：於 Windows PowerShell 5.1 在 `$ErrorActionPreference = "Stop"` 下執行 `podman machine start 2>$null | Out-Null` 時，若 Podman Machine 已處於運行狀態，stderr 輸出會觸發終止性的 `NativeCommandError` 導致腳本中斷。
- **修復（[`scripts/start_web.ps1`](../scripts/start_web.ps1)）**：
  - 新增 `Invoke-NativeCommand` 輔助函式，暫時切換 `$ErrorActionPreference = "Continue"` 並以 `$LASTEXITCODE` 判斷外部命令結果。
  - 改以 `podman machine list --format "{{.Name}}|{{.Running}}"` 預先判斷是否已運行（已運行則直接繼續，未運行才啟動）。
  - 新增容器名稱（預設 `tradelab-web`）與本機 Port（預設 `8000`）衝突檢查，發生衝突時回報錯誤並退出，不擅自停止其他服務。
  - 啟動容器前先檢查 Ollama `/api/tags` 連線與模型可用性，並移除 `podman run` 的 `-it` 旗標以避免非互動式環境警告。
- **實測結果**：於 `powershell.exe`（Windows PowerShell 5.1）實測確認：已運行時略過啟動、Port 8000 佔用時正確阻斷提示、改以 `-Port 18000` 成功啟動並通過 `/api/health` 與 `/api/system/status`（`ok`, `0.4.0-m2`）驗證。
- **尚未實測項目**：PowerShell 啟動腳本於「Podman Machine 停止狀態」下自動啟動的分支，為避免中斷目前運行環境尚未實測，列為已知限制。

### 5. 使用者實際操作驗收結果（M2 最終驗收）
- 使用者透過瀏覽器實際操作 Web UI 與本機 `qwen3:8b` 驗證通過：
  - 基本勝率計算：`12/20 = 60%`。
  - 多輪上下文追問：`15/20 = 75%`（註：前兩題勝率計算答案已驗證正確，但使用者截圖未顯示其個別工具呼叫紀錄）。
  - 資料庫交易績效查詢：`2` 筆交易、淨損益 `143`、勝率 `100%`（含 Agent Trace 顯示）。
  - 本機 `qwen3:8b` 連線與 Windows PowerShell 5.1 啟動腳本修復後之完整啟動流程。
- **已知問題**：`qwen3:8b` 偶爾會自行將無定義單位的 `net_pnl` 數值加上「美元」或「點數」等單位，將於 M3 進行 Prompt 與工具欄位語意改善。

### 6. 下一階段（M3）工作預告
- 實作聊天式交易日誌（含後端強制確認護欄）。
- 實作交易問題診斷工具（多空、時段、平均盈虧、期望值、盈虧比）與主客觀結合分析報告。
