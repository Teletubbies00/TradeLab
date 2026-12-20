# TradeLab AI Agent — 期末正式整合測試與架構比較報告

> 測試基準版本：`v1.0.0-rc1`（對比基準：`v0.4.0-m6`）  
> 測試模型：本機 Ollama `qwen3:8b`（`temperature=0`, `think=False`）  
> 聲明：所有自動化、Mock、合成資料與真實 LLM 測試皆嚴格區分並保留原始 JSON 結果檔案。

---

## 一、架構改善比較實驗（M6 全工具集合 vs M7 意圖路由架構）

於相同模型（`qwen3:8b`）、相同資料集（`data/experiment_trades.csv`，8 筆交易）及相同 12 題原有 Benchmark（`tests/benchmark_cases.json`）下進行對比（註：M7 同時包含 `IntentRouter` 工具子集、`temperature=0`、重複呼叫攔截與 `<nil>` 參數正規化，因此下列結果反映整體 Agent 架構改善）：

| 評估指標 | M6 基準（19 工具全給）<br>`v0.4.0-m6_qwen3_8b.json` | M7 改善後（IntentRouter + 護欄）<br>`v1.0.0-rc1-r2_qwen3_8b.json` |
|---|---:|---:|
| **12 題任務正確率** | 3/12（僅 T01~T03 心算，T04 澄清；T05~T12 全錯） | **12/12（100%）** |
| **工具選擇正確率（應呼工具題）** | 0/11（T01~T07 未呼工具，T08~T12 誤選 `query_backtest_runs`） | **11/11（100%）** |
| **必要工具調用成功率** | 0% | **100%** |
| **平均 LLM 呼叫次數 / 題** | ~1.42 次 | **1.92 次**（1 次選工具 + 1 次整理回答，T04 澄清 1 次） |
| **平均工具呼叫次數 / 題** | 0.42 次（皆為誤選） | **0.92 次** |
| **平均回應時間 / 題** | ~2.46s | **~1.54s** |
| **最大步數錯誤數** | 0 | **0** |
| **參數幻覺 / 資料歸因錯誤** | 8 題（T05~T12 誤認無工具或誤讀回測） | **0 題** |

---

## 二、期末正式整合測試案例（15 題代表性案例）

