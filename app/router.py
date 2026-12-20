"""Deterministic Intent Router & Tool Subset Selection for TradeLab Agent."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class RouteDecision:
    intents: list[str]
    selected_tools: list[str]
    inherited_from_history: bool
    reason: str
    prompt_hint: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


INTENT_TOOLS: dict[str, list[str]] = {
    "basic_calc": ["calculate_win_rate"],
    "trade_stats": ["get_trade_statistics", "analyze_trade_performance"],
    "diagnosis": [
        "diagnose_trading_issues",
        "analyze_trade_performance",
        "analyze_journal_behavior",
        "get_trade_statistics",
    ],
    "journal": [
        "prepare_trade_journal",
        "query_trade_journals",
        "search_candidate_trades",
    ],
    "strategy": [
        "query_strategy_notes",
        "get_strategy_note_detail",
        "prepare_strategy_note",
        "prepare_strategy_update",
    ],
    "market_data": ["list_ohlcv_datasets"],
    "fvg_research": ["list_ohlcv_datasets", "run_fvg_research"],
    "backtest": ["list_ohlcv_datasets", "run_fvg_backtest", "query_backtest_runs", "compare_backtest_runs"],
    "monitor": [
        "query_monitor_rules_and_status",
        "query_alert_history",
        "prepare_alert_rule",
    ],
    "general_chat": [],
    "draft_action": [],
    "uncertain_clarify": [
        "get_trade_statistics",
        "query_trade_journals",
        "query_strategy_notes",
        "list_ohlcv_datasets",
        "query_monitor_rules_and_status",
    ],
}

TOOL_TO_INTENT: dict[str, str] = {
    "calculate_win_rate": "basic_calc",
    "get_trade_statistics": "trade_stats",
    "analyze_trade_performance": "trade_stats",
    "diagnose_trading_issues": "diagnosis",
    "analyze_journal_behavior": "diagnosis",
    "prepare_trade_journal": "journal",
    "query_trade_journals": "journal",
    "search_candidate_trades": "journal",
    "prepare_strategy_note": "strategy",
    "prepare_strategy_update": "strategy",
    "query_strategy_notes": "strategy",
    "get_strategy_note_detail": "strategy",
    "list_ohlcv_datasets": "market_data",
    "run_fvg_research": "fvg_research",
    "run_fvg_backtest": "backtest",
    "query_backtest_runs": "backtest",
    "compare_backtest_runs": "backtest",
    "query_monitor_rules_and_status": "monitor",
    "query_alert_history": "monitor",
    "prepare_alert_rule": "monitor",
}

INTENT_HINTS: dict[str, str] = {
    "basic_calc": "若使用者提供獲利筆數與總交易筆數計算勝率，務必呼叫 calculate_win_rate；缺少任一數字時請直接詢問，不得猜測或填入相同數字。",
    "trade_stats": "查詢已儲存交易紀錄（筆數、總淨損益、勝率、商品或日期篩選）請呼叫 get_trade_statistics；進階指標（期望值、Profit Factor、回撤、時段）請呼叫 analyze_trade_performance。",
    "diagnosis": "個人化診斷必須呼叫 diagnose_trading_issues 同時取得客觀交易統計與主觀交易日誌（不可只查詢客觀統計而忽略日誌，亦不可只沿用前文舊結論）。回答須明確區分：1. 實際交易統計、2. 使用者自述、3. 有證據支持的觀察、4. 尚未驗證的推測、5. 資料限制；不得混用整體與分組統計。",
    "journal": "記錄或查詢主觀交易日誌請使用 prepare_trade_journal / query_trade_journals / search_candidate_trades；不可將未知狀態視為未遵守規則。",
    "strategy": "查詢或整理策略研究想法請使用 query_strategy_notes / get_strategy_note_detail / prepare_strategy_note / prepare_strategy_update；FVG 指 Fair Value Gap。",
    "market_data": "查詢已匯入之 OHLCV 行情資料集與可用時間範圍請呼叫 list_ohlcv_datasets。",
    "fvg_research": "執行 FVG 型態統計研究請先確認資料集（list_ohlcv_datasets）並呼叫 run_fvg_research；無資料時明確回報。",
    "backtest": "執行或查詢 FVG 策略回測請使用 list_ohlcv_datasets / run_fvg_backtest / query_backtest_runs；若使用者要求比較前述或歷史回測結果，必須呼叫 compare_backtest_runs（嚴禁憑記憶抄寫前文數值）；無行情資料時不得捏造回測結果。",
    "monitor": "查詢或建立市場監控規則草稿請使用 query_monitor_rules_and_status / query_alert_history / prepare_alert_rule；建立草稿須由使用者確認。",
    "uncertain_clarify": "若使用者需求不明確或缺少關鍵參數，請先禮貌澄清；必要時僅可使用唯讀查詢工具。",
}

_GREETING_RE = re.compile(
    r"^\s*(你好|您好|哈囉|嗨|早安|午安|晚安|謝謝|感謝|hi|hello|hey|thanks|你是誰|你能做什麼)[\s！!？?。.]*$",
    re.IGNORECASE,
)

_DB_SCOPE_RE = re.compile(
    r"(交易紀錄|我的交易|資料庫|所有交易|全部交易|總淨損益|總損益|整體勝率|淨損益|損益|pnl|"
    r"商品|績效|平均獲利|平均虧損|期望值|expectancy|profit\s*factor|最大回撤|drawdown|"
    r"連勝|連敗|時段|每小時|多單|空單|多空|mnq|mgc|es|nq|mes|ym|cl|gc|aapl|tsla|\d{4}[-/年]\d{1,2})",
    re.IGNORECASE,
)

_WIN_RATE_RE = re.compile(r"(勝率|win\s*rate|winrate)", re.IGNORECASE)
_TRADE_STATS_RE = re.compile(
    r"(交易紀錄|幾筆|筆數|總淨損益|總損益|淨損益|損益|績效|整體勝率|平均獲利|平均虧損|"
    r"期望值|expectancy|profit\s*factor|回撤|drawdown|連勝|連敗|時段|每小時|多空)",
    re.IGNORECASE,
)
_DIAGNOSIS_RE = re.compile(
    r"(診斷|問題出在哪|為什麼虧|執行問題|策略問題|最常犯|常犯.*錯|規則.*績效|遵守.*未遵守|"
    r"連續虧損後|行為分析|研究方向|值得.*研究|紀律問題|改進方向|結合.*交易.*日誌|"
    r"diagnos|mistake|discipline)",
    re.IGNORECASE,
)
_JOURNAL_RE = re.compile(
    r"(日誌|日記|反思|檢討|記錄.*(交易|反思|檢討|情緒)|寫一篇.*(日誌|反思|檢討)|"
    r"報復性|情緒|fomo|提前進場|沒等.*訊號|沒有遵守|遵守.*規則|關聯.*交易|journal|reflection)",
    re.IGNORECASE,
)
_STRATEGY_RE = re.compile(
    r"(策略假設|尚未驗證.*(策略|假設)|策略知識庫|策略筆記|研究筆記|筆記|策略研究|研究想法|"
    r"研究假設|研究紀錄|研究狀態|策略內容|待驗證|知識庫|更新.*研究|之前關於|過去關於|"
    r"之前寫過|過去寫過|找出.*研究|strategy\s*note|hypothesis|idea)",
    re.IGNORECASE,
)
_MARKET_DATA_RE = re.compile(
    r"(行情資料|ohlcv|k\s*線資料|資料集|dataset|有哪些行情|可用時間範圍)",
    re.IGNORECASE,
)
_FVG_RESEARCH_RE = re.compile(
    r"(fvg|fair\s*value\s*gap).*(歷史回補|回補情況|回補率|觸及率|統計|觀察期限|mfe|mae|fill|幾根\s*k|型態研究|型態統計)|"
    r"(回補率|觸及率|型態研究|型態統計|歷史回補)",
    re.IGNORECASE,
)
_BACKTEST_RE = re.compile(
    r"(回測|backtest|測試.*(fvg|fair\s*value\s*gap|回踩|策略)|比較.*(回測|結果)|兩次回測)",
    re.IGNORECASE,
)
_DRAFT_ACTION_RE = re.compile(
    r"(把剛剛.*草稿.*(確認|儲存)|確認儲存.*草稿|儲存剛剛.*草稿|幫我確認.*草稿)",
    re.IGNORECASE,
)
_DRAFT_NEGATION_RE = re.compile(
    r"(不要確認|不確認|暫時不要|先不要|保留草稿|先保留|別確認|不要儲存|先不儲存|幫我記錄|記錄一篇|寫一篇)",
    re.IGNORECASE,
)
_MONITOR_RE = re.compile(
    r"(監控|telegram|通知歷史|警報|alert|notify|通知我|輪詢|背景監控|monitor)",
    re.IGNORECASE,
)
_FOLLOWUP_RE = re.compile(
    r"(那它|那這|那\s*[a-z0-9]+|它的|這個|改成|換成|再幫我|還有|另外|一樣|同樣|那多單|那空單|勝率是多少)",
    re.IGNORECASE,
)
_WRITE_DRAFT_RE = re.compile(
    r"(記錄|寫一篇|新增|建立|保存|更新|修改|幫我記|幫我寫|幫我建|設定監控|幫我監控|開啟監控|啟用監控|通知我|備註|草稿|整理.*(日誌|反思|策略|規則))",
    re.IGNORECASE,
)
_DRAFT_PREPARE_TOOLS = {
    "prepare_trade_journal",
    "prepare_strategy_note",
    "prepare_strategy_update",
    "prepare_alert_rule",
}


def _extract_last_tool_intents(history_records: list[dict[str, Any]] | None) -> list[str]:
    if not history_records:
        return []
    for item in reversed(history_records):
        role = item.get("role")
        if role == "tool" and item.get("tool_name"):
            intent = TOOL_TO_INTENT.get(str(item["tool_name"]))
            if intent:
                return [intent]
        if role == "assistant" and item.get("tool_calls"):
            intents: list[str] = []
            for tc in item["tool_calls"]:
                name = tc.get("function", {}).get("name")
                intent = TOOL_TO_INTENT.get(str(name))
                if intent and intent not in intents:
                    intents.append(intent)
            if intents:
                return intents
    return []


def route_intent(
    user_input: str,
    history_records: list[dict[str, Any]] | None = None,
    available_tools: list[str] | None = None,
) -> RouteDecision:
    """Classify user intent(s) and return a focused tool subset."""
    text = (user_input or "").strip()
    matched_intents: list[str] = []
    reasons: list[str] = []
    inherited = False

    if _GREETING_RE.match(text):
        matched_intents = ["general_chat"]
        reasons.append("一般問候或系統介紹對話")
    elif not _DRAFT_NEGATION_RE.search(text) and (
        _DRAFT_ACTION_RE.match(text)
        or (("草稿" in text) and any(k in text for k in ("確認", "儲存")) and len(text) <= 30)
    ):
        matched_intents = ["draft_action"]
        reasons.append("使用者要求確認或儲存草稿（須由後端狀態驗證與介面操作）")
    else:
        has_db_scope = bool(_DB_SCOPE_RE.search(text))

        if _WIN_RATE_RE.search(text) and not has_db_scope:
            matched_intents.append("basic_calc")
            reasons.append("明確詢問勝率計算且未指定資料庫交易範圍")

        if _TRADE_STATS_RE.search(text) or (has_db_scope and _WIN_RATE_RE.search(text)):
            matched_intents.append("trade_stats")
            reasons.append("命中交易紀錄統計或商品/日期績效關鍵字")

        if _DIAGNOSIS_RE.search(text):
            matched_intents.append("diagnosis")
            reasons.append("命中個人化交易問題診斷關鍵字")

        if _STRATEGY_RE.search(text):
            matched_intents.append("strategy")
            reasons.append("命中策略知識庫或研究假設關鍵字")

        if _JOURNAL_RE.search(text):
            # Do not misclassify "記錄一個策略假設" as trade journal
            if not ("strategy" in matched_intents and "日誌" not in text and "反思" not in text):
                matched_intents.append("journal")
                reasons.append("命中交易日誌記錄或查詢關鍵字")

        # If both trade_stats and journal/diagnosis signals appear together (e.g. "結合交易紀錄和交易日誌分析")
        if "trade_stats" in matched_intents and "journal" in matched_intents and "diagnosis" not in matched_intents:
            if not any(k in text for k in ("記錄一篇", "寫一篇", "幫我記")):
                matched_intents.append("diagnosis")
                reasons.append("同時涉及交易紀錄與日誌分析，納入個人化診斷工具")

        if _MARKET_DATA_RE.search(text):
            matched_intents.append("market_data")
            reasons.append("命中 OHLCV 行情資料查詢關鍵字")

        if _FVG_RESEARCH_RE.search(text):
            matched_intents.append("fvg_research")
            reasons.append("命中 FVG 型態統計研究關鍵字")

        if _BACKTEST_RE.search(text):
            matched_intents.append("backtest")
            reasons.append("命中策略回測關鍵字")
            # Avoid polluting pure backtest/comparison turns with real-trade stats tools
            if "trade_stats" in matched_intents and not re.search(r"(真實交易|實際交易|我的交易紀錄)", text):
                matched_intents = [i for i in matched_intents if i != "trade_stats"]

        if _MONITOR_RE.search(text):
            matched_intents.append("monitor")
            reasons.append("命中市場監控或 Telegram 通知關鍵字")

        # Multi-turn context inheritance for follow-ups or short queries
        if not matched_intents or (_FOLLOWUP_RE.search(text) and len(text) <= 40):
            prev_intents = _extract_last_tool_intents(history_records)
            if prev_intents:
                for pi in prev_intents:
                    if pi not in matched_intents:
                        matched_intents.append(pi)
                inherited = True
                reasons.append(f"繼承上一輪對話工具意圖：{', '.join(prev_intents)}")

        if not matched_intents:
            matched_intents = ["uncertain_clarify"]
            reasons.append("意圖尚不明確，提供精簡唯讀查詢工具並優先澄清")

    # Union selected tools while preserving deterministic order
    # Phase A2: Restrict draft-creation tools when user intent is purely read-only query/analysis
    is_write_intent = bool(_WRITE_DRAFT_RE.search(text))
    selected_tools: list[str] = []
    for intent in matched_intents:
        for tool_name in INTENT_TOOLS.get(intent, []):
            if available_tools is not None and tool_name not in available_tools:
                continue
            if not is_write_intent and tool_name in _DRAFT_PREPARE_TOOLS:
                continue
            if tool_name not in selected_tools:
                selected_tools.append(tool_name)

    if not is_write_intent and any(t in INTENT_TOOLS.get("strategy", []) for t in selected_tools):
        reasons.append("純查詢需求，僅提供唯讀工具")

    if "backtest" in matched_intents and re.search(
        r"(比較.*(回測|結果)|兩次回測|前述.*回測)", text, re.IGNORECASE
    ):
        selected_tools = [
            t for t in ("compare_backtest_runs", "query_backtest_runs")
            if available_tools is None or t in available_tools
        ]
        reasons.append("回測比較意圖，僅提供唯讀回測查詢與比較工具")

    hints = [INTENT_HINTS[i] for i in matched_intents if i in INTENT_HINTS]
    prompt_hint = "\n".join(f"- {h}" for h in hints)

    return RouteDecision(
        intents=matched_intents,
        selected_tools=selected_tools,
        inherited_from_history=inherited,
        reason="；".join(reasons),
        prompt_hint=prompt_hint,
    )
