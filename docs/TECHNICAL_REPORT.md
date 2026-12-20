# TradeLab AI Agent — 期末技術報告草稿（對應 8~15 頁技術報告架構）

> 版本：`v1.0.0-rc1`（分支 `feat/final-v1`）  
> 日期：2026-12-20  

---

## 第一章：系統總覽與核心定位

TradeLab 是一個以本機開放權重模型（`qwen3:8b` via Ollama）為核心的**個人化 AI 交易研究助理**，解決交易者五大核心痛點：
1. 交易紀錄整理繁瑣（支援 CSV SHA-256 去重匯入與 Web 檢視）。
2. 難以從歷史交易發現反覆行為問題（結合客觀績效與聊天式交易日誌進行診斷）。
3. 交易策略與研究想法容易遺失（個人策略知識庫 + 草稿確認機制）。
4. 策略缺乏系統化歷史驗證（OHLCV 行情匯入 + 無前視偏差 FVG 型態研究與回測引擎）。
5. 需持續盯盤才能發現特定型態（可替換行情介面 + 背景監控 Worker + Telegram / 模擬通知去重）。

系統嚴格遵守「數值由 Python/SQLite 確定性計算、寫入須經後端與使用者雙重確認、不得將相關性宣稱為因果、無真實交易下單」之核心原則。

---

## 第二章：系統架構與技術堆疊

- **單體式架構**：FastAPI + Uvicorn + SQLite（8 個冪等 Migration）+ 本地化 HTML/CSS/Vanilla JS + 本地 SVG 圖表（零外部 CDN）。
- **容器化部署**：Podman（`python:3.13-slim` 基底），容器內監聽 `0.0.0.0:8000`，宿主機僅映射 `127.0.0.1:8000`，`data/` 掛載持久化，僅 LLM Server（Ollama）位於宿主機。
- **Agent 核心流程**：
  1. `route_intent()`（[app/router.py](../app/router.py)）：依使用者輸入與最近對話工具歷史，分類至 10 類意圖（`basic_calc`、`trade_stats`、`diagnosis`、`journal`、`strategy`、`market_data`、`fvg_research`、`backtest`、`monitor`、`general_chat`/`uncertain_clarify`），動態篩選精簡工具子集並附帶當輪指引。
  2. `execute_agent()`（[app/agent.py](../app/agent.py)）：以 `temperature=0`、`think=False` 呼叫 Ollama，執行多步 ReAct 工具呼叫迴圈（上限 `max_steps=5`），並內建**重複與失敗呼叫攔截**（相同 `tool + canonical args` 不重複執行，連續重複則強制無工具收斂回答）。
  3. **確定性輸出護欄**：對 `diagnose_trading_issues` 前置後端產生的 `verified_summary_markdown`，並執行 `_validate_and_sanitize_diagnosis_answer()` 檢查自由文字是否出現「無虧損卻推論風控缺失」、「無關聯交易卻歸因未遵守」、「混用總淨損益/勝率百分比與 Expectancy」、「將 FVG 誤稱 False Breakout」，若觸發則自動切換為確定性安全摘要。
  4. **寫入確認護欄**：`prepare_trade_journal`、`prepare_strategy_note`、`prepare_strategy_update`、`prepare_alert_rule` 僅寫入 `*_drafts` 草稿表（Session 綁定），必須由使用者於前端點擊確認才原子性寫入正式資料表。

---

## 第三章：工具擴充導致模型退化之實證與改善實驗

在開發過程中，當註冊工具由 M4 的 12 個擴增至 M5 的 16 個與 M6 的 19 個後，`qwen3:8b` 在原有 12 題 Benchmark 上出現嚴重退化：
- **現象**：M4 達到 **12/12（100%）**；M5 退化為部分誤選 `get_strategy_note_detail` / `diagnose_trading_issues`；M6（19 工具）退化為 **T01~T07 完全未呼叫工具**（甚至稱「沒有查詢交易紀錄的功能」），**T08~T12 全部誤選 `query_backtest_runs`**。
- **根因定位**（經實際比對 Prompt、Schema、取樣參數與 Trace）：
  1. 19 個工具 Schema 與 10 條長規則同時佔用 8B 模型上下文注意力，導致 tool-calling 漂移。
  2. `call_ollama` 未固定 `temperature=0`。
  3. 小模型對可選參數偶爾傳入 `"<nil>"` 字串或自行猜測 `2023-01-01`/`2024-12-31` 等年份。
  4. 缺少重複工具呼叫攔截。
