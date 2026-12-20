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


---

## 2026-12-19 — Milestone 3（M3）：聊天式交易日誌、績效分析與個人化診斷

### 1. M2 Checkpoint 保存
- 完成 M2 使用者實測驗收紀錄補充後，建立 Checkpoint Commit `d6d5b49`（`M2：完成 Web UI、多輪對話與交易紀錄管理`）與本機 Tag `v0.4.0-m2`。

### 2. M3 完成項目
- **資料庫 Migration 4（`app/database.py`）**：新增 `trade_journals`、`journal_trade_links`（多對多關聯與 `ON DELETE CASCADE`）及 `journal_drafts`（Session 綁定之草稿生命週期）。保留 `raw_text` 原文，並以 `'yes'` / `'no'` / `'unknown'` 嚴格區分規則遵守狀態。
- **日誌與分析服務層（`app/services/journal_service.py`、`app/services/analytics_service.py`）**：
  - 實作草稿產生、跨 Session 隔離檢查（`403`）、冪等確認（防止重複建檔）、原子性多交易關聯驗證。
  - 實作客觀績效指標（勝率、總淨損益、總獲利/虧損、平均獲利/虧損、Expectancy、Profit Factor、依 `(exit_time, id)` 排序之最大回撤、最大連勝/連敗）、多空/商品/進場小時/自訂時段分組，嚴禁 `NaN`/`Infinity`。
  - 實作主觀行為分析：規則遵守比較（排除 `unknown` 與衝突分類交易、單筆交易不重複計算）、常見錯誤統計、連續虧損後行為追蹤及樣本充足度警告。
- **Agent Tools 與單位幻覺修正（`app/tools/`、`app/agent.py`）**：
  - 新增 `search_candidate_trades`、`prepare_trade_journal`（透過受信任後端 `_context` 取得 `session_id`）、`query_trade_journals`、`analyze_trade_performance`、`analyze_journal_behavior`、`diagnose_trading_issues`。
  - 強化 `SYSTEM_PROMPT` 與工具 `unit_note`，要求 `net_pnl` 等數值直接呈現原始數字，不擅自加上「美元」或「點」。
- **Web API 與三欄式 UI（`app/web/`、`app/static/`）**：
  - 新增草稿確認/修改/取消卡片（含候選交易勾選）、正式開放「交易日誌」頁面（CRUD/篩選/刪除確認），以及交易紀錄頁面之客觀績效摘要列。

### 3. M3 測試與驗證結果
- **自動化測試（`test_m1_core.py` + `test_m2_web.py` + `test_m3_journal_analytics.py`）**：
  - 本機執行：**25/25 通過**（`1.181s`）。
  - Podman 容器內執行（`tradelab:v0.4.0-m3`）：**25/25 通過**（`0.288s`）。
- **12 題真實 Qwen3 8B Benchmark 回歸測試（`tests/results/v0.4.0-m3.json`）**：
  - Podman 容器內執行：**12/12 通過（100%）**，且所有 `net_pnl` 回答（T06, T08~T11）皆未自行加上「美元」或「點」單位。
- **真實瀏覽器與 Qwen3 8B 整合測試（`http://127.0.0.1:18080`，獨立容器 `tradelab-m3-test` 與合成 DB `m3_integration_test.db`）**：
  - 驗證 CSV 匯入 8 筆交易與績效摘要列（勝率 `62.5%`、總淨損益 `283`、Expectancy `35.38`、PF `5.04`、最大回撤 `70`、最大連勝/敗 `3/2`）。
  - 驗證聊天產生單筆與每日日誌草稿、候選交易關聯（`#3 MNQ -50`）、確認儲存（`#1`、`#2`）及交易日誌頁面顯示。
  - 驗證個人化診斷：同 Session 追問因模型帶入過度窄化條件回傳 0 筆並誠實告知；新 Session 呼叫 `diagnose_trading_issues({})` 正確引用樣本不足警告（`< 10`）與非因果聲明（註：實測觀察到 `qwen3:8b` 在某段摘要表格中誤將 `09:00-09:59` 時段指標抄成整體績效，已列為小模型文字摘要限制）。
  - 驗證停止並重啟容器後，`trades: 8`、`journals: 2`、`links: [(2, []), (1, [3])]` 完整持久化。