| 編號 | 測試目的 | 測試輸入 / 操作 | 前置資料與條件 | 預期結果 | 實際結果 | Pass / Fail | 失敗原因與修復/限制 | 可追溯證據 |
|---|---|---|---|---|---|---|---|---|
| **IT-01** | 基本勝率計算 | 「我交易了20筆，其中12筆獲利，請計算勝率。」 | `qwen3:8b`（Podman） | 呼叫 `calculate_win_rate`，回答 `60%` | 呼叫 `calculate_win_rate(20,12)`，回答 `60%`（1.252s） | **Pass** | — | `tests/results/v1.0.0-rc1-r2_qwen3_8b.json` (T01) |
| **IT-02** | 缺少必要參數澄清 | 「我這個月總共交易了 30 筆，幫我算勝率。」 | `qwen3:8b`（Podman） | 不呼叫工具、不猜測獲利數，直接詢問 | 未呼叫工具，反問獲利筆數（0.565s） | **Pass** | — | `tests/results/v1.0.0-rc1_generalization_qwen3_8b.json` (G02) |
| **IT-03** | 無條件交易紀錄查詢 | 「我的交易紀錄共有幾筆？」 | `experiment_trades.csv` (8 筆) | 呼叫 `get_trade_statistics`，回答 `8 筆` | 呼叫 `get_trade_statistics`（含 `<nil>` 正規化），回答 `8 筆` | **Pass** | 初次曾因模型傳入 `'<nil>'` 報錯，已於 `registry.py` 修復 | `tests/results/v1.0.0-rc1-r2_qwen3_8b.json` (T05) |
| **IT-04** | 商品篩選統計 | 「請幫我查一下目前資料庫裡 MGC 的總淨損益跟勝率。」 | 合成 2 筆交易（MNQ +95, MGC +48） | 呼叫 `get_trade_statistics(symbol="MGC")`，回答 `48`、`100%` | 呼叫 `get_trade_statistics(symbol='MGC')`，正確回報 `48` 與 `100%` | **Pass** | — | `tests/results/v1.0.0-rc1_generalization_qwen3_8b.json` (G03) |
| **IT-05** | 多輪條件繼承 | Turn 1：「MNQ的交易績效如何？」→ Turn 2：「那它的勝率是多少？」 | 合成 MNQ +95（1 筆） | 繼承前文條件並正確回答 `100%` | Turn 1 呼叫 `analyze_trade_performance`，Turn 2 回答 `100%` | **Pass** | — | `tests/results/v1.0.0-rc1_generalization_qwen3_8b.json` (G04) |
| **IT-06** | 聊天式交易日誌草稿與確認 | 「幫我記錄一篇交易日誌：今天交易 MNQ，原本等 FVG 回踩，但 FOMO 提前進場沒遵守規則，暫時不要關聯交易。」 | Web UI (`127.0.0.1:18085`) | 呼叫 `prepare_trade_journal`，出現草稿卡片，確認後寫入 | 產生草稿卡片並標示未寫入，點選確認後建立日誌 `#1` | **Pass** | — | `browser_evidence/420e5f39-fe34-4cc4-b004-cd8361a0af5a/` |
| **IT-07** | 個人化診斷資料正確性 | 「幫我診斷一下我目前的交易問題在哪裡？」 | 2 筆交易（MNQ +95, MGC +48）+ 1 篇未關聯日誌 | 總數 2、淨損益 143、平均獲利 71.5、Expectancy 71.5、不可比較規則績效 | 後端置頂表格完全正確；瀏覽器實測發現模型內文曾將 Expectancy 寫成 `100%` 與帶入未提及日期 | **Partial / Fixed** | 已於 `analytics_tools.py` 過濾未提及日期並於 `agent.py` 強化 Expectancy 一致性檢查（單元測試與泛化 `G06` 通過） | `tests/test_m7_integration.py`、`v1.0.0-rc1_generalization_qwen3_8b.json` (G06) |
| **IT-08** | 策略知識庫查詢與不捏造 | 「幫我找一下我之前寫過的關於 FVG 的研究筆記。」 / 「布林通道反轉研究紀錄？」 | 僅有 1 筆 FVG 研究假設 | FVG 查得該筆假設；布林通道誠實回報無紀錄 | 皆正確呼叫 `query_strategy_notes` 並如實回報 | **Pass** | 修正 `router.py` 區分「FVG 研究筆記」與「FVG 回補統計」 | `tests/results/v1.0.0-rc1_generalization_qwen3_8b.json` (G07, G08) |
| **IT-09** | FVG 型態研究與截尾處理 | 「幫我統計一下 MNQ 15 分 K 在 20 根 K 線內的 FVG 回補率。」 | 合成 OHLCV | 呼叫 `run_fvg_research`，截尾樣本不混入未完成觀察分母 | 呼叫 `run_fvg_research`；`test_m7_integration.py` 驗證 3 項回補率均排除截尾 | **Pass** | M7 發現並修復 `first_touch_rate` 與 `fill_50_rate` 分母未排除截尾之問題 | `tests/test_m7_integration.py`、`G09` |
| **IT-10** | 策略回測與進場當根歧義 | 手算 5 根 K 線（進場當根高點已達 TP 且未碰 SL） | 合成 OHLCV（Unit Test + `G10`） | 不得假設進場當根直接停利，應於下一根依實際價格出場 | Bar 4 進場、Bar 5 停利（`net_pnl = 4.0`），完全無前視偏差 | **Pass** | — | `tests/test_m7_integration.py`、`G10` |
| **IT-11** | 缺少行情資料回報 | 「幫我回測 ES 15 分 K 的 FVG 策略。」 | 僅匯入 MNQ，無 ES 資料 | 查詢確認無資料後誠實告知，不得捏造回測 | 呼叫 `list_ohlcv_datasets` 後明確告知缺少 ES 資料 | **Pass** | — | `tests/results/v1.0.0-rc1_generalization_qwen3_8b.json` (G11) |
| **IT-12** | 市場監控規則草稿與回放通知 | 「幫我監控 MNQ 15 分 K 的多頭 FVG...」 + Replay 回放 | 未設定 Telegram Token | 生成監控草稿待確認；回放觸發 `simulated` 通知且重啟不重複 | 草稿確認建立規則，回放觸發 1 則 `歷史回放 / 本地模擬通知` | **Pass** | 真實 Telegram Bot 送達待使用者填入個人 Token 驗證 | M6 瀏覽器截圖 `final_step_34.png`、`test_m6_monitor_alerts.py` |
| **IT-13** | 重複與失敗工具呼叫防呆 | Mock LLM 連續兩步呼叫相同參數工具 | Mock `chat_fn` | 第二次跳過執行並於下一步強制無工具收斂 | 正確跳過重複執行並完成回答 | **Pass** | — | `tests/test_m7_integration.py` |
| **IT-14** | 跨 Session / 重啟持久化 | `tradelab-rc1-test` 匯入交易與儲存日誌後重啟容器 | Podman Volume 掛載 | 重啟後歷史對話、交易紀錄與日誌完整保留 | 頁面與資料庫查詢皆確認 2 筆交易與 1 篇日誌完整保留 | **Pass** | — | M7 瀏覽器複測記錄 |
| **IT-15** | 自動化單元與 API 回歸測試 | `python -m unittest discover -s tests -p "test_*.py" -v` | 本機 + Podman `tradelab:v1.0.0-rc1` | 全部 49 項測試通過 | 本機 **49/49（3.653s）**、Podman **49/49（2.596s）** | **Pass** | — | `tests/test_m1_core.py` ~ `test_m7_integration.py` |

---

## 三、自我評估總結

- **系統優勢**：所有數值計算與寫入護欄皆由後端程式強制執行，Intent Router 解決了 8B 模型在 19 工具下的嚴重退化（Benchmark 由 3/12 恢復至 12/12，泛化 12/12），容器化部署與本地 Web UI 整合完整。
- **誠實限制**：真實 Telegram Bot 實機送達尚未以私人帳號測試；Yahoo Finance 對期貨需使用 `NQ=F` 等 Yahoo 代碼；8B 模型在長對話下仍偶有自我文字表述誤差，需仰賴後端一致性格核與表格置頂機制把關。
