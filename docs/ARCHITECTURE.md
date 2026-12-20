# TradeLab AI Agent — 系統架構設計文件

> 版本：v0.4.0-m5（M5 OHLCV 行情、FVG 型態研究與策略回測階段）  
> 分支：`feat/final-v1`  

## 1. 整體架構概觀

TradeLab 採用單體式 Python 架構，於 Podman 容器內運行 FastAPI + Uvicorn Web 服務（同時保留 CLI 入口），並透過 HTTP API 連線至宿主機的本機 Ollama Server（`qwen3:8b`）。

```text
+---------------------------------------------------------------+
|                Host Machine (Windows 11)                      |
|  - Browser UI -> http://127.0.0.1:8000                        |
|  - Ollama Server (qwen3:8b) on 127.0.0.1:11434                |
|  - Persistent Volume: ./data -> /app/data                     |
+-------------------------------^-------------------------------+
                                | HTTP /api/chat
+-------------------------------+-------------------------------+
|          Podman Container (python:3.13-slim)                  |
|                                                               |
|  [Web & Static Layer: app/web/, app/static/]                  |
|   - FastAPI + Uvicorn (0.0.0.0:8000 -> 127.0.0.1:8000)        |
|   - 三欄式深色 UI（純 HTML/CSS/Vanilla JS，無外部 CDN）        |
|   - Origin Guardrail（拒絕非本機跨來源寫入請求）              |
|   - Per-Session asyncio.Lock（同 Session 併發保護 409）       |
|                                                               |
|  [Service Layer: app/services/]                                |
|   - trade_service.py: CSV 預覽/匯入/去重、參數化交易查詢        |
|   - journal_service.py: 日誌草稿/確認/CRUD、候選交易關聯        |
|   - analytics_service.py: 客觀績效指標、行為統計與診斷整合      |
|                                                               |
|  [Entrypoints]                                                |
|   - uvicorn app.web.app:app (Default Container CMD)           |
|   - app/main.py (CLI Multi-turn Loop)                         |
|   - tests/run_benchmark.py (v0.3.1 Backward Compatible)       |
|                                                               |
|  [Agent Core: app/agent.py]                                   |
|   - execute_agent(): Structured trace, multi-turn history     |
|   - trim_history_safely(): Turn-boundary safe truncation      |
|   - get_agent_config(): Env-driven model/URL/timeout/steps    |
|                                                               |
|  [Tool Registry: app/tools/]                                  |
|   - registry.py: ToolSpec, ToolRegistry, ConfirmationGuard    |
|   - trade_tools.py: calculate_win_rate, get_trade_statistics  |
|   - journal_tools.py: search_candidate_trades,                |
|                       prepare_trade_journal, query_trade_journals|
|   - analytics_tools.py: analyze_trade_performance,            |
|                         analyze_journal_behavior,             |
|                         diagnose_trading_issues               |
|                                                               |
|  [Persistence: app/database.py]                               |
|   - Non-destructive Schema Migrations (001, 002, 003, 004)    |
|   - Tables: trades, trade_import_keys,                        |
|             chat_sessions, chat_messages, schema_migrations,  |
|             trade_journals, journal_trade_links, journal_drafts|
|   - PRAGMA foreign_keys = ON, busy_timeout = 5000             |
+---------------------------------------------------------------+
```

## 2. 核心模組說明

### 2.1 Agent 核心（`app/agent.py`）
- **環境變數設定（`get_agent_config`）**：
  - `OLLAMA_BASE_URL`：Ollama API 位址（預設 `http://172.18.160.1:11435`）
  - `TRADELAB_MODEL`：模型名稱（預設 `qwen3:8b`）
  - `TRADELAB_OLLAMA_TIMEOUT`：API 請求逾時秒數（預設 `120`）
  - `TRADELAB_MAX_AGENT_STEPS`：單輪最大推理與工具呼叫步數（預設 `5`）
  - `TRADELAB_HISTORY_LIMIT`：載入多輪對話歷史訊息上限（預設 `20`）
- **結構化執行追蹤（無全域 `stdout` 攔截）**：
  - `execute_agent()` 於記憶體中建立 `AgentRunResult`、`AgentStepTrace` 與 `ToolCallTrace`，不依賴 `redirect_stdout`，可直接安全用於未來的多請求 Web API。
  - 若傳入 `session_id`，會自動從 SQLite 載入最近 `history_limit` 筆歷史訊息，並於該輪完成後將新訊息與執行追蹤（`trace_json`）寫回資料庫。
- **向後相容**：
  - `run_agent(user_input, ...)` 呼叫 `execute_agent()` 並透過 `print_agent_trace()` 輸出既定格式，確保 `tests/run_benchmark.py` 與 CLI 行為完全相容。

