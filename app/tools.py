def calculate_win_rate(wins: int, total: int) -> dict:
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
        "win_rate": round(wins / total * 100, 2)
    }


def get_trade_statistics(symbol=None, date=None):
    import sqlite3
    from datetime import date as Date
    from app.database import DB_PATH

    conditions = []
    parameters = []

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

        except ValueError:
            raise ValueError("日期必須使用 YYYY-MM-DD 格式")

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
        connection = sqlite3.connect(
            DB_PATH.resolve().as_uri() + "?mode=ro",
            uri=True
        )

        connection.row_factory = sqlite3.Row

        try:
            row = connection.execute(
                sql, parameters
            ).fetchone()
        finally:
            connection.close()

    except sqlite3.Error as error:
        raise ValueError(
            f"交易資料庫查詢失敗：{error}"
        ) from error

    total = row["total"]
    wins = row["wins"]

    return {
        "symbol": symbol,
        "date": date,
        "has_data": total > 0,
        "total": total,
        "wins": wins,
        "losses": row["losses"],
        "breakeven": row["breakeven"],
        "net_pnl": round(row["net_pnl"], 2),
        "win_rate": (
            round(wins / total * 100, 2)
            if total > 0 else None
        )
    }
