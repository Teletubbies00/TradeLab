# TradeLab AI Agent — Web API 規格（v0.4.0-m2）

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
