import csv
import io
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection


MAX_OHLCV_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB

REQUIRED_OHLCV_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]

TIMEFRAME_MINUTES: dict[str, int] = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _validate_ohlcv_row(row: dict[str, Any], line_number: int) -> dict[str, Any]:
    try:
        ts_raw = (row.get("timestamp") or "").strip()
        if not ts_raw:
            raise ValueError("timestamp 不能為空")
        dt = datetime.fromisoformat(ts_raw)
        ts_norm = dt.isoformat(sep=" ")

        vals: dict[str, float] = {}
        for col in ("open", "high", "low", "close", "volume"):
            raw_val = (row.get(col) or "").strip()
            if not raw_val:
                raise ValueError(f"{col} 不能為空")
            dec = Decimal(raw_val)
            if not dec.is_finite():
                raise ValueError(f"{col} 不能為 NaN 或 Infinity")
            fval = float(dec)
            if not math.isfinite(fval):
                raise ValueError(f"{col} 必須為有限數值")
            vals[col] = fval

        if (
            vals["open"] <= 0
            or vals["high"] <= 0
            or vals["low"] <= 0
            or vals["close"] <= 0
        ):
            raise ValueError("OHLC 價格必須大於 0")
        if vals["volume"] < 0:
            raise ValueError("volume 不能為負數")
        if vals["high"] < max(vals["open"], vals["close"]):
            raise ValueError("high 必須大於或等於 open 與 close")
        if vals["low"] > min(vals["open"], vals["close"]):
            raise ValueError("low 必須小於或等於 open 與 close")
        if vals["high"] < vals["low"]:
            raise ValueError("high 必須大於或等於 low")

        return {
            "timestamp": ts_norm,
            "open": vals["open"],
            "high": vals["high"],
            "low": vals["low"],
            "close": vals["close"],
            "volume": vals["volume"],
        }
    except (ValueError, TypeError, AttributeError, InvalidOperation) as error:
        raise ValueError(f"OHLCV CSV 第 {line_number} 行：{error}") from error


def _detect_gaps(
    sorted_bars: list[dict[str, Any]],
    timeframe: str,
) -> tuple[int, list[dict[str, Any]]]:
    expected_mins = TIMEFRAME_MINUTES[timeframe]
    expected_secs = expected_mins * 60
    gaps: list[dict[str, Any]] = []
    for idx in range(1, len(sorted_bars)):
        prev_dt = datetime.fromisoformat(sorted_bars[idx - 1]["timestamp"])
        curr_dt = datetime.fromisoformat(sorted_bars[idx]["timestamp"])
        diff_secs = (curr_dt - prev_dt).total_seconds()
        if diff_secs > expected_secs:
            gaps.append(
                {
                    "from": sorted_bars[idx - 1]["timestamp"],
                    "to": sorted_bars[idx]["timestamp"],
                    "gap_minutes": round(diff_secs / 60.0, 2),
                }
            )
    return len(gaps), gaps[:20]


def parse_and_validate_ohlcv_csv(
    csv_text: str,
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
) -> dict[str, Any]:
    """Parse, validate, sort, and deduplicate OHLCV CSV content."""
    if not csv_text or not csv_text.strip():
        raise ValueError("CSV 內容不能為空")

    cleaned = csv_text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise ValueError("CSV 沒有標題列")

    missing = [c for c in REQUIRED_OHLCV_COLUMNS if c not in reader.fieldnames]
    if missing:
        raise ValueError(f"OHLCV CSV 缺少必要欄位：{missing}")

    bars_by_ts: dict[str, dict[str, Any]] = {}
    duplicate_in_file = 0
    detected_symbol = (symbol or "").strip().upper()
    detected_tf = (timeframe or "").strip().lower()

    for line_num, row in enumerate(reader, start=2):
        if None in row:
            raise ValueError(f"OHLCV CSV 第 {line_num} 行：欄位數量過多")

        if not detected_symbol and row.get("symbol"):
            detected_symbol = str(row["symbol"]).strip().upper()
        if not detected_tf and row.get("timeframe"):
            detected_tf = str(row["timeframe"]).strip().lower()

        bar = _validate_ohlcv_row(row, line_num)
        ts = bar["timestamp"]
        if ts in bars_by_ts:
            duplicate_in_file += 1
            continue
        bars_by_ts[ts] = bar

    if not bars_by_ts:
        raise ValueError("OHLCV CSV 沒有有效 K 線資料")
    if not detected_symbol:
        raise ValueError("必須指定商品代碼（symbol）")
    if detected_tf not in TIMEFRAME_MINUTES:
        raise ValueError(
            f"timeframe 必須為 {', '.join(TIMEFRAME_MINUTES.keys())}"
        )

    sorted_bars = [bars_by_ts[ts] for ts in sorted(bars_by_ts.keys())]
    gap_count, sample_gaps = _detect_gaps(sorted_bars, detected_tf)

    return {
        "symbol": detected_symbol,
        "timeframe": detected_tf,
        "bars": sorted_bars,
        "total_valid_rows": len(sorted_bars),
        "duplicate_in_file": duplicate_in_file,
        "start_time": sorted_bars[0]["timestamp"],
        "end_time": sorted_bars[-1]["timestamp"],
        "gap_count": gap_count,
        "sample_gaps": sample_gaps,
    }


