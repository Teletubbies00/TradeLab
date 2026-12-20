from app.tools.analytics_tools import (
    ANALYTICS_TOOL_SPECS,
    analyze_journal_behavior,
    analyze_trade_performance,
    diagnose_trading_issues,
)
from app.tools.journal_tools import (
    JOURNAL_TOOL_SPECS,
    prepare_trade_journal,
    query_trade_journals,
    search_candidate_trades,
)
from app.tools.market_tools import (
    MARKET_TOOL_SPECS,
    compare_backtest_runs,
    list_ohlcv_datasets,
    query_backtest_runs,
    run_fvg_backtest,
    run_fvg_research,
)
from app.tools.monitor_tools import (
    MONITOR_TOOL_SPECS,
    prepare_alert_rule,
    query_alert_history,
    query_monitor_rules_and_status,
)
from app.tools.registry import (
    ConfirmationRequiredError,
    ToolParameterValidationError,
    ToolRegistry,
    ToolSpec,
)
from app.tools.strategy_tools import (
    STRATEGY_TOOL_SPECS,
    get_strategy_note_detail,
    prepare_strategy_note,
    prepare_strategy_update,
    query_strategy_notes,
)
from app.tools.trade_tools import (
    TRADE_TOOL_SPECS,
    calculate_win_rate,
    get_trade_statistics,
)


def create_default_registry() -> ToolRegistry:
    """Create a ToolRegistry populated with all TradeLab tools."""
    registry = ToolRegistry()
    for spec in [
        *TRADE_TOOL_SPECS,
        *JOURNAL_TOOL_SPECS,
        *ANALYTICS_TOOL_SPECS,
        *STRATEGY_TOOL_SPECS,
        *MARKET_TOOL_SPECS,
        *MONITOR_TOOL_SPECS,
    ]:
        registry.register(spec)
    return registry


__all__ = [
    "ConfirmationRequiredError",
    "ToolRegistry",
    "ToolSpec",
    "analyze_journal_behavior",
    "analyze_trade_performance",
    "calculate_win_rate",
    "create_default_registry",
    "diagnose_trading_issues",
    "get_strategy_note_detail",
    "get_trade_statistics",
    "list_ohlcv_datasets",
    "prepare_strategy_note",
    "prepare_strategy_update",
    "prepare_trade_journal",
    "query_backtest_runs",
    "query_strategy_notes",
    "query_trade_journals",
    "run_fvg_backtest",
    "run_fvg_research",
    "search_candidate_trades",
]
