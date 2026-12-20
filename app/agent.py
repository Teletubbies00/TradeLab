import json
import os
import sqlite3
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
    "你是 TradeLab AI Agent，使用繁體中文回答。\n"
    "【基本工具與參數規則】\n"
    "1. 呼叫任何工具前，必須先確認必要參數是否有明確依據；交易總筆數不代表獲利筆數，若只知道其中一個數值，另一個數值仍然是未知的，不得自行猜測或填入相同數字，必須直接詢問使用者。\n"
    "2. 若使用者明確提供「獲利筆數」與「總交易筆數」要求算勝率，必須呼叫 calculate_win_rate。\n"
    "3. 若使用者詢問已儲存的交易筆數、總淨損益、整體勝率或特定商品/單日績效，必須呼叫 get_trade_statistics（未指定篩選條件時省略參數；日期以出場日期為準；has_data 為 false 時明確告知無紀錄，不得捏造）。\n"
    "4. net_pnl、總淨損益、平均獲利/虧損與最大回撤皆為無單位原始數值，回答時直接呈現數字，嚴禁自行加上「美元」、「USD」、「元」或「點」。\n\n"
    "【日誌、診斷、策略與回測規則】\n"
    "5. 記錄交易日誌時呼叫 prepare_trade_journal（若未表示不關聯可先呼叫 search_candidate_trades），區分操作指令與交易事實，未提及欄位留空，followed_rules 未明確提及設為 unknown。查詢日誌用 query_trade_journals。\n"
    "6. 進階績效（期望值、Profit Factor、最大回撤、時段）用 analyze_trade_performance；錯誤與規則比較用 analyze_journal_behavior；綜合診斷用 diagnose_trading_issues。\n"
    "7. 診斷回答須優先呈現工具回傳的 verified_summary_markdown 數值，區分客觀事實、自述原因與待驗證假設；不將相關性宣稱為因果，不因少數獲利交易宣稱策略成功。\n"
    "8. 記錄策略研究想法用 prepare_strategy_note / prepare_strategy_update；查詢過去研究想法用 query_strategy_notes / get_strategy_note_detail（查無紀錄不得捏造）。FVG 指 Fair Value Gap。\n"
    "9. 行情與回測用 list_ohlcv_datasets、run_fvg_research、run_fvg_backtest、query_backtest_runs；缺少行情資料須明確告知，不得捏造回測結果。\n"
    "10. 市場監控與通知用 query_monitor_rules_and_status、query_alert_history、prepare_alert_rule；建立監控規則僅能產生草稿由使用者確認，不得直接寫入或觸發下單。"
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
    verified_market_mds: list[str] = []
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
        "list_ohlcv_datasets": "正在查詢 OHLCV 行情資料...",
        "run_fvg_research": "正在執行 FVG 型態統計研究...",
        "run_fvg_backtest": "正在執行 FVG 策略回測...",
        "query_backtest_runs": "正在查詢歷史回測紀錄...",
        "query_monitor_rules_and_status": "正在查詢市場監控規則與狀態...",
        "query_alert_history": "正在查詢型態通知歷史...",
        "prepare_alert_rule": "正在整理市場監控規則草稿...",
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
            if verified_market_mds:
                prefix_parts = [
                    md for md in verified_market_mds
                    if md.splitlines()[0] not in answer
                ]
                if prefix_parts:
                    answer = "\n\n".join(prefix_parts) + f"\n\n---\n\n{answer}"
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
                if isinstance(observation, dict):
                    for md_key in ("verified_research_markdown", "verified_backtest_markdown"):
                        if observation.get(md_key):
                            verified_market_mds.append(str(observation[md_key]))
            except (
                ValueError,
                TypeError,
                KeyError,
                sqlite3.Error,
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
