"""Agent tools for market monitoring rules, alert history, and rule drafts."""

from __future__ import annotations

from typing import Any

from app.services.monitor_service import (
    create_alert_rule_draft,
    list_alert_history,
    list_alert_rules,
    monitor_worker,
)
from app.services.telegram_service import check_telegram_status
from app.tools.registry import ToolSpec


def query_monitor_rules_and_status(
    enabled_only: bool = False,
    symbol: str | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query configured market monitoring rules, worker status, and Telegram status."""
    ctx = _context or {}
    db_path = ctx.get("db_path")
    rules = list_alert_rules(enabled_only=bool(enabled_only), symbol=symbol, db_path=db_path)
    worker_status = monitor_worker.get_status() if db_path is None else {
        "running": monitor_worker.is_running(),
        "total_rules": len(rules),
        "enabled_rules": sum(1 for r in rules if r["enabled"]),
        "telegram": check_telegram_status(),
    }
    return {
        "worker_status": worker_status,
        "count": len(rules),
        "rules": rules,
    }


def query_alert_history(
    rule_id: int | None = None,
    symbol: str | None = None,
    status: str | None = None,
    limit: int = 20,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query FVG pattern alert notification history."""
    ctx = _context or {}
    db_path = ctx.get("db_path")
    alerts = list_alert_history(
        rule_id=rule_id,
        symbol=symbol,
        status=status,
        limit=limit,
        db_path=db_path,
    )
    return {
        "count": len(alerts),
        "alerts": alerts,
    }


def prepare_alert_rule(
    symbol: str,
    timeframe: str = "15m",
    direction: str = "ALL",
    feed_type: str = "yahoo_finance",
    notify_channel: str = "telegram",
    name: str | None = None,
    min_size: float = 0.0,
    poll_interval_seconds: int = 60,
    source_ref: str = "",
    raw_text: str = "",
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prepare a pending market monitor alert rule draft requiring user confirmation."""
    ctx = _context or {}
    session_id = ctx.get("session_id")
    db_path = ctx.get("db_path")
    if not session_id:
        raise ValueError("缺少 session_id，無法建立監控規則草稿。")

    exact_raw = (ctx.get("raw_user_input") or "").strip() or raw_text or f"監控 {symbol} {timeframe} FVG"
    clean_symbol = (symbol or "").strip().upper()
    clean_dir = (direction or "ALL").strip().upper()
    dir_label = {"LONG": "多頭", "SHORT": "空頭", "ALL": "雙向"}.get(clean_dir, clean_dir)
    rule_name = (name or "").strip() or f"{clean_symbol} {timeframe} {dir_label} FVG 監控"

    draft = create_alert_rule_draft(
        session_id=session_id,
        raw_text=exact_raw,
        name=rule_name,
        symbol=clean_symbol,
        timeframe=timeframe,
        feed_type=feed_type,
        source_ref=source_ref,
        direction=clean_dir,
        min_size=min_size,
        poll_interval_seconds=poll_interval_seconds,
        notify_channel=notify_channel,
        enabled=True,
        db_path=db_path,
    )
    return {
        "status": "pending_confirmation",
        "message": "已建立市場監控規則草稿，需由使用者確認後才會正式啟用。",
        **draft,
    }


MONITOR_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="query_monitor_rules_and_status",
        description="查詢市場監控規則列表、背景監控服務狀態與 Telegram 通知連線狀態。",
        parameters={
            "type": "object",
            "properties": {
                "enabled_only": {"type": "boolean", "description": "是否僅列出已啟用的規則"},
                "symbol": {"type": "string", "description": "選填，依商品代碼篩選（如 MNQ、NQ=F）"},
            },
        },
        handler=query_monitor_rules_and_status,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="query_alert_history",
        description="查詢 FVG 型態通知歷史紀錄（區分 sent、simulated、failed、delivery_unknown 與是否為回放）。",
        parameters={
            "type": "object",
            "properties": {
                "rule_id": {"type": "integer", "description": "選填，依監控規則 ID 篩選"},
                "symbol": {"type": "string", "description": "選填，依商品代碼篩選"},
                "status": {"type": "string", "description": "選填，狀態篩選：sent、simulated、failed、delivery_unknown"},
                "limit": {"type": "integer", "description": "選填，最多回傳筆數（預設 20）"},
            },
        },
        handler=query_alert_history,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="prepare_alert_rule",
        description=(
            "根據使用者自然語言需求建立「待確認的市場監控規則草稿」，不會直接寫入或啟動監控。"
            "支援 FVG 型態監控（LONG/SHORT/ALL），來源可選 yahoo_finance、polling_csv 或 replay。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "必填，商品代碼（如 MNQ、NQ=F、AAPL）"},
                "timeframe": {"type": "string", "description": "K 線週期：1m、5m、15m、30m、1h、4h、1d（預設 15m）"},
                "direction": {"type": "string", "description": "FVG 方向：LONG（多頭）、SHORT（空頭）、ALL（雙向，預設 ALL）"},
                "feed_type": {"type": "string", "description": "行情來源：yahoo_finance、polling_csv、replay（預設 yahoo_finance）"},
                "notify_channel": {"type": "string", "description": "通知方式：telegram 或 simulated（預設 telegram）"},
                "name": {"type": "string", "description": "選填，監控規則名稱"},
                "min_size": {"type": "number", "description": "選填，最小 FVG 區間大小（預設 0）"},
                "poll_interval_seconds": {"type": "integer", "description": "選填，輪詢間隔秒數（預設 60，最小 5）"},
                "source_ref": {"type": "string", "description": "選填，CSV 路徑或回放資料集 ID"},
                "raw_text": {"type": "string", "description": "選填，使用者原始需求"},
            },
            "required": ["symbol"],
        },
        handler=prepare_alert_rule,
        requires_confirmation=False,
        pass_context=True,
    ),
]
