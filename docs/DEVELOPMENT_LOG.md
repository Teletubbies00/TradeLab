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