---

## 2026-12-20 — M3 品質修正與聊天體驗改善（v0.4.1-m3）

### 1. 問題根因與修正項目
- **個人化診斷數值與範圍錯誤**：
  - **根因**：後端 `analytics_service.py` 計算正確（`total=2`, `avg_win=71.5`, `expectancy=71.5`, `linked_trades_count=0`），但因舊版工具回傳巢狀 JSON 過深且重複，導致 `qwen3:8b` 混用 `total_net_pnl`、`followed_rules_counts.no` 與單一商品範圍。
  - **修正**：於 `build_diagnosis_context()` 新增明確的 `scope_label`、`can_compare_rule_compliance` 與 Python 程式產生的 `verified_summary_markdown` 表格，並於 `app/agent.py` 確保診斷回答自動前置該驗證表格且強化分析語氣規則。
- **日誌擷取與完整欄位編輯**：
  - **根因**：`prepare_trade_journal` 原由 LLM 傳入 `raw_text` 導致原文被改寫，且指令與事實混用。
  - **修正**：由受信任後端 `_context` 傳入 `raw_user_input` 強制完整保留使用者原話，強化區分操作指令與交易事實，並於草稿卡片新增可折疊進階欄位（`summary`、`entry_reason`、`exit_reason`、`reflection`）。
- **P0 即時聊天與真實 SSE 狀態串流**：
  - 新增 `POST /api/sessions/{session_id}/chat/stream` 與 `progress_callback`，前端送出後立即顯示使用者訊息、清空輸入框、顯示思考動畫與真實後端狀態文字，並具備 Session 切換隔離保護。
- **P1 Markdown 排版與 AI 回覆工具列**：
  - 升級本地安全 Markdown 渲染器（支援標題、表格水平捲動、列表、分隔線、程式碼區塊與 XSS 防護）。
  - 新增 Migration 5（`message_feedback`）與回覆工具列（複製、讚/倒讚、安全重新生成、匯出 MD/TXT、原生朗讀）。

### 2. 測試與驗證結果
- **自動化單元與回歸測試**：本機 **26/26 通過**（`1.884s`），Podman `tradelab:v0.4.1-m3` 容器內 **26/26 通過**（`0.576s`）。
- **12 題真實 Qwen3 8B Benchmark（`tests/results/v0.4.1-m3.json`）**：**12/12 通過（100%）**，無單位幻覺。
- **真實瀏覽器與 Qwen3 8B 實測（`http://127.0.0.1:18081`，2 筆交易 + 1 篇未關聯日誌）**：
  - 日誌擷取實測：`strategy_name="FVG 回踩"`、`mistakes=["提前進場"]`、`followed_rules="no"`、`exit_reason=""`、`raw_text` 完整保留原文。
  - 診斷驗證表格正確顯示 `總交易筆數=2`、`總淨損益=143.0`、`平均獲利=71.5`、`期望值=71.5`、`能否比較規則遵守績效=否`；工具列「讚」持久化與重啟容器資料保留（`trades: 2, journals: 1, feedbacks: [{8: 'up'}, {}]`）皆通過。
  - **尚未完全消除之小模型限制（列為 M7 必須重新檢查項目，詳見 [`docs/M7_INTEGRATION_CHECKLIST.md`](./M7_INTEGRATION_CHECKLIST.md)）**：
    1. 後端驗證統計表格正確，但 LLM 自由文字仍可能混用整體與分組統計。
    2. 曾將 FVG 錯誤解釋為 False Breakout（正確名稱為 Fair Value Gap）。
    3. 曾將未關聯客觀交易的策略日誌錯誤歸因為獲利交易。
    4. 無虧損樣本時仍可能推論風險控制缺失。
    5. 回答過度冗長，重複輸出統計資料與空泛建議。
    6. 同 Session 多輪工具呼叫可能觸發最大步數限制（5 步）。


