import csv
import io
import math
from datetime import date as Date
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection
from app.import_trades import (
    ALL_COLUMNS,
    REQUIRED_COLUMNS,
    trade_fingerprint,
    validate_row,
)

MAX_CSV_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB

ALLOWED_SORT_COLUMNS: dict[str, str] = {
    "id": "id",
    "symbol": "symbol",
    "side": "side",
    "entry_time": "entry_time",
    "exit_time": "exit_time",
    "quantity": "quantity",
    "entry_price": "entry_price",
    "exit_price": "exit_price",
    "net_pnl": "net_pnl",
}

ALLOWED_SORT_DIRS: dict[str, str] = {
    "asc": "ASC",
    "desc": "DESC",
}


def _parse_and_validate_csv(csv_text: str) -> list[dict[str, Any]]:
    """Parse and validate CSV text using the canonical import_trades rules."""
    if not csv_text or not csv_text.strip():
        raise ValueError("CSV 內容不能為空")

    # Strip UTF-8 BOM if present
    cleaned = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned))

    if not reader.fieldnames:
        raise ValueError("CSV 沒有標題列")

    missing = [
        column for column in REQUIRED_COLUMNS
        if column not in reader.fieldnames
    ]
    if missing:
        raise ValueError(f"CSV 缺少必要欄位：{missing}")

    trades: list[dict[str, Any]] = []
    for line_number, row in enumerate(reader, start=2):
        if None in row:
            raise ValueError(f"CSV 第 {line_number} 行：欄位數量過多")
        trades.append(validate_row(row, line_number))

    if not trades:
        raise ValueError("CSV 沒有交易資料")

    return trades


def preview_csv_content(
    csv_text: str,
    db_path: str | Path | None = None,
    preview_limit: int = 50,
) -> dict[str, Any]:
    """Validate CSV and check duplicates against SQLite without modifying the database."""
    trades = _parse_and_validate_csv(csv_text)

    existing_fingerprints: set[str] = set()
    try:
        with open_connection(db_path=db_path, readonly=True) as connection:
            has_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='trade_import_keys'"
            ).fetchone()
            if has_table:
                rows = connection.execute(
                    "SELECT fingerprint FROM trade_import_keys"
                ).fetchall()
                existing_fingerprints = {row["fingerprint"] for row in rows}
    except Exception:
        # If DB does not exist yet during preview, treat all valid rows as new
        existing_fingerprints = set()

    seen_in_file: set[str] = set()
    new_count = 0
    duplicate_count = 0
    preview_rows: list[dict[str, Any]] = []

    for idx, trade in enumerate(trades):
        fp = trade_fingerprint(trade)
        is_dup = fp in existing_fingerprints or fp in seen_in_file
        if is_dup:
            duplicate_count += 1
        else:
            new_count += 1
            seen_in_file.add(fp)

        if idx < preview_limit:
            preview_rows.append({**trade, "is_duplicate": is_dup})

    return {
        "total_rows": len(trades),
        "new_rows": new_count,
        "duplicate_rows": duplicate_count,
        "preview_rows": preview_rows,
        "truncated": len(trades) > preview_limit,
    }


def import_csv_content(
    csv_text: str,
    db_path: str | Path | None = None,
) -> dict[str, int]:
    """Re-validate CSV on backend and insert non-duplicate trades into SQLite."""
    trades = _parse_and_validate_csv(csv_text)
    initialize_database(db_path=db_path, quiet=True)

    inserted = 0
    skipped = 0

    with open_connection(db_path=db_path) as connection:
        for trade in trades:
            fingerprint = trade_fingerprint(trade)
            existing = connection.execute(
                "SELECT 1 FROM trade_import_keys WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
            if existing:
                skipped += 1
                continue

            cursor = connection.execute(
                """
                INSERT INTO trades (
                    symbol, side, entry_time, exit_time,
                    quantity, entry_price, exit_price, net_pnl, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tuple(trade[column] for column in ALL_COLUMNS),
            )
            connection.execute(
                """
                INSERT INTO trade_import_keys (fingerprint, trade_id)
                VALUES (?, ?)
                """,
                (fingerprint, cursor.lastrowid),
            )
            inserted += 1

    return {
        "total_rows": len(trades),
        "inserted": inserted,
        "skipped_duplicates": skipped,
    }


def _validate_iso_date(date_str: str, field_name: str) -> str:
    try:
        parsed = Date.fromisoformat(date_str)
        if parsed.isoformat() != date_str:
            raise ValueError()
        return date_str
    except ValueError as error:
        raise ValueError(f"{field_name} 必須使用 YYYY-MM-DD 格式") from error


def query_trades(
    *,
    symbol: str | None = None,
    side: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: str = "exit_time",
    sort_dir: str = "desc",
    page: int = 1,
    page_size: int = 20,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Query trades with parameterized filters, allowlisted sorting, and pagination."""
    if sort_by not in ALLOWED_SORT_COLUMNS:
        raise ValueError(f"不支援的排序欄位：{sort_by}")
    sort_dir_lower = (sort_dir or "desc").lower()
    if sort_dir_lower not in ALLOWED_SORT_DIRS:
        raise ValueError(f"不支援的排序方向：{sort_dir}")

    if page < 1:
        raise ValueError("頁碼必須大於或等於 1")
    if page_size < 1 or page_size > 100:
        raise ValueError("每頁筆數必須介於 1 與 100 之間")

    conditions: list[str] = []
    params: list[Any] = []

    if symbol is not None and symbol.strip():
        conditions.append("symbol = ?")
        params.append(symbol.strip().upper())

    if side is not None and side.strip():
        clean_side = side.strip().upper()
        if clean_side not in ("LONG", "SHORT"):
            raise ValueError("side 必須是 LONG 或 SHORT")
        conditions.append("side = ?")
        params.append(clean_side)

    if date_from is not None and date_from.strip():
        clean_from = _validate_iso_date(date_from.strip(), "起始日期")
        conditions.append("substr(exit_time, 1, 10) >= ?")
        params.append(clean_from)

    if date_to is not None and date_to.strip():
        clean_to = _validate_iso_date(date_to.strip(), "結束日期")
        conditions.append("substr(exit_time, 1, 10) <= ?")
        params.append(clean_to)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    order_col = ALLOWED_SORT_COLUMNS[sort_by]
    order_dir = ALLOWED_SORT_DIRS[sort_dir_lower]

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        count_row = connection.execute(
            f"SELECT COUNT(*) AS cnt FROM trades {where_clause}",
            params,
        ).fetchone()
        total = int(count_row["cnt"])

        offset = (page - 1) * page_size
        rows = connection.execute(
            f"""
            SELECT id, symbol, side, entry_time, exit_time,
                   quantity, entry_price, exit_price, net_pnl, notes
            FROM trades
            {where_clause}
            ORDER BY {order_col} {order_dir}, id {order_dir}
            LIMIT ? OFFSET ?
            """,
            [*params, page_size, offset],
        ).fetchall()

        symbol_rows = connection.execute(
            "SELECT DISTINCT symbol FROM trades ORDER BY symbol ASC"
        ).fetchall()

    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "available_symbols": [r["symbol"] for r in symbol_rows],
    }
