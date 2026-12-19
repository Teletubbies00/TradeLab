# TradeLab AI Agent — 系統架構設計文件

> 版本：v0.4.0-m1（M1 核心重構完成階段）  
> 分支：`feat/final-v1`  

## 1. 整體架構概觀

TradeLab 採用單體式 Python 架構，於 Podman 容器內運行核心邏輯（未來 M2 起掛載 FastAPI + Uvicorn Web 服務），並透過 HTTP API 連線至宿主機的本機 Ollama Server（`qwen3:8b`）。

```text
+---------------------------------------------------------------+
|                Host Machine (Windows 11)                      |
|  - Ollama Server (qwen3:8b) on 127.0.0.1:11434                |
|  - Portproxy -> http://172.18.160.1:11435                     |
|  - Persistent Volume: ./data -> /app/data                     |
+-------------------------------^-------------------------------+
                                | HTTP /api/chat
+-------------------------------+-------------------------------+
|          Podman Container (python:3.13-slim)                  |
|                                                               |
|  [Entrypoints]                                                |
|   - app/main.py (CLI Multi-turn Loop)                         |
|   - tests/run_benchmark.py (v0.3.1 Backward Compatible)       |
|   - (M2 Planned) app/web/ (FastAPI + Static HTML/JS)          |
|                                                               |
|  [Agent Core: app/agent.py]                                   |
|   - execute_agent(): Structured trace, multi-turn history     |
|   - get_agent_config(): Env-driven model/URL/timeout/steps    |
|   - run_agent(): CLI & Benchmark compatible wrapper           |
|                                                               |
|  [Tool Registry: app/tools/]                                  |
|   - registry.py: ToolSpec, ToolRegistry, ConfirmationGuard    |
|   - trade_tools.py: calculate_win_rate, get_trade_statistics  |
|                                                               |
|  [Persistence: app/database.py]                               |
|   - Non-destructive Schema Migrations (schema_migrations)     |
|   - Tables: trades, trade_import_keys,                        |
|             chat_sessions, chat_messages                      |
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
