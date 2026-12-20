import json
import os
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.database import append_message, get_session, get_session_messages
from app.tools import (
    ConfirmationRequiredError,
    ToolRegistry,
    create_default_registry,
)


OLLAMA_URL = os.environ.get("OLLAMA_BASE_URL", "http://172.18.160.1:11435")
MODEL = os.environ.get("TRADELAB_MODEL", "qwen3:8b")

SYSTEM_PROMPT = (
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
    "資料庫中的 net_pnl、總淨損益、平均獲利、平均虧損與最大回撤皆為無單位原始數值，"
    "回答時必須直接呈現原始數字，嚴禁自行加上「美元」、「USD」、「元」、「點」或任何幣別單位。"
    "當使用者想透過自然語言記錄交易想法、單筆/每日日誌或反思時，"
    "若使用者明確表示「暫時不要關聯任何交易」，則直接呼叫 prepare_trade_journal 並將 trade_ids 留空；"
    "否則若提及商品或日期可先呼叫 search_candidate_trades 查詢候選交易，"
    "再呼叫 prepare_trade_journal 建立日誌草稿。"
    "擷取欄位時必須嚴格區分「操作指令」（如：不要關聯交易）與「交易事實」；"
    "未提及出場理由時 exit_reason 必須省略，不得把操作指令填入出場理由；"
    "若使用者明確提及策略（如 FVG 回踩）與錯誤（如提前進場），應填入 strategy_name 與 mistakes；"
    "是否遵守規則未明確提及時必須設為 unknown。"
    "當使用者詢問已儲存日誌時，使用 query_trade_journals。"
    "當使用者詢問進階交易績效（期望值、Profit Factor、最大回撤、時段或方向表現）時，"
    "使用 analyze_trade_performance。"
    "當使用者詢問交易錯誤、規則遵守比較或需要結合交易紀錄與日誌進行個人化診斷時，"
    "使用 analyze_journal_behavior 或 diagnose_trading_issues。"
    "撰寫診斷回答時必須遵守以下事實一致性規則："
    "1) 優先直接使用工具回傳的 verified_summary_markdown 與 overall 數值，不得將總淨損益誤寫為平均獲利或期望值；"
    "2) 必須準確標示分析範圍（例如 scope_label 為全部交易時，不得誤寫成單一商品）；"
    "3) 必須嚴格區分「日誌篇數」與「已關聯交易筆數」；若 can_compare_rule_compliance 為 false，必須明確說明目前無已關聯交易因此無法比較規則遵守績效，絕不可將未關聯日誌的交易歸類為未遵守規則；"
    "4) 必須明確區分「客觀統計事實」、「使用者自述行為」、「待驗證假設」與「資料不足無法判斷的問題」；"
    "5) 不得因少數交易均獲利就宣稱策略極為成功，不得過度稱讚，也不得將統計相關性宣稱為因果關係。"
    "當使用者想記錄交易策略、研究想法、待驗證假設或補充研究結果時，"
    "必須使用 prepare_strategy_note 或 prepare_strategy_update 建立待確認草稿（未回測驗證的假設 status 應設為 pending_validation，不得宣稱已有效）。"
    "當使用者查詢過去保存的策略或研究想法時，必須呼叫 query_strategy_notes 或 get_strategy_note_detail，"
    "若查無紀錄必須明確告知查無資料，不得憑記憶捏造不存在的研究紀錄。"
    "名詞定義提醒：FVG 是指 Fair Value Gap，不得誤稱為 False Breakout。"
    "本系統不提供即時買賣建議或自動下單。"
)


@dataclass
class AgentConfig:
    ollama_url: str
    model: str
    timeout_seconds: int
    max_steps: int
    history_limit: int


def get_agent_config() -> AgentConfig:
    """Load Agent runtime configuration from environment variables."""
    return AgentConfig(
        ollama_url=os.environ.get("OLLAMA_BASE_URL", OLLAMA_URL).rstrip("/"),
        model=os.environ.get("TRADELAB_MODEL", MODEL),
        timeout_seconds=int(os.environ.get("TRADELAB_OLLAMA_TIMEOUT", "120")),
        max_steps=int(os.environ.get("TRADELAB_MAX_AGENT_STEPS", "5")),
        history_limit=int(os.environ.get("TRADELAB_HISTORY_LIMIT", "20")),
    )


@dataclass
class ToolCallTrace:
    name: str
    arguments: dict[str, Any]
    observation: Any
    error: str | None = None


@dataclass
class AgentStepTrace:
    step: int
    tool_calls: list[ToolCallTrace] = field(default_factory=list)
    assistant_content: str = ""


