# Changelog

All notable changes to **TradeLab AI Agent** are documented in this file.

## [1.0.0] - 2026-12-20

### 正式版本封存（自 M1–M7 並經 RC1–RC4 與 FINAL_PATCH 獨立 QA 驗收）

#### 新增與整合功能
- **M1 核心重構與持久化**：Tool Registry 集中管理、多輪對話記憶（SQLite `chat_sessions` / `chat_messages`）、非破壞性 Schema Migration、安全歷史截斷與後端確認護欄。
- **M2 Web 工作空間**：FastAPI + Uvicorn + 三欄式深色桌面 UI（純本地靜態資源、無外部 CDN）、交易 CSV 預覽驗證與 SHA-256 去重匯入、結構化 Agent Trace 面板、本機 Origin 安全護欄。
- **M3 聊天式交易日誌與診斷**：單筆/每日/自由反思日誌、原文保留、候選交易比對與多筆關聯、客觀交易績效分析（勝率、Expectancy、Profit Factor、Max Drawdown、時段與多空分組）、雙來源個人化診斷、SSE 即時狀態串流與 AI 回覆操作工具列。
- **M4 策略知識庫與 Dashboard**：策略/研究想法/假設/發現 CRUD 與搜尋、待驗證研究狀態管理（`pending_validation`）、直接由後端統計驅動之績效與行為總覽 Dashboard（5 張本地 SVG 圖表）。
- **M5 OHLCV、FVG 型態研究與回測引擎**：`1m`–`1d` OHLCV CSV 匯入驗證與缺口偵測、Fair Value Gap（三根已收盤 K 線）偵測器、觸及率/50%/完全回補率與截尾樣本統計研究、無前視偏差之可設定規則回測引擎（獨立於真實交易紀錄）。
- **M6 市場行情監控與通知**：可替換 `MarketDataFeed`（`ReplayFeed`、`PollingCsvFeed`、`YahooFinanceFeed`）、背景單例 Worker、未收盤 K 線排除、事件去重持久化與 Telegram Bot / 本地模擬通知。
- **M7 / RC1–RC4 & FINAL_PATCH 整合修復**：
  - Intent Router 動態工具子集選擇、純查詢唯讀權限收斂、回測多樣詞序辨識及否定語意草稿防誤判。
  - 有限次數 Tool Call Recovery（每工具最多 2 次參數修正恢復）、空白回答重試與無草稿虛假確認攔截。
  - 嚴格資料庫路徑 `db_path` 傳遞與雙庫隔離。
  - 同 Session 多輪回測參數快照繼承與確定性 `compare_backtest_runs` 比較表格及一致化守衛。
  - 零筆回測勝率 `未定義` 呈現、日誌 `reflection` 自動擷取與臺灣繁體中文在地化轉換。

#### 已知問題與研究限制
- 本機 8B 小模型偶有自由文字數值偏差，系統以確定性表格與一致性守衛為主，建議以表格為準。
- 非預設回測參數比較摘要聚焦主要欄位，細部參數差異請同步核對完整 `parameters` JSON。
- AI 整理日誌須經使用者確認才寫入，不可將 AI 整理當成使用者原話。
- 少數樣本與單次回測不可推論因果關係或策略長期有效；OHLCV 無法得知盤中逐筆路徑；Yahoo Finance 公開行情具延遲性。
- 未配置私人 Bot Token 前，真實 Telegram Bot 線上送達尚未驗證（僅驗證本地模擬與 Mock API）。

## [0.3.1] - 2026-12-10
- 強化 Agent 工具選擇、CSV 匯入去重、商品/日期篩選與 12+4 題自動化 Benchmark。

## [0.2] - 2026-11-28
- 基礎自然語言交易統計查詢與 `calculate_win_rate` / `get_trade_statistics`。
