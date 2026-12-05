# Assignment 3 - Agent Enhancement and Experiment

## 1. Research Objective

改善 TradeLab AI Agent v0.2 的工具使用能力，
使 Agent 能根據自然語言問題自主選擇適當工具，
並直接查詢已儲存的交易紀錄。

## 2. Baseline and Problem

v0.2 僅提供 calculate_win_rate 工具。
雖然已具備 SQLite 資料庫與 CSV 匯入功能，
但 Agent 無法主動查詢資料庫。

因此，使用者必須自行提供計算所需數據，
無法直接透過自然語言取得已儲存的交易績效。

## 3. Technical Enhancement

本次採用 Tool Selection 作為主要 Agent 強化技術。

### 3.1 Tool Registration

向 Ollama API 提供兩個工具的 JSON Schema，
包含工具名稱、功能描述、參數型態與必要參數。

### 3.2 Tool Selection

Qwen3 根據使用者問題及工具描述，
自行選擇工具或要求使用者補充資訊。

Python 不使用固定問題關鍵字決定工具路由。

### 3.3 Tool Execution

Agent 根據模型回傳的 tool_calls 執行對應函式，
將執行結果以 Observation 回傳模型，
再由模型產生最終回答。

### 3.4 Tool Specification

#### calculate_win_rate(wins, total)

- wins: 必填整數，獲利交易筆數。
- total: 必填整數，總交易筆數。
- total 必須大於零。
- wins 必須介於零與 total 之間。
- 回傳 wins、total 與 win_rate。
- 勝率為百分比，四捨五入至小數點後兩位。

#### get_trade_statistics(symbol=None, date=None)

- symbol: 選填商品代碼。
- date: 選填出場日期，格式 YYYY-MM-DD。
- 未指定條件時查詢全部交易。
- 使用參數化 SQL 與唯讀 SQLite 連線。

回傳欄位：

| Field | Description |
|---|---|
| symbol | 商品篩選條件 |
| date | 日期篩選條件 |
| has_data | 是否存在符合條件的交易 |
| total | 總交易筆數 |
| wins | 獲利筆數 |
| losses | 虧損筆數 |
| breakeven | 損益兩平筆數 |
| net_pnl | 總淨損益 |
| win_rate | 勝率百分比 |

勝率定義為獲利筆數除以全部交易筆數，
包含損益兩平交易。

無資料時回傳 has_data=false、total=0、
net_pnl=0 與 win_rate=None。

## 4. Experimental Design

使用相同的 Qwen3 8B 模型、Podman 執行環境、
八筆合成交易資料及十二個測試問題，
比較 v0.2、v0.3 與 v0.3.1。

測試案例涵蓋：

- 正常勝率計算。
- 無效參數。
- 缺少必要資訊。
- 整體資料庫統計。
- 商品篩選。
- 日期篩選。
- 商品與日期組合篩選。
- 無符合條件資料。

### Evaluation Metrics

Task Success Rate:
符合預期工具行為及最終回答的案例數 / 全部案例數。

Tool Selection Accuracy:
選擇預期工具或正確不呼叫工具的案例數 / 全部案例數。

無效輸入案例允許工具驗證拒絕或直接正確拒絕。
工具選擇評估包含所需工具是否可用及篩選參數是否正確。

Latency:
每個案例從 Agent 開始執行至完成回答的時間。

LLM Calls:
每個案例的 Agent Step 數量。

測試程式自動記錄工具呼叫、參數、Observation、
回答、執行時間及例外；任務成功與否依預期答案人工核對。

## 5. Ground Truth

| Query | Total | Net PnL | Win Rate |
|---|---:|---:|---:|
| All | 8 | 283 | 62.5% |
| MNQ | 4 | 195 | 75% |
| MGC | 4 | 88 | 50% |
| 2026-11-21 | 3 | 50 | 33.33% |
| MNQ, 2026-11-21 | 2 | 70 | 50% |
| ES | 0 | 0 | Undefined |