---

## 2026-12-20 — Milestone 4（M4）：策略知識庫與交易研究 Dashboard（v0.4.0-m4）

### 1. M3 最終封存
- 建立 [`docs/M7_INTEGRATION_CHECKLIST.md`](./M7_INTEGRATION_CHECKLIST.md) 記錄 6 項真實 Qwen3 8B 個人化診斷待檢項目。
- 建立 M3 Checkpoint Commit `e714489` 與本機 Tag `v0.4.1-m3`。

### 2. M4 完成項目
- **資料庫 Migration 6（`app/database.py`）**：新增 `strategy_notes`（支援 `strategy`/`idea`/`hypothesis`/`finding`、5 種研究狀態 `draft`/`pending_validation`/`researching`/`completed`/`archived`、完整規則/假設/結果/限制欄位與 M5 預留欄位 `backtest_ref_id`）及 `strategy_drafts`。
- **Service 與 Dashboard 彙總（`app/services/strategy_service.py`、`app/services/analytics_service.py`）**：
  - 實作策略草稿確認/取消、CRUD、關鍵字與多條件查詢。
  - 實作 `get_dashboard_data()`，複用既有統計函式產生 KPI、累積損益/回撤曲線、分組比較、行為摘要與策略研究摘要（未關聯交易之日誌不納入客觀績效歸因）。
- **Agent Tools（`app/tools/strategy_tools.py`）**：新增 `prepare_strategy_note`、`query_strategy_notes`、`get_strategy_note_detail`、`prepare_strategy_update`，並於實測後精簡 `query_strategy_notes` 參數避免小模型過度過濾 `note_type`/`status`。
- **Web API 與前端（`app/web/`、`app/static/`）**：開放「總覽 Dashboard」（5 張純本地 SVG 圖表，零外部 CDN）與「策略研究」頁面，並於聊天區支援策略草稿確認卡片。

### 3. M4 測試與驗證結果
- **自動化測試（`test_m1_core.py` ~ `test_m4_strategy_dashboard.py`）**：
  - 本機：**30/30 通過**（`2.010s`）；Podman `tradelab:v0.4.0-m4`：**30/30 通過**（`0.957s`）。
- **12 題真實 Qwen3 8B Benchmark（`tests/results/v0.4.0-m4.json`）**：**12/12 通過（100%）**。
- **真實瀏覽器整合測試（`http://127.0.0.1:18082`，合成 DB `m4_integration_test.db`）**：
  - 驗證 CSV 匯入 8 筆、自然語言建立 FVG 假設草稿（未確認前策略頁 `0 筆`）、確認儲存後顯示 `1 筆`、查詢不存在的「RSI 背離」誠實回報無資料、Dashboard KPI 與 5 張本地 SVG 圖表渲染正確，以及容器重啟後 `trades: 8, strategies: 1` 完整持久化。
  - 針對首次瀏覽器實測發現的「查詢 FVG 研究想法時模型誤加 `note_type='idea'` 過濾導致漏查 `hypothesis`」問題，已於 `strategy_tools.py` 精簡查詢工具參數並於重建後的 `tradelab:v0.4.0-m4` 實測真實 `qwen3:8b` 驗證通過（正確以 `{'keyword': 'FVG'}` 查得該筆待驗證研究假設）。


---

## 2026-12-20 — Milestone 5（M5）：歷史行情管理、FVG 型態研究與策略回測（v0.4.0-m5）

### 1. M4 Checkpoint 保存
- 建立 M4 Checkpoint Commit `22b93e2`（`M4：完成策略知識庫與交易研究 Dashboard（v0.4.0-m4）`）與本機 Tag `v0.4.0-m4`。

