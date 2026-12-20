# TradeLab AI Agent — Web API 規格（v0.4.0-m5）

> 基底位址：`http://127.0.0.1:8000`（僅限本機存取，寫入端點啟用 Origin 來源檢查，拒絕非本機跨來源請求）。

## 1. 系統健康與狀態

### `GET /api/health`
- **用途**：檢查 Web 服務與 SQLite 資料庫基本健康狀態。
- **成功回應（200）**：`{"status": "ok", "version": "0.4.0-m2"}`
- **異常回應（503）**：資料庫無法存取時回傳 `{"status": "degraded", ...}`。

### `GET /api/system/status`
- **用途**：檢查系統版本、設定模型、Ollama 連線與模型可用性、資料庫連線及資料筆數。
- **回應欄位**：`version`, `status` (`ok`/`degraded`), `model`, `ollama_url`, `ollama_connected`, `model_available`, `db_connected`, `db_path`, `trade_count`, `session_count`, `error`。

---

## 2. 對話 Session 與多輪聊天

### `GET /api/sessions`
- **用途**：依最近更新時間列出歷史對話 Session（最多 100 筆）。

### `POST /api/sessions`
- **請求 Body**：`{"title": "新對話"}`（`title` 選填，最長 100 字元）。
- **成功回應（201）**：回傳新建 Session 物件（`id`, `title`, `created_at`, `updated_at`）。

### `PATCH /api/sessions/{session_id}`
- **請求 Body**：`{"title": "新標題"}`（不可為空白）。
- **錯誤回應**：`404`（找不到 Session）、`422`（格式錯誤）。

### `DELETE /api/sessions/{session_id}`
- **用途**：刪除指定 Session 並級聯刪除其所有訊息。
- **成功回應（200）**：`{"deleted": true, "session_id": "..."}`。

### `GET /api/sessions/{session_id}/messages`
- **用途**：取得指定 Session 的對話歷史（過濾 `system` 訊息，保留 `user`/`assistant`/`tool` 及 `trace`）。

### `POST /api/sessions/{session_id}/chat`
- **請求 Body**：`{"message": "MNQ的交易績效如何？"}`（1~4000 字元，不可為空白）。
- **併發保護**：同一 `session_id` 同時僅允許一筆請求執行，重複送出回傳 `409 Conflict`。
- **成功回應（200）**：
  - `session_id`, `answer`, `llm_calls`, `elapsed_seconds`, `tool_calls`, `steps`（結構化 `AgentRunResult` 追蹤）。
- **錯誤對應**：
  - `404`：找不到 Session
  - `409`：同 Session 併發請求衝突
  - `502`：Ollama 模型不存在或 API 錯誤
  - `503`：無法連線至本機 Ollama
  - `504`：LLM 呼叫逾時

---

## 3. 交易紀錄與 CSV 匯入

### `POST /api/trades/preview`
- **用途**：上傳 CSV 進行格式驗證與 SHA-256 重複比對預覽（**不寫入資料庫**）。
- **限制**：`multipart/form-data` 欄位 `file`，最大 5 MB，須為 UTF-8 編碼。
- **回應欄位**：`total_rows`, `new_rows`, `duplicate_rows`, `preview_rows`（最多前 50 筆）, `truncated`。

### `POST /api/trades/import`
- **用途**：後端重新驗證 CSV 後正式寫入 SQLite，並以 SHA-256 指紋略過重複資料。
- **回應欄位**：`total_rows`, `inserted`, `skipped_duplicates`。

### `GET /api/trades/sample`
- **用途**：下載合成範例 CSV（`sample_trades.csv`）。

### `GET /api/trades`
- **查詢參數**：
  - `symbol`（選填，商品代碼）
  - `side`（選填，`LONG` 或 `SHORT`）
  - `date_from` / `date_to`（選填，`YYYY-MM-DD`，依出場日期篩選）
  - `sort_by`（允許清單：`id`, `symbol`, `side`, `entry_time`, `exit_time`, `quantity`, `entry_price`, `exit_price`, `net_pnl`）
  - `sort_dir`（`asc` 或 `desc`）
  - `page`（預設 1）、`page_size`（1~100，預設 20）
- **回應欄位**：`items`, `total`, `page`, `page_size`, `total_pages`, `available_symbols`。

---

## 4. 交易日誌、草稿確認與分析（M3 新增）

### `POST /api/sessions/{session_id}/drafts/{draft_id}/confirm`
- **用途**：使用者確認後將 Session 綁定之草稿正式寫入 `trade_journals` 與 `journal_trade_links`（支援傳入修改後欄位與 `trade_ids`）。
- **安全性**：驗證 `draft.session_id == session_id`（不符回傳 `403`）、已取消草稿回傳 `400`、重複確認採冪等回傳（`already_confirmed: true`），不重複建檔。

### `POST /api/sessions/{session_id}/drafts/{draft_id}/cancel`
- **用途**：取消未確認的日誌草稿（`403` 若跨 Session）。

### `GET /api/trades/candidates`
- **用途**：依 `symbol`、`date`、`side`、`min_pnl`、`max_pnl`、`trade_id` 搜尋候選關聯交易。

