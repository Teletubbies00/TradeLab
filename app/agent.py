
import json
import os
import urllib.request
import urllib.error

from app.tools import calculate_win_rate, get_trade_statistics


OLLAMA_URL = os.environ.get(
    "OLLAMA_BASE_URL",
    "http://172.18.160.1:11435"
)

MODEL = "qwen3:8b"


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "calculate_win_rate",
            "description": (
                "根據使用者明確提供的獲利筆數與總交易筆數計算勝率。"
                "只有兩個數值皆已明確提供時才能呼叫。"
                "不得猜測、推論或自行補齊缺少的數值。"
                "缺少任何必要數值時，不得呼叫此工具，"
                "必須先詢問使用者。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "wins": {
                        "type": "integer",
                        "description": "獲利交易筆數"
                    },
                    "total": {
                        "type": "integer",
                        "description": "總交易筆數"
                    }
                },
                "required": ["wins", "total"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_trade_statistics",
            "description": (
                "查詢使用者已儲存在交易資料庫中的交易紀錄，"
                "取得交易筆數、獲利筆數、虧損筆數、"
                "損益兩平筆數、總淨損益及勝率。"
                "可依商品代碼與出場日期篩選。"
                "若未指定篩選條件，則查詢所有交易紀錄。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": (
                            "選填，交易商品代碼，例如 MNQ、MGC、ES。"
                            "未指定時省略此參數。"
                        )
                    },
                    "date": {
                        "type": "string",
                        "description": (
                            "選填，交易出場日期，格式 YYYY-MM-DD。"
                            "未指定時省略此參數。"
                        )
                    }
                },
                "required": []
            }
        }
    }
]


def call_ollama(messages):
    payload = {
        "model": MODEL,
        "messages": messages,
        "tools": TOOL_DEFINITIONS,
        "stream": False,
        "think": False
    }

    request = urllib.request.Request(
        url=f"{OLLAMA_URL}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def execute_tool(name, arguments):
    if name == "calculate_win_rate":
        return calculate_win_rate(
            wins=arguments["wins"],
            total=arguments["total"]
        )

    if name == "get_trade_statistics":
        return get_trade_statistics(**arguments)

    raise ValueError(f"未知工具：{name}")


def run_agent(user_input):
    messages = [
        {
            "role": "system",
            "content": (
                "你是 TradeLab AI Agent，使用繁體中文回答。"

                "請根據使用者的問題選擇適當的工具。"

                "呼叫任何工具前，必須先確認必要參數是否有明確依據。"
                "參數完整性檢查優先於工具呼叫。"
                "交易總筆數不代表獲利筆數。"
                "若只知道其中一個數值，另一個數值仍然是未知的。"
                "不得為了滿足工具的必要參數而自行填入數字。"
                "若缺少必要資訊，直接詢問使用者，不呼叫工具。"

                "如果使用者明確提供獲利筆數與總交易筆數，"
                "必須使用 calculate_win_rate 計算勝率。"

                "如果使用者要求根據自己提供的數字計算勝率，"
                "但缺少必要數字，應要求使用者補充資訊，"
                "不得自行猜測，也不要改用資料庫查詢。"

                "如果使用者詢問已儲存的交易紀錄、交易筆數、"
                "淨損益、整體勝率或特定商品的交易績效，"
                "必須使用 get_trade_statistics 查詢資料庫。"

                "若指定商品或日期，應傳入對應的篩選參數。"
                "若沒有指定篩選條件，應省略該參數。"

                "日期以交易出場日期為準。"
                "勝率為獲利筆數除以全部交易筆數，"
                "包含損益兩平的交易。"

                "如果工具回傳 has_data 為 false，"
                "應明確告知使用者沒有符合條件的交易紀錄，"
                "不得捏造績效或宣稱勝率為 0%。"

                "如果工具回傳錯誤，應說明錯誤原因。"

                "所有交易統計與計算結果必須依據工具回傳值。"
                "不得捏造交易資料或計算結果。"
            )
        },
        {
            "role": "user",
            "content": user_input
        }
    ]

    for step in range(5):
        print(f"\n[Agent Step {step + 1}] 呼叫 Qwen3")

        result = call_ollama(messages)
        message = result["message"]

        messages.append(message)

        tool_calls = message.get("tool_calls", [])

        if not tool_calls:
            answer = message.get("content", "")
            print(f"\n[Final Answer]\n{answer}")
            return answer

        for tool_call in tool_calls:
            function = tool_call["function"]
            name = function["name"]
            arguments = function.get("arguments", {})

            if isinstance(arguments, str):
                arguments = json.loads(arguments)

            print(f"[Tool Call] {name}")
            print(f"[Arguments] {arguments}")

            try:
                observation = execute_tool(name, arguments)
            except (ValueError, TypeError, KeyError) as error:
                observation = {
                    "error": str(error),
                    "error_type": type(error).__name__
                }

            print(f"[Observation] {observation}")

            messages.append({
                "role": "tool",
                "tool_name": name,
                "content": json.dumps(
                    observation,
                    ensure_ascii=False
                )
            })

    raise RuntimeError("Agent 超過最大執行步數")


if __name__ == "__main__":
    question = input("請輸入交易問題：")
    run_agent(question)