### 2. M5 完成項目
- **資料庫 Migration 7（`app/database.py`）**：新增 `ohlcv_datasets`、`ohlcv_bars`、`backtest_runs`、`backtest_trades`（與真實 `trades` 表完全隔離）。
- **四大獨立核心模組**：
  - `app/services/ohlcv_service.py`：支援 `1m`~`1d` CSV 預覽、驗證、批次匯入、重複時間戳防護與時間缺口提示。
  - `app/services/pattern_detector.py`：`BasePatternDetector` 抽象介面與 `FVGPatternDetector`（嚴格 3 根已收盤 K 線定義、禁止前視偏差、截尾樣本與參考 MFE/MAE）。
  - `app/services/fvg_research_service.py`：獨立統計研究引擎（總數、多空/大小分布、觸及率、50%/完全回補率、截尾排除）。
  - `app/services/backtest_engine.py`：可設定規則回測引擎（限價回踩 `near`/`mid_50`/`far` 與下一根開盤進場、掛單效期、外緣停損 + 緩衝 Tick、R 倍數停利、跳空、同根 K 線停損停利保守規則與歧義計數、Tick 對齊、成本滑價、缺失規格不換算貨幣損益、CSV 匯出與策略關聯）。
- **Agent Tools（`app/tools/market_tools.py`）與 Web UI（`app/static/`）**：新增 `list_ohlcv_datasets`、`run_fvg_research`、`run_fvg_backtest`、`query_backtest_runs`；開放「回測實驗室」三頁籤（含本地 SVG K 線圖 + FVG 區間標記）。

### 3. M5 測試與驗證結果
- **自動化單元與手算 Ground Truth 測試**：本機 **35/35 通過**（`2.993s`），Podman `tradelab:v0.4.0-m5` 容器內 **35/35 通過**（`1.095s`）。
- **12 題真實 Qwen3 8B Benchmark（`tests/results/v0.4.0-m5-r3.json`）**：
  - 修補唯讀資料庫查詢後已無 `OperationalError`，但觀察到工具總數擴增至 16 個導致 `qwen3:8b` 工具選擇準確率退步（T01~T03 僅傳部分或缺失參數提示、T04 填入 `wins=20`、T08/T09 誤選 `get_strategy_note_detail`、T05~T07 與 T10~T11 取得正確數據），已誠實記錄並列入 `M7_INTEGRATION_CHECKLIST.md`。
- **真實瀏覽器整合測試（`http://127.0.0.1:18083`，合成 DB `m5_integration_test.db`）**：
  - Web UI 全數通過：匯入 24 根 MNQ 15m 合成資料、FVG 研究（9 筆 FVG、2 筆截尾、SVG K 線圖）、FVG 回測（6 筆交易、勝率 33.33%、淨損益 37、Expectancy 6.17、PF 2.61、歧義 4 筆）、重啟容器後 `datasets: 1, bars: 24, backtest_runs: 1` 完整持久化。
  - 聊天實測：`ES 15m` 缺資料誠實回報通過；無指定商品回測正確呼叫 `run_fvg_backtest` 但模型猜測 `TWNK`；FVG 研究提問觸發 `run_fvg_research` 後重複呼叫 `query_backtest_runs` 觸發 5 步上限。


---

## 2026-12-20 — Milestone 6（M6）：市場行情監控、FVG 型態通知與 Telegram 整合（v0.4.0-m6）

### 1. M5 Checkpoint 保存
- 建立 M5 Checkpoint Commit `edc716c`（`M5：完成歷史行情管理、FVG 型態研究與策略回測（v0.4.0-m5）`）與本機 Tag `v0.4.0-m5`。

### 2. M6 完成項目
- **資料庫 Migration 8（`app/database.py`）**：新增 `alert_rules`、`alert_history`（含唯一鍵 `event_key` 防重複通知）與 `alert_rule_drafts`。
- **可替換行情來源（`app/services/market_feeds.py`）**：
  - `MarketDataFeed` 抽象介面與 `FeedResult`（標記 `is_replay`、`is_synthetic`、`delay_info`、`excluded_unclosed_bar`）。
  - `ReplayFeed`：依 `replay_cursor` 逐步回放已匯入 OHLCV。
  - `PollingCsvFeed`：輪詢本地行情 CSV，排除尾端未確認收盤 K 線。
  - `YahooFinanceFeed`：串接公開 Yahoo Finance chart API（含延遲標記與未收盤 K 線排除），錯誤時降級記錄。
