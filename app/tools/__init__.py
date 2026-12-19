from app.tools.registry import ConfirmationRequiredError, ToolRegistry, ToolSpec
from app.tools.trade_tools import (
    TRADE_TOOL_SPECS,
    calculate_win_rate,
    get_trade_statistics,
)


def create_default_registry() -> ToolRegistry:
    """Create a ToolRegistry populated with the default TradeLab tools."""
    registry = ToolRegistry()
    for spec in TRADE_TOOL_SPECS:
        registry.register(spec)
    return registry


__all__ = [
    "ConfirmationRequiredError",
    "ToolRegistry",
    "ToolSpec",
    "calculate_win_rate",
    "create_default_registry",
    "get_trade_statistics",
]
