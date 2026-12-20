# TradeLab AI Agent — M7 最終整合測試與驗收待辦清單

> 建立日期：2026-12-20（M3 封存時建立，供 M7 期末整合階段逐項覆核）  

## 一、M3 真實 Qwen3 8B 個人化診斷已知待檢項目（必須於 M7 重新檢查）

1. **自由文字混用整體與分組統計**：後端前置之 `verified_summary_markdown` 表格數值正確，但 `qwen3:8b` 在表格下方的自由文字敘述中仍可能混用整體與分組統計（如將總淨損益誤抄為平均獲利）。
2. **FVG 名詞誤解**：模型曾將 FVG 錯誤解釋為 False Breakout，正確名稱應為 **Fair Value Gap**。
3. **未關聯日誌歸因錯誤**：模型曾將未關聯客觀交易的策略日誌錯誤歸因為獲利交易。
4. **無虧損樣本下的過度推論**：在無虧損樣本時，模型仍推論風險控制缺失。
5. **回答冗長與空泛建議**：診斷回答過度冗長，重複輸出統計資料與空泛建議。
6. **同 Session 多輪工具呼叫步數上限**：在同一 Session 連續多輪進行工具呼叫後，模型可能因重複呼叫工具而觸發最大步數限制（5 步）。

## 二、M7 期末驗收必備項目

- [ ] 10~20 個完整期末測試案例（清楚區分 Mock 與真實 LLM 結果）。
- [ ] 更新後正式專案規劃文件（15%）、8~15 頁技術報告（8%）、可執行系統（12%）、測試與自評（5%）。
- [ ] 技術選擇表（LLM、Memory、Tool、ReAct、Self-Reflection、RAG、Multi-Agent、Guardrails）。
- [ ] 確認未包含私人交易資料、`.db` 或機密設定於 Git。


- [ ] **M5 工具數量稀釋與迴圈問題（`v0.4.0-m5-r3`）**：當註冊工具擴增至 16 個後，`qwen3:8b` 在 12 題 Benchmark 中出現工具選擇退步（T04 猜測參數、T08/T09 誤選 `get_strategy_note_detail`）以及在 FVG 研究提問後重複呼叫 `query_backtest_runs` 觸發 5 步上限；M7 需實作依意圖或頁面對應之精簡工具路由/子集化。
- [ ] **M5 聊天 `prepare_trade_journal` / `Trace` 面板檢查**：於瀏覽器實測時觀察到 `#trace-content` 在部分情況未即時渲染，需於 M7 覆核前端 Trace 顯示同步。
- [ ] **回測進場當根 K 線成交順序歧義**：驗證保守停損優先規則（`same_bar_ambiguous_sl`）與歧義事件計數及說明一致性。
- [ ] **FVG 各回補率截尾樣本與分母一致性**：覆核首次觸及、50% 與完全回補率之截尾樣本（`is_censored`）排除與分母標示。
- [ ] **回測交易成本、滑價與損益單位一致性**：覆核 Tick Size/Value 存在時以 `currency` 計算，缺失時僅以 `price_points` 輸出。
- [ ] **M6 19 工具稀釋 Benchmark 退化（`v0.4.0-m6_qwen3_8b.json`）**：當註冊工具擴增至 19 個後，`qwen3:8b` 在 T05~T07 誤稱無查詢工具、T08~T12 誤選 `query_backtest_runs`；M7 需實作依意圖分類之精簡工具子集路由。
- [ ] **Yahoo Finance 期貨代碼對應**：實測 `NQ=F` 可成功取得 345 根 K 線，但直接輸入 `MNQ` 無法取得行情；需於文件或介面提示 Yahoo Finance 商品代碼格式（如 `NQ=F`、`GC=F`）。
- [ ] **真實 Telegram Token 實機送達驗證**：M6 測試階段已驗證 Mock Telegram 成功/失敗/逾時與未設定 Token 本地模擬，真實 Telegram Bot 訊息送達待使用者設定個人 Token 與 Chat ID 後驗證。


---

## 三、M7 整合修復與覆核結果（2026-12-20）

- [x] **M5/M6 工具稀釋與迴圈問題**：已實作 `app/router.py` Intent Router、固定 `temperature=0`、`registry.py` `<nil>` 正規化與重複/失敗呼叫攔截，12 題 Benchmark 恢復 `12/12`（`v1.0.0-rc1-r2_qwen3_8b.json`）。
- [x] **M5 Trace 面板同步**：已於 `app/static/app.js` 支援渲染 `Intent Router` 與各步追蹤。
- [x] **M3 個人化診斷一致性格核**：已過濾未提及日期/商品參數幻覺並強化 Expectancy / 無虧損 / 未關聯歸因護欄（`test_m7_integration.py` + `G06` 通過）。
- [x] **M5 FVG 截尾分母與進場當根歧義**：已統一 3 項回補率排除 `is_censored` 樣本並新增進場當根 TP 歧義測試。
- [x] **M6 NQ vs MNQ 區分**：已驗證 `YahooFinanceFeed` 不無聲混用 `MNQ` 與 `NQ=F`。
- [x] **10~20 題整合測試與技術報告**：已完成 `docs/FINAL_INTEGRATION_TEST_REPORT.md`（15 題）與 `docs/TECHNICAL_REPORT.md`。
- [ ] **真實 Telegram Token 實機送達驗證**：待使用者填入個人 Token 與 Chat ID 後進行實機收訊驗證。
- [ ] **Windows Podman Machine 冷啟動實測**：啟動腳本已包含狀態檢查與啟動邏輯，僅實際於已運行環境執行。