- **Telegram Bot 與背景監控（`app/services/telegram_service.py`、`app/services/monitor_service.py`）**：
  - 環境變數 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`（Token 全面遮罩不外洩）；未設定時自動降級為 `simulated`，請求逾時標記為 `delivery_unknown`（不盲目重送）。
  - `scan_rule_once()` 具單規則鎖與首次啟動基準時間（避免大量歷史 FVG 洗版），並以 `rule_id|feed_type|symbol|timeframe|formed_time|direction` 去重。
  - `MonitorWorker` 單例背景執行緒（支援 `TRADELAB_AUTO_START_MONITOR` 控制重啟自動恢復與錯誤指數退避）。
- **Agent Tools（`app/tools/monitor_tools.py`）與 Web UI（`app/static/`）**：
  - 新增 `query_monitor_rules_and_status`、`query_alert_history`、`prepare_alert_rule`（僅建立待確認草稿）。
  - 開放左側「市場監控」頁面，並於聊天區渲染「待確認市場監控規則草稿」卡片。

### 3. M6 測試與驗證結果
- **自動化單元與 API 測試（`test_m1_core.py` ~ `test_m6_monitor_alerts.py`）**：
  - 本機：**43/43 通過**（`4.006s`）；Podman `tradelab:v0.4.0-m6`：**43/43 通過**（`2.463s`）。
- **Yahoo Finance 容器內實際請求**：以 `NQ=F`、`15m` 實測取得 `345` 根已收盤 K 線（`status=ok`, `latest=2026-12-18 21:45:00`）。
- **12 題真實 Qwen3 8B Benchmark（`tests/results/v0.4.0-m6_qwen3_8b.json`）**：
  - 工具總數增至 19 個後，`qwen3:8b` 工具選擇退化加劇（T01~T04 未呼叫工具直接計算，T05~T07 誤稱無查詢工具，T08~T12 誤選 `query_backtest_runs`），已如實保留結果供 M7 統一實作意圖路由與工具子集選擇。
- **真實瀏覽器與容器重啟持久化實測（`http://127.0.0.1:18084`，合成 DB `m6_integration_test.db`）**：
  - 匯入 24 根合成 MNQ 15m 資料、手動測試通知回傳 `status=simulated`、建立回放規則並推進回放觸發 1 則 `歷史回放 / 本地模擬通知` FVG 通知。
  - 聊天輸入「幫我監控 MNQ 15 分 K 的多頭 FVG，成立後用 Telegram 通知我。」，`qwen3:8b` 正確呼叫 `prepare_alert_rule` 並渲染草稿確認卡片，確認後正式建立規則 #2；重啟容器後規則與通知歷史完整保留。
  - 實測發現：未提供真實 Telegram Token，因此真實 Telegram 送達尚待使用者填入環境變數後驗證；Yahoo Finance 若傳入 `MNQ`（未加 `=F`）回傳 `insufficient_bars`。


---

## 2026-12-20 — Milestone 7（M7）：最終整合修復、比較實驗與期末文件（v1.0.0-rc1）

### 1. M6 Checkpoint 保存
- 建立 M6 Checkpoint Commit `85ccdb7`（`M6：完成市場行情監控、FVG 型態通知與 Telegram 整合（v0.4.0-m6）`）與本機 Tag `v0.4.0-m6`。