### 2.2 工具註冊表與安全護欄（`app/tools/`）
- **`ToolSpec` 與 `ToolRegistry`（`app/tools/registry.py`）**：
  - 統一管理每個工具的 JSON Schema、處理函式與 `requires_confirmation` 屬性。
  - 執行前自動驗證必要參數與未定義參數，避免無效參數直接傳入業務函式。
  - **後端強制確認機制**：當 `ToolSpec.requires_confirmation=True` 時，若 `execute(..., confirmed=False)` 呼叫該工具，會直接拋出 `ConfirmationRequiredError`，從程式碼層級阻斷 LLM 繞過使用者確認寫入資料。
- **既有工具（`app/tools/trade_tools.py`）**：
  - `calculate_win_rate(wins, total)`
  - `get_trade_statistics(symbol=None, date=None)`（使用 `get_connection(readonly=True)` 唯讀連線）

### 2.3 資料庫與 Migration（`app/database.py`）
- **Connection 管理**：`open_connection()` Context Manager 確保交易提交/回滾後必定關閉連線（避免 Windows 檔案鎖定與資源洩漏），並強制啟用 `PRAGMA foreign_keys = ON`。
- **非破壞性 Migration（`run_migrations`）**：
  - 透過 `schema_migrations` 資料表紀錄已執行的版本號，支援重複執行（Idempotent）。
  - **Migration 1 (`001_base_trades`)**：統一納管 `trades` 與 `trade_import_keys`（含 `ON DELETE CASCADE`）。
  - **Migration 2 (`002_chat_memory`)**：建立 `chat_sessions`、`chat_messages` 與索引 `idx_chat_messages_session_id`。

## 3. 資料庫 Schema（M1 階段）

| 資料表 | 用途 | 關鍵欄位與約束 |
|---|---|---|
| `schema_migrations` | 追蹤 Schema 版本 | `version` (PK), `name`, `applied_at` |
| `trades` | 客觀交易紀錄 | `id` (PK), `symbol`, `side` (`LONG`/`SHORT`), `entry_time`, `exit_time`, `quantity` (`>0`), `entry_price`, `exit_price`, `net_pnl`, `notes` |
| `trade_import_keys` | CSV 匯入去重指紋 | `fingerprint` (PK), `trade_id` (UNIQUE FK -> `trades.id` ON DELETE CASCADE) |
| `chat_sessions` | 對話 Session | `id` (PK), `title`, `created_at`, `updated_at` |
| `chat_messages` | 多輪對話與追蹤持久化 | `id` (PK), `session_id` (FK -> `chat_sessions.id` ON DELETE CASCADE), `role` (`system`/`user`/`assistant`/`tool`), `content`, `tool_calls_json`, `tool_name`, `trace_json`, `created_at` |


## 4. 技術選型補充：為何知識庫不使用外部向量資料庫與 RAG

TradeLab M4 的個人策略知識庫採用 **SQLite 結構化欄位 + 關鍵字 / 標籤檢索**（`query_strategy_notes`、`get_strategy_note_detail`），刻意不引入外部向量資料庫（如 Chroma/FAISS）或 Embedding 模型進行傳統 RAG，理由如下：
1. **資料結構高度明確**：個人策略與研究紀錄包含明確的商品（`symbol`）、策略名稱（`strategy_name`）、標籤（`tags`）與研究狀態（`status`），結構化查詢比語意相似度檢索更精確且可預期。
2. **個人研究筆記規模適中**：使用者個人筆記通常在數十至數百筆以內，SQLite `LIKE` 與標籤過濾即可在毫秒內完成，且不增加本機記憶體與容器體積負擔。
3. **降低錯誤與維持單純性**：無須額外維護 Embedding 模型與向量索引同步，符合課程對「簡單、穩定、容易容器部署」與不依賴複雜架構的原則。


---

## 5. M6 市場監控與 Telegram 整合架構

- **可替換行情來源（`MarketDataFeed`）**：統一回傳 `FeedResult`（含 `is_replay`、`is_synthetic`、`delay_info`、`excluded_unclosed_bar`），由 `ReplayFeed`、`PollingCsvFeed`、`YahooFinanceFeed` 共用 `FVGPatternDetector`（嚴格三根已收盤 K 線）。
- **背景監控與容器生命週期**：`MonitorWorker` 以單例 daemon thread 隨 FastAPI `lifespan` 啟動與安全結束（可透過 `TRADELAB_AUTO_START_MONITOR=false` 關閉自動啟動），依個別規則 `poll_interval_seconds` 與失敗指數退避排程檢查，並以 `threading.Lock` 防止同規則重入。
- **防重複通知與安全機制**：`alert_history.event_key`（`rule_id|feed_type|symbol|timeframe|formed_time|direction`）採 `UNIQUE` 約束並先寫入 `pending` 再派送，逾時標記 `delivery_unknown` 不盲目重送；`TELEGRAM_BOT_TOKEN` 於所有回傳與日誌全面遮罩。