def preview_ohlcv_csv(
    csv_text: str,
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
    preview_limit: int = 20,
) -> dict[str, Any]:
    """Validate OHLCV CSV and return preview & gap warnings without writing to DB."""
    parsed = parse_and_validate_ohlcv_csv(
        csv_text, symbol=symbol, timeframe=timeframe
    )
    return {
        "symbol": parsed["symbol"],
        "timeframe": parsed["timeframe"],
        "total_valid_rows": parsed["total_valid_rows"],
        "duplicate_in_file": parsed["duplicate_in_file"],
        "start_time": parsed["start_time"],
        "end_time": parsed["end_time"],
        "gap_count": parsed["gap_count"],
        "sample_gaps": parsed["sample_gaps"],
        "preview_bars": parsed["bars"][:preview_limit],
        "time_note": "未提供時區資訊時保留原始時間語義，不補造缺失 K 線。",
    }


def import_ohlcv_csv(
    csv_text: str,
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
    name: str | None = None,
    source: str = "csv_synthetic",
    notes: str = "",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Import validated OHLCV bars into SQLite using batch insertion and duplicate protection."""
    parsed = parse_and_validate_ohlcv_csv(
        csv_text, symbol=symbol, timeframe=timeframe
    )
    sym = parsed["symbol"]
    tf = parsed["timeframe"]
    ds_name = (name or "").strip() or f"{sym}_{tf}"
    now = _utc_now_iso()

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        existing_ds = connection.execute(
            """
            SELECT id FROM ohlcv_datasets
            WHERE symbol = ? AND timeframe = ? AND name = ?
            """,
            (sym, tf, ds_name),
        ).fetchone()

        if existing_ds:
            dataset_id = int(existing_ds["id"])
            existing_ts = {
                r["timestamp"]
                for r in connection.execute(
                    "SELECT timestamp FROM ohlcv_bars WHERE dataset_id = ?",
                    (dataset_id,),
                ).fetchall()
            }
        else:
            cursor = connection.execute(
                """
                INSERT INTO ohlcv_datasets (
                    symbol, timeframe, name, source, bar_count,
                    start_time, end_time, gap_count, notes, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 0, NULL, NULL, 0, ?, ?, ?)
                """,
                (sym, tf, ds_name, source, notes.strip(), now, now),
            )
            dataset_id = int(cursor.lastrowid)
            existing_ts = set()

        new_rows = [
            (
                dataset_id,
                b["timestamp"],
                b["open"],
                b["high"],
                b["low"],
                b["close"],
                b["volume"],
            )
            for b in parsed["bars"]
            if b["timestamp"] not in existing_ts
        ]
        skipped_existing = len(parsed["bars"]) - len(new_rows)

        if new_rows:
            connection.executemany(
                """
                INSERT INTO ohlcv_bars (
                    dataset_id, timestamp, open, high, low, close, volume
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                new_rows,
            )

        all_bars_rows = connection.execute(
            """
            SELECT timestamp FROM ohlcv_bars
            WHERE dataset_id = ?
            ORDER BY timestamp ASC
            """,
            (dataset_id,),
        ).fetchall()
        all_sorted = [{"timestamp": r["timestamp"]} for r in all_bars_rows]
        gap_count, _ = _detect_gaps(all_sorted, tf)
        bar_count = len(all_sorted)
        start_time = all_sorted[0]["timestamp"] if all_sorted else None
        end_time = all_sorted[-1]["timestamp"] if all_sorted else None

        connection.execute(
            """
            UPDATE ohlcv_datasets
            SET bar_count = ?, start_time = ?, end_time = ?,
                gap_count = ?, updated_at = ?
            WHERE id = ?
            """,
            (bar_count, start_time, end_time, gap_count, now, dataset_id),
        )

    return {
        "dataset": get_ohlcv_dataset(dataset_id, db_path=db_path),
        "inserted": len(new_rows),
        "skipped_duplicates": skipped_existing + parsed["duplicate_in_file"],
        "gap_count": gap_count,
    }


def list_ohlcv_datasets(
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List imported OHLCV datasets."""
    conditions: list[str] = []
    params: list[Any] = []
    if symbol and symbol.strip():
        conditions.append("symbol = ?")
        params.append(symbol.strip().upper())
    if timeframe and timeframe.strip():
        conditions.append("timeframe = ?")
        params.append(timeframe.strip().lower())

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    try:
        with open_connection(db_path=db_path, readonly=True) as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM ohlcv_datasets
                {where_clause}
                ORDER BY updated_at DESC, id DESC
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def get_ohlcv_dataset(
    dataset_id: int,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch OHLCV dataset metadata by ID."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM ohlcv_datasets WHERE id = ?",
            (dataset_id,),
        ).fetchone()
    return dict(row) if row else None


def query_ohlcv_bars(
    dataset_id: int,
    *,
    start_time: str | None = None,
    end_time: str | None = None,
    limit: int | None = 500,
    offset: int = 0,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Query sorted OHLCV bars for a dataset within optional time range."""
    conditions = ["dataset_id = ?"]
    params: list[Any] = [dataset_id]

    if start_time and start_time.strip():
        dt = datetime.fromisoformat(start_time.strip())
        conditions.append("timestamp >= ?")
        params.append(dt.isoformat(sep=" "))
    if end_time and end_time.strip():
        dt = datetime.fromisoformat(end_time.strip())
        conditions.append("timestamp <= ?")
        params.append(dt.isoformat(sep=" "))

    where_clause = "WHERE " + " AND ".join(conditions)
    limit_clause = ""
    if limit is not None:
        limit_clause = "LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT id, dataset_id, timestamp, open, high, low, close, volume
            FROM ohlcv_bars
            {where_clause}
            ORDER BY timestamp ASC
            {limit_clause}
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def delete_ohlcv_dataset(
    dataset_id: int,
    *,
    db_path: str | Path | None = None,
) -> bool:
    """Delete an OHLCV dataset and cascade-delete all its bars."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM ohlcv_datasets WHERE id = ?",
            (dataset_id,),
        )
    return cursor.rowcount > 0


def generate_synthetic_ohlcv_csv() -> str:
    """Generate a reproducible synthetic MNQ 15m OHLCV CSV (explicitly synthetic, NOT real market data)."""
    # 30 bars with clear Bullish FVG, Bearish FVG, pullback fills, and continuation
    rows = [
        ("2026-12-01 09:00:00", 21000.0, 21010.0, 20995.0, 21005.0, 120),
        ("2026-12-01 09:15:00", 21005.0, 21045.0, 21004.0, 21040.0, 260),
        ("2026-12-01 09:30:00", 21040.0, 21055.0, 21025.0, 21050.0, 210),  # Bullish FVG [21010, 21025]
        ("2026-12-01 09:45:00", 21050.0, 21052.0, 21016.0, 21030.0, 180),  # Pullback into 50% (21017.5) -> bounces!
        ("2026-12-01 10:00:00", 21030.0, 21065.0, 21028.0, 21060.0, 240),
        ("2026-12-01 10:15:00", 21060.0, 21075.0, 21055.0, 21070.0, 190),
        ("2026-12-01 10:30:00", 21070.0, 21072.0, 21050.0, 21055.0, 150),
        ("2026-12-01 10:45:00", 21055.0, 21058.0, 21010.0, 21015.0, 280),
        ("2026-12-01 11:00:00", 21015.0, 21035.0, 21005.0, 21010.0, 200),  # Bearish FVG [21035, 21050]
        ("2026-12-01 11:15:00", 21010.0, 21044.0, 21008.0, 21020.0, 175),  # Pullback into 50% (21042.5)
        ("2026-12-01 11:30:00", 21020.0, 21022.0, 20985.0, 20990.0, 230),
        ("2026-12-01 11:45:00", 20990.0, 21005.0, 20988.0, 21000.0, 140),
        ("2026-12-01 12:00:00", 21000.0, 21035.0, 20998.0, 21030.0, 210),
        ("2026-12-01 12:15:00", 21030.0, 21045.0, 21020.0, 21040.0, 195),  # Bullish FVG [21005, 21020]
        ("2026-12-01 12:30:00", 21040.0, 21042.0, 21000.0, 21002.0, 250),  # Full fill & stop out below 21005
        ("2026-12-01 12:45:00", 21002.0, 21018.0, 20995.0, 21012.0, 160),
        ("2026-12-01 13:00:00", 21012.0, 21028.0, 21010.0, 21025.0, 170),
        ("2026-12-01 13:15:00", 21025.0, 21060.0, 21024.0, 21055.0, 260),
        ("2026-12-01 13:30:00", 21055.0, 21070.0, 21040.0, 21065.0, 220),  # Bullish FVG [21028, 21040]
        ("2026-12-01 13:45:00", 21065.0, 21068.0, 21033.0, 21050.0, 185),  # Pullback into 50% (21034) -> bounces!
        ("2026-12-01 14:00:00", 21050.0, 21085.0, 21048.0, 21080.0, 245),
        ("2026-12-01 14:15:00", 21080.0, 21095.0, 21075.0, 21090.0, 200),
        ("2026-12-01 14:30:00", 21090.0, 21092.0, 21070.0, 21075.0, 155),
        ("2026-12-01 14:45:00", 21075.0, 21078.0, 21060.0, 21065.0, 145),
    ]
    lines = ["timestamp,open,high,low,close,volume"]
    for ts, o, h, l, c, v in rows:
        lines.append(f"{ts},{o},{h},{l},{c},{v}")
    return "\n".join(lines) + "\n"