### 2. P0 根因定位與核心修復
- **Agent 工具選擇退化（19 工具稀釋）**：實作 [`app/router.py`](../app/router.py)（10 類意圖分類、中英文/術語比對、多輪前文繼承、複合任務聯集與模糊澄清安全子集），並於 [`app/agent.py`](../app/agent.py) 精簡 System Prompt、固定 `temperature=0`、記錄路由決策至 Trace 並同步於前端 [`app/static/app.js`](../app/static/app.js)。
- **小模型參數與迴圈控制**：於 [`app/tools/registry.py`](../app/tools/registry.py) 正規化 `"<nil>"`/`"null"` 哨兵為 `None`；於 `execute_agent()` 攔截相同工具與參數之重複/失敗呼叫並強制收斂。
- **個人化診斷一致性與參數幻覺**：於 [`app/tools/analytics_tools.py`](../app/tools/analytics_tools.py) 傳遞 `_context.db_path` 並過濾模型自行帶入的未提及日期/商品；於 `app/agent.py` 強化 `_validate_and_sanitize_diagnosis_answer()`，偵測「無虧損推論風控缺失」、「無關聯歸因未遵守」、「Expectancy 寫成 `%` 或混用總淨損益」及「False Breakout」並切換確定性安全摘要。
- **FVG 研究截尾分母一致性**：於 [`app/services/fvg_research_service.py`](../app/services/fvg_research_service.py) 修正 `first_touch_rate`、`fill_50_rate` 與 `full_fill_rate` 統一排除 `is_censored` 樣本。

### 3. M7 測試與比較實驗結果
- **自動化測試（`test_m1_core.py` ~ `test_m7_integration.py`）**：本機 **49/49 通過**（`3.653s`），Podman `tradelab:v1.0.0-rc1` 容器內 **49/49 通過**（`2.596s`）。
- **12 題 Benchmark 對比**：由 M6 `3/12`（0% 必要工具調用）恢復至 **`12/12`（100%）**（[`tests/results/v1.0.0-rc1-r2_qwen3_8b.json`](../tests/results/v1.0.0-rc1-r2_qwen3_8b.json)）。
- **12 題泛化與複合測試**：**12/12（100%）**（[`tests/results/v1.0.0-rc1_generalization_qwen3_8b.json`](../tests/results/v1.0.0-rc1_generalization_qwen3_8b.json)）。
- **期末文件產出**：[`docs/TECHNICAL_REPORT.md`](./TECHNICAL_REPORT.md) 與 [`docs/FINAL_INTEGRATION_TEST_REPORT.md`](./FINAL_INTEGRATION_TEST_REPORT.md)。


---

## M7 RC2 集中缺陷修正與開發者回歸驗證（2026-12-20）

- **開發分支**：`feat/final-v1`
- **容器映像**：`localhost/tradelab:v1.0.0-rc2`（Image ID: `90ade9ac7a03`）
- **版本標記**：`APP_VERSION = "1.0.0-rc2"`（尚未發布正式 `v1.0.0`，等待外部 QA 盲測驗收）
- **已完成修正（Phase A–E）**：
  - **Phase A（Commit `78c3b47`）**：修復空白回答異常恢復（`empty_response_retry` + HTTP `502` 失敗回報）、意圖路由分離（策略/日誌/診斷/草稿操作）、防止無草稿虛假確認幻覺（`_apply_false_confirmation_guard`）、`ChatResponse`/`ChatTraceStep`/`SSE` 補齊 `routing` 與 `recovery_events`。
  - **Phase B（Commit `dd5e940`）**：`prepare_trade_journal` 補齊中文日期、FOMO/FVG 擷取、明確不關聯守衛與單一候選交易建議關聯；`prepare_strategy_note` 補齊 `timeframe` 參數支援；強化 `diagnosis` 工具路由與五段式區分提示。
  - **Phase C（Commit `81c3b30`）**：消除 `run_fvg_research` Markdown `None%` 顯示；回測引擎新增 `expired_order_count` 與 `skipped_zero_risk_count` 計數。
  - **Phase D & E（Commit `685f5af`）**：`alert_rules` 建立/更新/草稿確認時驗證 `ReplayFeed` 資料集與 `PollingCsvFeed` 路徑；前端 Trace Panel 顯示 `Recovery / Guardrail`、補充單位標示與回測/監控語意說明。
