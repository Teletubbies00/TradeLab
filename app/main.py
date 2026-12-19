from app.agent import execute_agent, get_agent_config, print_agent_trace


def main() -> None:
    config = get_agent_config()
    print("TradeLab AI Agent v0.4.0-m1")
    print(f"Model: {config.model}")
    print("輸入交易問題，輸入 reset 清除對話歷史，或輸入 exit 結束。")

    history: list[dict] = []

    while True:
        try:
            question = input("\n請輸入交易問題：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n程式結束。")
            break

        if question.lower() in ("exit", "quit"):
            print("程式結束。")
            break

        if question.lower() == "reset":
            history.clear()
            print("已清除目前對話歷史。")
            continue

        if not question:
            print("請輸入問題。")
            continue

        try:
            result = execute_agent(question, history=history)
            print_agent_trace(result)
            history.extend(result.new_messages)
        except Exception as error:
            print(f"[Agent Error] {type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