### `GET /api/journals` / `POST /api/journals` / `GET /api/journals/{id}` / `PATCH /api/journals/{id}` / `DELETE /api/journals/{id}`
- **用途**：已確認交易日誌 CRUD、多筆交易關聯（原子性驗證 `trade_ids`）與篩選（`symbol`、`journal_type`、`followed_rules`、`strategy_name`、`tag`、`mistake`、`date_from`、`date_to`）。

### `GET /api/analytics/performance`
- **用途**：回傳客觀績效指標（勝率、總淨損益、平均獲利/虧損、Expectancy、Profit Factor、最大回撤、最大連續勝敗）及依商品、方向、進場小時之分組統計。

### `GET /api/analytics/behavior`
- **用途**：回傳主觀日誌統計、常見錯誤排行、規則遵守績效比較（排除 `unknown` 與衝突分類、不重複計算同一交易）及連續虧損後續行為。

### `POST /api/sessions/{session_id}/chat/stream`（v0.4.1-m3 新增）
- **用途**：以 SSE（`text/event-stream`）串流真實後端處理狀態（`event: status`）與最終結果（`event: result` / `event: error`），並支援 `regenerate: true`（停用日誌草稿寫入工具）。

### `POST /api/sessions/{session_id}/messages/{message_id}/feedback`（v0.4.1-m3 新增）
- **用途**：儲存或清除 AI 回覆的讚/倒讚評價（`rating: "up" | "down" | "none"`）至 `message_feedback` 資料表。


---

## 5. 策略知識庫與 Dashboard（M4 新增）

### `POST /api/sessions/{session_id}/strategy-drafts/{draft_id}/confirm` 與 `/cancel`
- **用途**：確認或取消 Session 綁定之策略研究草稿（支援新建與更新草稿），防止跨 Session 存取（`403`）與重複確認建檔。

### `GET /api/strategies` / `POST /api/strategies` / `GET /api/strategies/{note_id}` / `PATCH /api/strategies/{note_id}` / `DELETE /api/strategies/{note_id}`
- **用途**：個人策略知識庫 CRUD 與多條件搜尋（`keyword`、`symbol`、`strategy_name`、`tag`、`status`、`note_type`）。

### `GET /api/dashboard`
- **用途**：依 `symbol`、`date_from`、`date_to` 回傳後端直接計算之交易績效摘要、累積損益與回撤曲線、商品/方向/進場小時分組、日誌行為摘要及策略知識庫統計。


---

## 6. OHLCV 行情、FVG 研究與策略回測（M5 新增）

### `GET /api/ohlcv/sample`、`POST /api/ohlcv/preview`、`POST /api/ohlcv/import`
- **用途**：下載合成 MNQ 15m 範例、預覽驗證 OHLCV CSV（不寫入 DB）、批次匯入至 `ohlcv_datasets` / `ohlcv_bars`（限 20 MB，含時間重複與缺口偵測）。

### `GET /api/ohlcv/datasets`、`GET /api/ohlcv/datasets/{dataset_id}/bars`、`DELETE /api/ohlcv/datasets/{dataset_id}`
- **用途**：查詢資料集摘要、依時間範圍與 `limit` 查詢 K 線（供前端 K 線圖分段渲染）與級聯刪除。

### `POST /api/patterns/fvg/research`
- **用途**：執行 FVG 統計研究（總數、方向分布、觸及/50%/完全回補率、截尾樣本與參考 MFE/MAE）。

### `POST /api/backtest/run`、`GET /api/backtest/runs`、`GET /api/backtest/runs/{run_id}`、`GET /api/backtest/runs/{run_id}/export`、`POST /api/backtest/runs/{run_id}/link-strategy`
- **用途**：執行可設定參數之 FVG 回踩回測、查詢歷史回測、匯出交易明細 CSV 與關聯至 M4 策略研究紀錄（與真實 `trades` 表完全隔離）。


---

## 7. 市場監控與 Telegram 通知（M6 新增）

### `POST /api/sessions/{session_id}/alert-drafts/{draft_id}/confirm` 與 `/cancel`
- **用途**：確認或取消由 `prepare_alert_rule` 產生的 Session 綁定監控規則草稿；確認時才寫入 `alert_rules`，防止跨 Session 確認與重複確認。

### `GET /api/monitor/status`、`POST /api/monitor/worker/start`、`POST /api/monitor/worker/stop`
- **用途**：查詢背景 `MonitorWorker` 運行狀態、啟用規則數、最後輪詢時間與 Telegram 設定狀態（不回傳 Token），並手動啟動/停止背景監控執行緒。

### `GET /api/monitor/rules`、`POST /api/monitor/rules`、`PATCH /api/monitor/rules/{rule_id}`、`DELETE /api/monitor/rules/{rule_id}`
- **用途**：市場監控規則 CRUD（支援 `replay`、`polling_csv`、`yahoo_finance` 三種可替換行情來源，以及 `enabled` 啟用/停用切換）。

### `POST /api/monitor/rules/{rule_id}/scan`
- **用途**：立即掃描指定監控規則一次；`advance_replay=true` 時推進歷史回放游標並以 `FVGPatternDetector` 偵測已收盤 K 線新形成的 FVG。

### `GET /api/monitor/alerts`、`POST /api/monitor/test-alert`
- **用途**：查詢 FVG 通知歷史（區分 `sent`、`simulated`、`failed`、`delivery_unknown` 與 `is_replay`/`is_synthetic`），以及發送手動測試通知。
