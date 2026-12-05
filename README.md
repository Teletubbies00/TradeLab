# TradeLab AI Agent v0.3.1

TradeLab 是以交易紀錄分析為目標的 AI Agent，使用本機 Ollama
與 Qwen3 8B 模型理解自然語言問題，透過 Tool Calling 自主選擇
Python 工具，完成交易勝率計算與 SQLite 交易績效查詢。

本專案使用 Podman 容器執行，不依賴商業雲端 LLM API。

## 目前功能

- 自然語言交易問題分析。
- LLM 自主工具選擇（Tool Selection）。
- 根據使用者提供的數字計算交易勝率。
- SQLite 交易紀錄查詢與績效統計。
- 依商品代碼及出場日期篩選交易紀錄。
- 統計交易筆數、獲利筆數、虧損筆數、損益兩平筆數、
  總淨損益與勝率。
- CSV 資料驗證、匯入與重複交易檢查。
- 工具參數驗證與錯誤處理。
- 資訊不足時要求使用者補充資料。
- 自動化實驗與 Agent 執行追蹤。

## 版本演進

| 版本 | 主要功能 | 正式測試成功率 |
|---|---|---:|
| v0.2 | 單一勝率計算工具 | 4/12 (33.33%) |
| v0.3 | 多工具選擇與資料庫查詢 | 11/12 (91.67%) |
| v0.3.1 | 強化工具參數完整性規則 | 12/12 (100%) |

v0.3.1 另通過四個補充測試案例。

上述結果為本次指定測試資料的實測結果，
不代表模型在所有自然語言輸入下皆能正確運作。

## 系統架構

```text
User Input
    |
    v
Qwen3 8B / Ollama API
    |
    v
Tool Selection
    |
    +-- calculate_win_rate
    |
    +-- get_trade_statistics --> SQLite
    |
    +-- No Tool / Clarification
    |
    v
Tool Observation (if applicable)
    |
    v
Final Answer
```

Agent 每次請求最多執行五輪。
工具執行結果會回傳模型，以產生繁體中文回答。

## 專案結構

```text
TradeLab/
├── Containerfile
├── README.md
├── .gitignore
├── app/
│   ├── agent.py
│   ├── database.py
│   ├── import_trades.py
│   ├── main.py
│   ├── ollama_test.py
│   └── tools.py
├── data/
│   ├── sample_trades.csv
│   └── experiment_trades.csv
├── docs/
│   ├── TOOL_SPEC.md
│   ├── TEST_REPORT.md
│   └── ASSIGNMENT3.md
└── tests/
    ├── benchmark_cases.json
    ├── extra_cases.json
    ├── run_benchmark.py
    └── results/
        ├── v0.2.json
        ├── v0.3.json
        ├── v0.3.1.json
        └── v0.3.1-extra.json
```

SQLite 資料庫於執行時建立，不上傳 GitHub。
公開測試資料均為人工建立的合成資料。

## 執行環境

- Windows 11 / PowerShell
- Podman
- Python 3.13-slim
- Ollama
- Qwen3 8B（qwen3:8b）
- SQLite

Python 程式使用標準函式庫，不需額外安裝 pip 套件。

## 1. 準備 Ollama

安裝並啟動 Ollama，確認模型可用。

```powershell
ollama pull qwen3:8b
ollama list
```

設定容器可存取的 Ollama API 位址。

```powershell
$OllamaUrl = "http://172.18.160.1:11435"
Invoke-RestMethod "$OllamaUrl/api/tags"
```

上述 IP 與連接埠為開發電腦已驗證的設定，
使用 Windows portproxy 將請求轉送至本機 Ollama。

其他電腦必須依實際網路環境調整 OLLAMA_BASE_URL，
並確認 Podman 容器能存取該 API。

## 2. 建立 Podman Image

於專案根目錄執行：

```powershell
podman build -t tradelab:v0.3.1 -f Containerfile .
```