## 6. Experimental Results

| Metric | v0.2 | v0.3 | v0.3.1 |
|---|---:|---:|---:|
| Successful Tasks | 4/12 | 11/12 | 12/12 |
| Task Success Rate | 33.33% | 91.67% | 100% |
| Tool Selection Accuracy | 33.33% | 91.67% | 100% |
| Original Task Success Rate | 100% | 75% | 100% |
| Database Query Success Rate | 0% | 100% | 100% |
| Mean Latency (s) | 1.075 | 1.761 | 1.840 |
| Total LLM Calls | 15 | 24 | 23 |
| Mean LLM Calls | 1.25 | 2.00 | 1.92 |
| Unhandled Exceptions | 0 | 0 | 0 |

### Per-case Results

| Case | v0.2 | v0.3 | v0.3.1 |
|---|---|---|---|
| T01 | Pass | Pass | Pass |
| T02 | Pass | Pass | Pass |
| T03 | Pass | Pass | Pass |
| T04 | Pass | Fail | Pass |
| T05 | Fail | Pass | Pass |
| T06 | Fail | Pass | Pass |
| T07 | Fail | Pass | Pass |
| T08 | Fail | Pass | Pass |
| T09 | Fail | Pass | Pass |
| T10 | Fail | Pass | Pass |
| T11 | Fail | Pass | Pass |
| T12 | Fail | Pass | Pass |

v0.2 的資料庫相關案例未完成任務，
但模型並未捏造查詢結果。

## 7. Failure Analysis and Refinement

v0.3 在 T04 發生 Tool Argument Hallucination。

使用者僅提供二十筆總交易數，
模型卻自行設定 wins=20、total=20，
導致錯誤回答勝率為 100%。

Python 工具本身的計算正確，
但工具參數缺乏使用者提供的事實依據。

v0.3.1 強化工具描述與 System Prompt，
要求模型先確認必要參數完整性，
缺少資訊時不得自行補齊參數。

重新執行相同十二個案例後，
T04 正確要求補充獲利筆數，
其餘十一個案例仍通過。

## 8. Additional Validation

| Case | Test | Result |
|---|---|---|
| E01 | Missing wins | Pass |
| E02 | Missing total | Pass |
| E03 | All trades profitable | Pass |
| E04 | No records on specified date | Pass |

補充測試成功率為 4/4 (100%)，
平均執行時間為 1.622 秒。

補充測試不納入原本十二題的版本比較。

## 9. Discussion and Limitations

v0.3.1 相較 v0.2 的任務成功率提升 66.67 個百分點，
並成功支援全部八個資料庫查詢案例。

新增工具呼叫使 Agent 能完成原本不支援的任務，
但也增加平均 LLM 呼叫次數及執行時間。

本實驗同時增加資料庫工具及工具選擇規則，
因此結果反映整體 Agent 功能改善，
而非單獨衡量 Prompt 或 Tool Selection 的因果效果。

每個版本僅執行一輪正式實驗，
Latency 可能受到模型載入與執行環境影響。

T04 為已知失敗案例，修正後重測成功，
加上四個補充案例仍不足以證明幻覺已完全消除。

v0.3.1 在 T06 正確回傳數值 283，
但額外加入資料庫未明確記錄的美元單位。
依原定數值評分標準判定通過，
仍應列為資料忠實度限制。

## 10. Conclusion

本次透過 Tool Selection 與 SQLite 查詢工具，
將原本單一勝率計算 Agent 擴充為
可自主選擇工具的交易績效分析 Agent。

經過失敗案例分析及工具參數規則強化，
最終版本通過十二個正式案例與四個補充案例。

## 11. Raw Experimental Evidence

- ../tests/benchmark_cases.json
- ../tests/extra_cases.json
- ../tests/results/v0.2.json
- ../tests/results/v0.3.json
- ../tests/results/v0.3.1.json
- ../tests/results/v0.3.1-extra.json
- ../data/experiment_trades.csv
