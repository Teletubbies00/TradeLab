import sqlite3
from datetime import date as Date
from pathlib import Path
from typing import Any

from app.database import get_connection, get_db_path
from app.tools.registry import ToolSpec


def calculate_win_rate(wins: int, total: int) -> dict[str, Any]:
    """Calculate win rate percentage from explicit wins and total trade counts."""
    if isinstance(wins, bool) or isinstance(total, bool):
        raise ValueError("交易筆數必須是整數")

    if not isinstance(wins, int) or not isinstance(total, int):
        raise ValueError("交易筆數必須是整數")

    if total <= 0:
        raise ValueError("總交易筆數必須大於 0")

    if wins < 0 or wins > total:
        raise ValueError("獲勝筆數必須介於 0 與總交易筆數之間")

    return {
        "wins": wins,
        "total": total,
        "win_rate": round(wins / total * 100, 2),
    }


def get_trade_statistics(
    symbol: str | None = None,
    date: str | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query trade statistics from SQLite with optional symbol and exit date filters."""
    db_path = (_context or {}).get("db_path")
    resolved_db_name = Path(get_db_path(db_path)).name
    conditions: list[str] = []
    parameters: list[Any] = []

    if symbol is not None:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("商品代碼必須是非空字串")

        symbol = symbol.strip().upper()
        conditions.append("symbol = ?")
        parameters.append(symbol)

    if date is not None:
        if not isinstance(date, str):
            raise ValueError("日期必須使用 YYYY-MM-DD 格式")

        try:
            parsed_date = Date.fromisoformat(date)
            if parsed_date.isoformat() != date:
                raise ValueError()
        except ValueError as error:
            raise ValueError("日期必須使用 YYYY-MM-DD 格式") from error

        conditions.append("substr(exit_time, 1, 10) = ?")
        parameters.append(date)

    sql = """
        SELECT
            COUNT(*) AS total,
            COALESCE(SUM(
                CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END
            ), 0) AS wins,
            COALESCE(SUM(
                CASE WHEN net_pnl < 0 THEN 1 ELSE 0 END
            ), 0) AS losses,
            COALESCE(SUM(
                CASE WHEN net_pnl = 0 THEN 1 ELSE 0 END
            ), 0) AS breakeven,
            COALESCE(SUM(net_pnl), 0) AS net_pnl
        FROM trades
    """

    if conditions:
        sql += " WHERE " + " AND ".join(conditions)

    try:
        connection = get_connection(db_path=db_path, readonly=True)
        try:
            row = connection.execute(sql, parameters).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise ValueError(f"交易資料庫查詢失敗：{error}") from error

    total = row["total"]
    wins = row["wins"]

    return {
        "db_source": resolved_db_name,
        "symbol": symbol,
        "date": date,
        "has_data": total > 0,
        "total": total,
        "wins": wins,
        "losses": row["losses"],
        "breakeven": row["breakeven"],
        "net_pnl": round(row["net_pnl"], 2),
        "win_rate": round(wins / total * 100, 2) if total > 0 else None,
        "unit_note": "net_pnl 為無單位原始數值，回答時請直接呈現數字，勿自行加上美元、元或點等單位。",
    }


TRADE_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="calculate_win_rate",
        description=(
            "根據使用者明確提供的獲利筆數與總交易筆數計算勝率。"
            "只有兩個數值皆已明確提供時才能呼叫。"
            "不得猜測、推論或自行補齊缺少的數值。"
            "缺少任何必要數值時，不得呼叫此工具，"
            "必須先詢問使用者。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "wins": {
                    "type": "integer",
                    "description": "獲利交易筆數",
                },
                "total": {
                    "type": "integer",
                    "description": "總交易筆數",
                },
            },
            "required": ["wins", "total"],
        },
        handler=calculate_win_rate,
        requires_confirmation=False,
    ),
    ToolSpec(
        name="get_trade_statistics",
        description=(
            "查詢使用者已儲存在交易資料庫中的交易紀錄，"
            "取得交易筆數、獲利筆數、虧損筆數、"
            "損益兩平筆數、總淨損益及勝率。"
            "可依商品代碼與出場日期篩選。"
            "若未指定篩選條件，則查詢所有交易紀錄。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": (
                        "選填，交易商品代碼，例如 MNQ、MGC、ES。"
                        "未指定時省略此參數。"
                    ),
                },
                "date": {
                    "type": "string",
                    "description": (
                        "選填，交易出場日期，格式 YYYY-MM-DD。"
                        "未指定時省略此參數。"
                    ),
                },
            },
            "required": [],
        },
        handler=get_trade_statistics,
        requires_confirmation=False,
        pass_context=True,
    ),
]