## 3. 匯入測試交易資料

```powershell
podman run --rm `
  -v "${PWD}\data:/app/data:rw" `
  -e TRADELAB_DB_PATH=/app/data/experiment.db `
  tradelab:v0.3.1 `
  python -m app.import_trades data/experiment_trades.csv
```

在全新的實驗資料庫中，預期匯入八筆交易。
再次匯入相同資料時，重複交易將被略過。

實驗資料庫應只包含 experiment_trades.csv 的八筆資料，
不可混入其他交易紀錄。

CSV 必要欄位：

```text
symbol,side,entry_time,exit_time,quantity,entry_price,exit_price,net_pnl
```

notes 為選填欄位。

## 4. 啟動 Agent

```powershell
podman run --rm -it `
  -e "OLLAMA_BASE_URL=$OllamaUrl" `
  -e TRADELAB_DB_PATH=/app/data/experiment.db `
  -v "${PWD}\data:/app/data:ro" `
  tradelab:v0.3.1
```

範例問題：

```text
我交易了20筆，其中12筆獲利，請計算勝率。
我的所有交易紀錄總淨損益是多少？
MNQ的交易績效如何？
2026年11月21日的MNQ交易績效如何？
我的ES交易績效如何？
```

輸入 exit 或 quit 結束程式。

執行過程會顯示 Agent Step、Tool Call、Arguments、
Observation 與 Final Answer。

## 5. 執行正式實驗

```powershell
podman run --rm `
  -e "OLLAMA_BASE_URL=$OllamaUrl" `
  -e TRADELAB_DB_PATH=/app/data/experiment.db `
  -v "${PWD}\tests:/app/tests:rw" `
  -v "${PWD}\data:/app/data:ro" `
  tradelab:v0.3.1 `
  python -m tests.run_benchmark v0.3.1-retest
```

測試程式會執行 benchmark_cases.json 的十二個案例，
並將結果儲存至 tests/results/v0.3.1-retest.json。

測試程式不會覆蓋既有結果。
若該名稱已存在，請使用新的測試名稱。

## 6. 執行補充測試

```powershell
podman run --rm `
  -e "OLLAMA_BASE_URL=$OllamaUrl" `
  -e TRADELAB_DB_PATH=/app/data/experiment.db `
  -v "${PWD}\tests:/app/tests:rw" `
  -v "${PWD}\data:/app/data:ro" `
  tradelab:v0.3.1 `
  python -c "from pathlib import Path; import tests.run_benchmark as b; b.CASE_FILE = Path('/app/tests/extra_cases.json'); b.run_benchmark('v0.3.1-extra-retest')"
```

## 7. 重建 Baseline

v0.2 原始程式碼保留於 Git tag v0.2。

可在專案根目錄使用獨立 Git worktree 重建原始版本：

```powershell
git worktree add --detach ../TradeLab-baseline v0.2
podman build -t tradelab:v0.2 -f ../TradeLab-baseline/Containerfile ../TradeLab-baseline
```

使用目前專案的測試資料及測試程式，
將正式實驗指令中的 Image 改為 tradelab:v0.2，
並使用新的結果名稱，例如 v0.2-retest。

## 技術文件

- [Assignment 3 技術與實驗文件](docs/ASSIGNMENT3.md)
- [Assignment 2 原始工具規格](docs/TOOL_SPEC.md)
- [Assignment 2 原始測試報告](docs/TEST_REPORT.md)

## 限制

- 目前僅支援交易統計與勝率計算。
- CSV 匯入仍為獨立指令，不由 Agent 自主執行。
- 日期篩選以出場日期為準，目前支援單一指定日期。
- 資料庫未記錄幣別，淨損益應依原始資料單位解讀。
- Prompt 強化不能完全保證消除 LLM 參數幻覺。
- 本系統不執行自動交易，也不提供交易決策建議。
