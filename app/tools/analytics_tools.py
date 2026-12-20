import re
from typing import Any

from app.services.analytics_service import (
    analyze_journal_behavior as svc_analyze_journal_behavior,
    build_diagnosis_context as svc_build_diagnosis_context,
    get_performance_analysis as svc_get_performance_analysis,
)
from app.tools.registry import ToolSpec


def analyze_trade_performance(
    symbol: str | None = None,
    side: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    timezone_offset_hours: float | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute objective trade metrics across symbol, side, and entry hour."""
    ctx = _context or {}
    db_path = ctx.get("db_path")
    raw_input = (ctx.get("raw_user_input") or "").strip()
    eff_tz = timezone_offset_hours
    if raw_input and eff_tz is not None and not re.search(
        r"(時區|utc|gmt|台北|台灣|taipei|\+\s*8)", raw_input, re.IGNORECASE
    ):
        eff_tz = None
    return svc_get_performance_analysis(
        symbol=symbol,
        side=side,
        date_from=date_from,
        date_to=date_to,
        timezone_offset_hours=eff_tz,
        db_path=db_path,
    )


def analyze_journal_behavior(
    symbol: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze subjective trade journals, recurring mistakes, and rule compliance metrics."""
    db_path = (_context or {}).get("db_path")
    return svc_analyze_journal_behavior(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )


def diagnose_trading_issues(
    symbol: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    timezone_offset_hours: float | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Combine objective trade metrics and subjective journal evidence for personalized diagnosis."""
    ctx = _context or {}
    db_path = ctx.get("db_path")
    raw_input = (ctx.get("raw_user_input") or "").strip()

    # Guard against LLM hallucinating date_from/date_to or symbol when user asked broadly
    eff_date_from = date_from
    eff_date_to = date_to
    eff_symbol = symbol
    eff_tz = timezone_offset_hours
    if raw_input:
        has_date_mention = bool(
            re.search(
                r"(\d{4}[-/年]\d{1,2}|\d{1,2}月|今天|今日|本週|本月|昨天|去年|今年|最近\d+|近\d+)",
                raw_input,
            )
        )
        if not has_date_mention:
            eff_date_from = None
            eff_date_to = None
        if eff_symbol and eff_symbol.strip().upper() not in raw_input.upper():
            eff_symbol = None
        if eff_tz is not None and not re.search(r"(時區|utc|gmt|台北|台灣|taipei|\+\s*8)", raw_input, re.IGNORECASE):
            eff_tz = None

    return svc_build_diagnosis_context(
        symbol=eff_symbol,
        date_from=eff_date_from,
        date_to=eff_date_to,
        timezone_offset_hours=eff_tz,
        db_path=db_path,
    )


ANALYTICS_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="analyze_trade_performance",
        description=(
            "計算進階客觀交易績效指標，包含勝率、總淨損益、平均獲利、平均虧損、"
            "期望值（expectancy）、Profit Factor、最大回撤、最大連續勝敗筆數，"
            "以及依商品、多空方向、進場小時之分組統計。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "side": {"type": "string", "description": "選填，LONG 或 SHORT"},
                "date_from": {"type": "string", "description": "選填，起始出場日期 YYYY-MM-DD"},
                "date_to": {"type": "string", "description": "選填，結束出場日期 YYYY-MM-DD"},
                "timezone_offset_hours": {"type": "number", "description": "選填，分析時區位移小時數"},
            },
            "required": [],
        },
        handler=analyze_trade_performance,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="analyze_journal_behavior",
        description=(
            "分析主觀交易日誌行為統計，包含常見交易錯誤排行、策略與情緒分佈、"
            "遵守與未遵守交易規則的績效比較，以及連續虧損後的日誌行為。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "date_from": {"type": "string", "description": "選填；若使用者未明確指定起始日期請省略，勿自行猜測日期"},
                "date_to": {"type": "string", "description": "選填；若使用者未明確指定結束日期請省略，勿自行猜測日期"},
            },
            "required": [],
        },
        handler=analyze_journal_behavior,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="diagnose_trading_issues",
        description=(
            "結合客觀交易績效與主觀交易日誌證據，產生個人化交易問題診斷所需之完整數據、"
            "樣本涵蓋率、資料充足度警告與統計限制。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "date_from": {"type": "string", "description": "選填；若使用者未明確指定起始日期請省略，勿自行猜測日期"},
                "date_to": {"type": "string", "description": "選填；若使用者未明確指定結束日期請省略，勿自行猜測日期"},
                "timezone_offset_hours": {"type": "number", "description": "選填，分析時區位移小時數"},
            },
            "required": [],
        },
        handler=diagnose_trading_issues,
        requires_confirmation=False,
        pass_context=True,
    ),
]