- **開發者驗證結果（2026-12-20）**：
  - 本機與 `localhost/tradelab:v1.0.0-rc2` 容器內單元測試：**57/57 通過**（`python -m unittest discover -s tests -p "test_*.py" -v`）。
  - 12 題真實 `qwen3:8b` Benchmark（[`tests/results/v1.0.0-rc2_qwen3_8b.json`](../tests/results/v1.0.0-rc2_qwen3_8b.json)）：**12/12 通過**。
  - 獨立容器（`127.0.0.1:18087`）真實 `qwen3:8b` 跨模組回歸測試：驗證 `A01`（3/3 通過）、`A09`（2/2 通過）、`A10/A11`（策略假設與 `timeframe` 確認通過）、`A14`（FVG 截尾研究通過）、`A17`（無草稿虛假確認攔截通過）、`A18–A20`、`D1`（無效 Replay dataset 拒絕 HTTP 400）、`D2`（停用規則手動掃描與去重）；並如實記錄 `qwen3:8b` 在 `A06`（偶發自填 `trade_ids=[123456]`）、`A12`（猜測 `note_type` 參數）、`A15`（猜測 `stop_loss`/`take_profit` 等參數）上的原生參數幻覺限制。


---

## M7 RC3 最後集中缺陷修正與開發者回歸驗證（2026-12-20）

- **開發分支**：`feat/final-v1`
- **容器映像**：`localhost/tradelab:v1.0.0-rc3`（Image ID: `f1fb9fc9cc6f`）
- **版本標記**：`APP_VERSION = "1.0.0-rc3"`
- **核心修正（Phase A–E）**：
  - **Phase A1/A2**：於 `app/tools/registry.py` 新增結構化 `ToolParameterValidationError`（區分 `unknown_parameter`、`missing_required`、`type_error`、`invalid_enum`、`invalid_id`），並於 `app/agent.py` 建立每工具最多 2 次之參數修正恢復機制（`tool_parameter_recovery`，保存原始/修正參數、錯誤與重試結果，寫入工具不重複建立）；於 `app/router.py` 收斂純查詢需求，排除草稿寫入工具。
  - **Phase B1/B2**：於 `app/tools/journal_tools.py` 攔截模型臆測之不存在 `trade_ids`（觸發可恢復參數錯誤引導查詢真實候選交易），同時維持「使用者明確提供無效 ID 時不偷偷替換」；於 `tests/test_rc3_fixes.py` 補齊 6 大獨立個人化診斷情境測試。
  - **Phase C1/C2**：於 `app/tools/strategy_tools.py` 為 `query_strategy_notes` 補齊 `note_type` 與 `status` 合法 Schema 及 `pass_context=True`；`prepare_strategy_note` 針對「尚未驗證」自動設為 `pending_validation`，確認儲存後仍維持待驗證。
  - **Phase D/E**：於 `app/tools/market_tools.py` 補齊 `run_fvg_backtest` 全部合法參數（`min_fvg_size`、`order_expiry_bars`、`stop_buffer_ticks`、`quantity`、`dataset_name`）與 `pass_context=True`；於 `run_fvg_research` 明確揭露全部偵測樣本數、觀察期限、已觀察事件數、截尾樣本數、分子/分母與排除條件（未改變既有回補率定義）。
- **開發者驗證結果（2026-12-20）**：
  - 單元測試（本機與 `localhost/tradelab:v1.0.0-rc3` 容器內）：**64 / 64 通過**。
  - 12 題真實 `qwen3:8b` Benchmark（[`tests/results/v1.0.0-rc3_qwen3_8b.json`](../tests/results/v1.0.0-rc3_qwen3_8b.json)）：**12 / 12 通過**。
  - 獨立容器（`127.0.0.1:18088`）真實 `qwen3:8b` 重複與變體驗證（Run ID: `rc3_dev_20261220_205428`）：`A06` **3/3**（含 2 次參數幻覺後自動恢復成功）、`A10` **3/3**、`A11`（`pending_validation` 維持通過）、`A12` **3/3**、`A15` **3/3**、`A09`/`A14`/`A17`/`Variant_NQ_Journal` 通過；草稿跨 Session 隔離（HTTP 403）、重複確認冪等性與容器重啟持久化全數通過；並如實記錄 `Variant_Backtest_Custom`（「做多頭 FVG 回測」）因 `_BACKTEST_RE` 未涵蓋該詞序而未路由回測工具的邊界限制。