@dataclass
class AgentRunResult:
    answer: str
    steps: list[AgentStepTrace]
    tool_calls: list[str]
    llm_calls: int
    messages: list[dict[str, Any]]
    new_messages: list[dict[str, Any]]
    session_id: str | None = None
    drafts: list[dict[str, Any]] = field(default_factory=list)

    def to_trace_dicts(self) -> list[dict[str, Any]]:
        return [asdict(step) for step in self.steps]


def call_ollama(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    config: AgentConfig | None = None,
) -> dict[str, Any]:
    """Send a chat completion request to the local Ollama API."""
    cfg = config or get_agent_config()
    payload: dict[str, Any] = {
        "model": cfg.model,
        "messages": messages,
        "stream": False,
        "think": False,
    }
    if tools:
        payload["tools"] = tools

    request = urllib.request.Request(
        url=f"{cfg.ollama_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(request, timeout=cfg.timeout_seconds) as response:
        return json.load(response)


def _to_ollama_history(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    for item in records:
        role = item.get("role")
        if role == "system":
            continue
        msg: dict[str, Any] = {
            "role": role,
            "content": item.get("content", ""),
        }
        if item.get("tool_calls"):
            msg["tool_calls"] = item["tool_calls"]
        if item.get("tool_name"):
            msg["tool_name"] = item["tool_name"]
        history.append(msg)
    return history


def trim_history_safely(
    history: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    """Trim history to at most `limit` messages without leaving orphaned tool turns."""
    if limit <= 0:
        return []
    if len(history) <= limit:
        start_idx = 0
    else:
        start_idx = len(history) - limit

    # Advance to the first 'user' message so we never start with an orphaned
    # 'tool' observation or an 'assistant' tool_call without its user turn.
    while start_idx < len(history) and history[start_idx].get("role") != "user":
        start_idx += 1
    return history[start_idx:]


def _persist_turn_messages(
    session_id: str,
    new_messages: list[dict[str, Any]],
    trace_dicts: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> None:
    if not get_session(session_id, db_path=db_path):
        raise ValueError(f"找不到對話 Session：{session_id}")

    last_idx = len(new_messages) - 1
    for idx, msg in enumerate(new_messages):
        append_message(
            session_id=session_id,
            role=msg["role"],
            content=msg.get("content", ""),
            tool_calls=msg.get("tool_calls"),
            tool_name=msg.get("tool_name"),
            trace=trace_dicts if idx == last_idx and msg["role"] == "assistant" else None,
            db_path=db_path,
        )


def execute_agent(
    user_input: str,
    *,
    history: list[dict[str, Any]] | None = None,
    session_id: str | None = None,
    db_path: str | Path | None = None,
    registry: ToolRegistry | None = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    max_steps: int | None = None,
    history_limit: int | None = None,
    confirmed_tools: set[str] | None = None,
    progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
) -> AgentRunResult:
    """Execute one user turn with multi-turn history and structured tracing."""
    if not isinstance(user_input, str) or not user_input.strip():
        raise ValueError("使用者輸入不能為空")

    cfg = get_agent_config()
    active_registry = registry or create_default_registry()
    active_max_steps = max_steps if max_steps is not None else cfg.max_steps
    active_history_limit = (
        history_limit if history_limit is not None else cfg.history_limit
    )

    if active_max_steps <= 0:
        raise ValueError("max_steps 必須大於 0")

    loaded_history: list[dict[str, Any]] = []
    if history is not None:
        loaded_history = _to_ollama_history(history)
    elif session_id is not None:
        # Load a wider window so turn-boundary trimming does not orphan tool messages.
        fetch_limit = active_history_limit * 4 if active_history_limit > 0 else None
        db_records = get_session_messages(
            session_id=session_id,
            limit=fetch_limit,
            db_path=db_path,
        )
        loaded_history = _to_ollama_history(db_records)

    if active_history_limit > 0:
        loaded_history = trim_history_safely(loaded_history, active_history_limit)

    user_message: dict[str, Any] = {
        "role": "user",
        "content": user_input,
    }

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        *loaded_history,
        user_message,
    ]
    new_messages: list[dict[str, Any]] = [user_message]
    tool_schemas = active_registry.get_ollama_tools()

    steps_trace: list[AgentStepTrace] = []
    all_tool_names: list[str] = []
    created_drafts: list[dict[str, Any]] = []
    verified_diagnosis_md: str | None = None
    confirmed_set = confirmed_tools or set()

    TOOL_STATUS_LABELS = {
        "get_trade_statistics": "正在查詢交易紀錄...",
        "analyze_trade_performance": "正在查詢交易紀錄...",
        "search_candidate_trades": "正在查詢交易紀錄...",
        "calculate_win_rate": "正在計算勝率...",
        "query_trade_journals": "正在分析交易日誌...",
        "analyze_journal_behavior": "正在分析交易日誌...",
        "prepare_trade_journal": "正在整理交易日誌草稿...",
        "diagnose_trading_issues": "正在分析交易紀錄與日誌...",
        "prepare_strategy_note": "正在整理策略研究草稿...",
        "prepare_strategy_update": "正在整理策略更新草稿...",
        "query_strategy_notes": "正在查詢策略知識庫...",
        "get_strategy_note_detail": "正在讀取策略研究內容...",
    }

    def _emit_status(msg: str) -> None:
        if progress_callback is not None:
            progress_callback("status", {"message": msg})

    _emit_status("正在處理問題...")

    for step_index in range(1, active_max_steps + 1):
        if chat_fn is not None:
            result = chat_fn(messages, tool_schemas)
        else:
            result = call_ollama(messages, tools=tool_schemas, config=cfg)

        message = result["message"]
        messages.append(message)
        new_messages.append(message)

        raw_tool_calls = message.get("tool_calls") or []
        step_trace = AgentStepTrace(
            step=step_index,
            assistant_content=message.get("content", "") or "",
        )

        if not raw_tool_calls:
            steps_trace.append(step_trace)
            answer = message.get("content", "") or ""
            if (
                verified_diagnosis_md
                and "### 客觀交易統計摘要" not in answer
            ):
                answer = f"{verified_diagnosis_md}\n\n---\n\n{answer}"
                message["content"] = answer

            run_result = AgentRunResult(
                answer=answer,
                steps=steps_trace,
                tool_calls=all_tool_names,
                llm_calls=len(steps_trace),
                messages=messages,
                new_messages=new_messages,
                session_id=session_id,
                drafts=created_drafts,
            )
            if session_id is not None:
                _persist_turn_messages(
                    session_id=session_id,
                    new_messages=new_messages,
                    trace_dicts=run_result.to_trace_dicts(),
                    db_path=db_path,
                )
            return run_result

        for tool_call in raw_tool_calls:
            function = tool_call["function"]
            name = function["name"]
            raw_arguments = function.get("arguments", {})
            _emit_status(TOOL_STATUS_LABELS.get(name, f"正在執行 {name}..."))

            error_text: str | None = None
            parsed_arguments: dict[str, Any] = {}

            try:
                if isinstance(raw_arguments, str):
                    parsed_arguments = json.loads(raw_arguments)
                elif isinstance(raw_arguments, dict):
                    parsed_arguments = raw_arguments
                else:
                    raise TypeError("工具參數必須為 JSON 物件")

                observation = active_registry.execute(
                    name,
                    parsed_arguments,
                    confirmed=name in confirmed_set,
                    context={
                        "session_id": session_id,
                        "db_path": db_path,
                        "raw_user_input": user_input,
                    },
                )
                if isinstance(observation, dict) and observation.get("draft_id"):
                    created_drafts.append(observation)
                if (
                    name == "diagnose_trading_issues"
                    and isinstance(observation, dict)
                    and observation.get("verified_summary_markdown")
                ):
                    verified_diagnosis_md = str(
                        observation["verified_summary_markdown"]
                    )
            except (
                ValueError,
                TypeError,
                KeyError,
                ConfirmationRequiredError,
                json.JSONDecodeError,
            ) as error:
                error_text = f"{type(error).__name__}: {error}"
                observation = {
                    "error": str(error),
                    "error_type": type(error).__name__,
                }

            all_tool_names.append(name)
            step_trace.tool_calls.append(
                ToolCallTrace(
                    name=name,
                    arguments=parsed_arguments,
                    observation=observation,
                    error=error_text,
                )
            )

            tool_message: dict[str, Any] = {
                "role": "tool",
                "tool_name": name,
                "content": json.dumps(observation, ensure_ascii=False),
            }
            messages.append(tool_message)
            new_messages.append(tool_message)

        _emit_status("正在整理回答...")
        steps_trace.append(step_trace)

    raise RuntimeError("Agent 超過最大執行步數")


def print_agent_trace(result: AgentRunResult) -> None:
    """Print structured execution trace to stdout for CLI and benchmark compatibility."""
    for step in result.steps:
        print(f"\n[Agent Step {step.step}] 呼叫 Qwen3")
        for call in step.tool_calls:
            print(f"[Tool Call] {call.name}")
            print(f"[Arguments] {call.arguments}")
            print(f"[Observation] {call.observation}")
    print(f"\n[Final Answer]\n{result.answer}")


def run_agent(
    user_input: str,
    *,
    history: list[dict[str, Any]] | None = None,
    verbose: bool = True,
    **kwargs: Any,
) -> str:
    """Run one Agent turn and return the final answer string (CLI/benchmark compatible)."""
    result = execute_agent(user_input, history=history, **kwargs)
    if verbose:
        print_agent_trace(result)
    return result.answer


if __name__ == "__main__":
    question = input("請輸入交易問題：")
    run_agent(question)