- **整體架構修復（M7）**：實作 `IntentRouter` 動態子集篩選 + `temperature=0` + `registry.py` `<nil>` 哨兵正規化 + 重複呼叫攔截 + `diagnose_trading_issues` 未提及日期/商品過濾護欄。
- **實測改善**：M7 `v1.0.0-rc1-r2_qwen3_8b.json` 恢復 **12/12（100%）**，12 題泛化測試（`v1.0.0-rc1_generalization_qwen3_8b.json`）亦達 **12/12（100%）**。

---

## 第四章：技術選型表（依實際程式實作）

| 技術項目 | 是否使用 | 實際實作方式 | 選擇理由與未採用原因 |
|---|---|---|---|
| **LLM** | **是** | 本機 Ollama `qwen3:8b`（`think=False`, `temperature=0`） | 符合課程本機開放權重模型限制，無商業雲端 API 成本與隱私外洩風險。 |
| **Memory** | **是** | SQLite `chat_sessions` / `chat_messages` + `trim_history_safely` | 支援多輪對話持久化與安全截斷（不留孤立 `tool` 訊息），滿足本機單人研究需求。 |
| **Tool Calling** | **是** | 自建 `ToolRegistry` + `IntentRouter` 動態子集（19 個工具） | 統一參數驗證、`pass_context` 注入、`confirmed` 權限檢查與 `<nil>` 正規化；動態子集解決 8B 稀釋問題。 |
| **ReAct** | **是** | `execute_agent()` 多步 Reason-Act-Observe 迴圈（上限 5 步 + 去重收斂） | 讓模型依觀察結果決定繼續查表或回答，同時以步數上限與重複攔截防止死迴圈。 |
| **Self-Reflection** | **部分/否** | **未採用** LLM 自我反思迴圈；改以確定性 `_validate_and_sanitize_diagnosis_answer` 護欄檢核 | 8B 模型二次自我審查耗時且仍可能自圓其說；確定性規則檢查數學與歸因一致性更可靠。 |
| **RAG** | **否** | **未採用**向量資料庫或 Embedding；改用 SQLite 結構化查詢與關鍵字檢索 | 個人策略筆記與交易日誌規模小、欄位結構清晰，SQLite 精確且無需維護額外向量索引。 |
| **Multi-Agent** | **否** | **未採用**多代理協作；採用單一 Agent + 確定性 `IntentRouter` + Service Layer | 單機 8B 模型併發與序列化成本高，單一路由型 Agent 更穩定、易除錯且延遲低。 |
| **Guardrails** | **是** | 後端強制確認草稿（`WRITE_DRAFT_TOOLS`）、Session 隔離、Origin 來源檢查、SQL 參數化、XSS 消毒、Token 遮罩與診斷一致性護欄 | 寫入安全與數值正確性不能依賴 System Prompt，必須由後端程式碼強制執行。 |

---

## 第五章：已知限制與未來改善方向

1. **真實 Telegram Bot 實機送達**：已完成 Mock `sent`/`failed`/`delivery_unknown` 與無 Token 本地模擬驗證，真實 Token 實機傳送待使用者於環境變數填入個人 Token 與 Chat ID 後驗證。
2. **Yahoo Finance 商品代碼差異**：`NQ=F` 可成功取得延遲行情，但直接輸入微那斯達克代碼 `MNQ` 無法取得資料（系統不無聲混用 `MNQ` 與 `NQ`，已於文件與介面提示）。
3. **8B 模型自由文字偶發誤差**：雖然結構化表格與一致性護欄已保護關鍵指標，但在複雜多輪情境下模型仍可能出現語句冗長或沿用前文舊答案之傾向。
4. **Windows Podman Machine 冷啟動**：啟動腳本已支援檢查並啟動 Podman Machine，但冷啟動流程僅依狀態處理邏輯實作，實際大多於已運行環境驗證。