---

## M7 RC4 最終集中缺陷修復與驗證（2026-12-20）

- **開發分支**：`feat/final-v1`
- **容器映像**：`localhost/tradelab:v1.0.0-rc4`（Image ID: `af27bafe6373`）
- **版本標記**：`APP_VERSION = "1.0.0-rc4"`
- **已完成修正**：
  - **P0-1 資料庫路徑與隔離**：為 `get_trade_statistics`（`app/tools/trade_tools.py`）與 `query_trade_journals`（`app/tools/journal_tools.py`）補齊 `pass_context=True` 與 `db_path` 綁定，並於工具回傳及 `routing_dict` 記錄安全 `db_source` 名稱，徹底解決明確傳入 `db_path` 卻退回預設庫之串庫問題。
  - **P0-2 自然語言回測路由與多輪繼承**：擴充 `app/router.py` `_BACKTEST_RE` 支援多樣化詞序（如「做多頭 FVG 回測」、「測試空頭 FVG 回踩策略」）且避免混入真實交易統計工具；於 `app/tools/market_tools.py` `run_fvg_backtest` 實作讀取同 Session 最近一次成功回測快照之多輪參數繼承，並擴充 `query_backtest_runs` 回傳完整比較明細。
  - **P0-3 個人化診斷事實一致性與 Fallback**：修正 `app/agent.py` `_build_safe_diagnosis_fallback` 讀取 `by_emotion` 鍵名並完整輸出遵守/未遵守規則分組績效、涵蓋率、未關聯交易不歸因聲明與樣本限制；於 `app/tools/analytics_tools.py` 新增 `timezone_offset_hours` 守衛防止模型自行猜測時區。
  - **P0-4 草稿確認否定語意**：修正 `app/router.py` `_DRAFT_NEGATION_RE` 排除「保留草稿不要確認」等否定語意誤判為 `draft_action`。
  - **P1-5 日誌反思與臺灣繁體中文**：於 `app/tools/journal_tools.py` 補齊 `reflection` 自動擷取、防止金額誤填為 `exit_reason`、一致化 `FOMO` 情緒標籤；於 `app/agent.py` 加入保護程式碼區塊之輕量簡轉繁轉換。
- **驗證結果（2026-12-20）**：
  - 本機與 `localhost/tradelab:v1.0.0-rc4` 容器內單元測試：**69 / 69 通過**（含 `tests/test_rc4_fixes.py` 雙庫並行隔離、多輪回測繼承等 5 項專項測試）。
  - 獨立 8 筆 `experiment_trades.csv` 資料庫 A3 Benchmark（[`tests/results/v1.0.0-rc4_qwen3_8b.json`](../tests/results/v1.0.0-rc4_qwen3_8b.json)）：**12 / 12 通過**（`db_source: a3_rc4_isolated.db`，T05–T11 全部正確反映 8 筆交易統計）。
  - 獨立容器（`127.0.0.1:18090`）真實 `qwen3:8b` `B01`–`B22` 與 2 項未使用過自然語言變體（`V01`、`V02`）全部通過，且重啟容器後資料持久化（日誌 3、策略 1、回測 3）完整保留。


---

## V1.0.0 正式發布封存（2026-12-20）

- **正式版本**：`v1.0.0`（基於 `rc4-final` 經外部 QA 核准發布）
- **正式映像**：`tradelab:v1.0.0`
- **已知問題與研究限制**：已於 `README.md` 與 `CHANGELOG.md` 完整揭露（8B 模型文字偏差、非預設回測參數比較摘要聚焦主要欄位、日誌 AI 整理須經人工確認、樣本數與因果限制、OHLCV 盤中路徑限制、公開行情延遲、真實 Telegram Bot 線上送達尚未驗證）。
