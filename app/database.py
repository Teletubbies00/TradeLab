import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


DB_PATH = Path(
    os.environ.get("TRADELAB_DB_PATH", "data/tradelab.db")
)


def get_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the SQLite database path."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("TRADELAB_DB_PATH")
    if env_path:
        return Path(env_path)
    return DB_PATH


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection(
    db_path: str | Path | None = None,
    readonly: bool = False,
) -> sqlite3.Connection:
    """Create a SQLite connection with foreign keys enabled."""
    target = get_db_path(db_path)
    if readonly:
        if not target.exists():
            raise sqlite3.OperationalError(f"找不到資料庫檔案：{target}")
        connection = sqlite3.connect(
            target.resolve().as_uri() + "?mode=ro",
            uri=True,
        )
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(target)

    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    if not readonly:
        connection.execute("PRAGMA busy_timeout = 5000")
    return connection


@contextmanager
def open_connection(
    db_path: str | Path | None = None,
    readonly: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Context manager that commits/rolls back and always closes the connection."""
    connection = get_connection(db_path=db_path, readonly=readonly)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _migration_001_base_trades(connection: sqlite3.Connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL
                CHECK (side IN ('LONG', 'SHORT')),
            entry_time TEXT NOT NULL,
            exit_time TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            entry_price REAL NOT NULL,
            exit_price REAL NOT NULL,
            net_pnl REAL NOT NULL,
            notes TEXT DEFAULT ''
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS trade_import_keys (
            fingerprint TEXT PRIMARY KEY,
            trade_id INTEGER NOT NULL UNIQUE,
            FOREIGN KEY (trade_id) REFERENCES trades(id) ON DELETE CASCADE
        )
    """)


def _migration_002_chat_memory(connection: sqlite3.Connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '新對話',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL
                CHECK (role IN ('system', 'user', 'assistant', 'tool')),
            content TEXT NOT NULL DEFAULT '',
            tool_calls_json TEXT,
            tool_name TEXT,
            trace_json TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_chat_messages_session_id
        ON chat_messages(session_id, id)
    """)


def _migration_003_ensure_trade_import_keys_cascade(
    connection: sqlite3.Connection,
) -> None:
    """Rebuild legacy trade_import_keys if it lacks ON DELETE CASCADE."""
    fk_rows = connection.execute(
        "PRAGMA foreign_key_list('trade_import_keys')"
    ).fetchall()
    has_cascade = any(
        row["table"] == "trades" and (row["on_delete"] or "").upper() == "CASCADE"
        for row in fk_rows
    )
    if has_cascade:
        return

    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("""
            CREATE TABLE trade_import_keys_new (
                fingerprint TEXT PRIMARY KEY,
                trade_id INTEGER NOT NULL UNIQUE,
                FOREIGN KEY (trade_id) REFERENCES trades(id) ON DELETE CASCADE
            )
        """)
        connection.execute("""
            INSERT INTO trade_import_keys_new (fingerprint, trade_id)
            SELECT fingerprint, trade_id FROM trade_import_keys
        """)
        connection.execute("DROP TABLE trade_import_keys")
        connection.execute(
            "ALTER TABLE trade_import_keys_new RENAME TO trade_import_keys"
        )
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def _migration_004_trade_journals_and_drafts(
    connection: sqlite3.Connection,
) -> None:
    """Create trade_journals, journal_trade_links, and journal_drafts tables."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS trade_journals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            journal_type TEXT NOT NULL
                CHECK (journal_type IN ('single_trade', 'daily', 'reflection')),
            title TEXT NOT NULL,
            journal_date TEXT NOT NULL,
            raw_text TEXT NOT NULL,
            summary TEXT DEFAULT '',
            symbol TEXT,
            strategy_name TEXT,
            entry_reason TEXT,
            exit_reason TEXT,
            emotion_state TEXT,
            followed_rules TEXT NOT NULL DEFAULT 'unknown'
                CHECK (followed_rules IN ('yes', 'no', 'unknown')),
            mistakes_json TEXT NOT NULL DEFAULT '[]',
            reflection TEXT,
            tags_json TEXT NOT NULL DEFAULT '[]',
            source TEXT NOT NULL DEFAULT 'chat',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS journal_trade_links (
            journal_id INTEGER NOT NULL,
            trade_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (journal_id, trade_id),
            FOREIGN KEY (journal_id) REFERENCES trade_journals(id) ON DELETE CASCADE,
            FOREIGN KEY (trade_id) REFERENCES trades(id) ON DELETE CASCADE
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS journal_drafts (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'confirmed', 'cancelled')),
            payload_json TEXT NOT NULL,
            confirmed_journal_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (confirmed_journal_id) REFERENCES trade_journals(id) ON DELETE SET NULL
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_trade_journals_date
        ON trade_journals(journal_date)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_trade_journals_symbol
        ON trade_journals(symbol)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_journal_drafts_session
        ON journal_drafts(session_id, status)
    """)


def _migration_005_message_feedback(
    connection: sqlite3.Connection,
) -> None:
    """Create message_feedback table for thumbs-up/down persistence."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS message_feedback (
            message_id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            rating TEXT NOT NULL CHECK (rating IN ('up', 'down')),
            updated_at TEXT NOT NULL,
            FOREIGN KEY (message_id) REFERENCES chat_messages(id) ON DELETE CASCADE,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE
        )
    """)


def _migration_006_strategy_notes_and_drafts(
    connection: sqlite3.Connection,
) -> None:
    """Create strategy_notes and strategy_drafts tables."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS strategy_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            note_type TEXT NOT NULL DEFAULT 'idea'
                CHECK (note_type IN ('strategy', 'idea', 'hypothesis', 'finding')),
            title TEXT NOT NULL,
            symbol TEXT,
            strategy_name TEXT,
            raw_text TEXT NOT NULL,
            summary TEXT DEFAULT '',
            research_question TEXT,
            market_conditions TEXT,
            entry_rules TEXT,
            exit_rules TEXT,
            risk_rules TEXT,
            hypothesis TEXT,
            validation_method TEXT,
            research_result TEXT,
            evidence_limitations TEXT,
            evidence_sources_json TEXT NOT NULL DEFAULT '[]',
            backtest_ref_id INTEGER,
            tags_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN (
                    'draft', 'pending_validation', 'researching',
                    'completed', 'archived'
                )),
            source TEXT NOT NULL DEFAULT 'chat',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS strategy_drafts (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            action_type TEXT NOT NULL DEFAULT 'create'
                CHECK (action_type IN ('create', 'update')),
            target_note_id INTEGER,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'confirmed', 'cancelled')),
            payload_json TEXT NOT NULL,
            confirmed_note_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (target_note_id) REFERENCES strategy_notes(id) ON DELETE CASCADE,
            FOREIGN KEY (confirmed_note_id) REFERENCES strategy_notes(id) ON DELETE SET NULL
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_strategy_notes_status
        ON strategy_notes(status)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_strategy_notes_strategy
        ON strategy_notes(strategy_name)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_strategy_drafts_session
        ON strategy_drafts(session_id, status)
    """)


def _migration_007_ohlcv_and_backtests(
    connection: sqlite3.Connection,
) -> None:
    """Create ohlcv_datasets, ohlcv_bars, backtest_runs, and backtest_trades tables."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS ohlcv_datasets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL
                CHECK (timeframe IN ('1m', '5m', '15m', '30m', '1h', '4h', '1d')),
            name TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'csv_synthetic',
            bar_count INTEGER NOT NULL DEFAULT 0,
            start_time TEXT,
            end_time TEXT,
            gap_count INTEGER NOT NULL DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(symbol, timeframe, name)
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS ohlcv_bars (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset_id INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            open REAL NOT NULL,
            high REAL NOT NULL,
            low REAL NOT NULL,
            close REAL NOT NULL,
            volume REAL NOT NULL DEFAULT 0,
            FOREIGN KEY (dataset_id) REFERENCES ohlcv_datasets(id) ON DELETE CASCADE,
            UNIQUE(dataset_id, timestamp)
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS backtest_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            dataset_id INTEGER NOT NULL,
            strategy_name TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            start_time TEXT,
            end_time TEXT,
            params_json TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            strategy_note_id INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (dataset_id) REFERENCES ohlcv_datasets(id) ON DELETE CASCADE,
            FOREIGN KEY (strategy_note_id) REFERENCES strategy_notes(id) ON DELETE SET NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS backtest_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            direction TEXT NOT NULL CHECK (direction IN ('LONG', 'SHORT')),
            signal_time TEXT NOT NULL,
            entry_time TEXT NOT NULL,
            exit_time TEXT NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL NOT NULL,
            stop_loss REAL NOT NULL,
            take_profit REAL NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            exit_reason TEXT NOT NULL,
            gross_pnl REAL NOT NULL,
            trading_cost REAL NOT NULL,
            net_pnl REAL NOT NULL,
            pnl_unit TEXT NOT NULL,
            ambiguous_bar INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (run_id) REFERENCES backtest_runs(id) ON DELETE CASCADE
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_ohlcv_bars_dataset_ts
        ON ohlcv_bars(dataset_id, timestamp)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_backtest_trades_run_id
        ON backtest_trades(run_id, id)
    """)


def _migration_008_market_monitoring_and_alerts(
    connection: sqlite3.Connection,
) -> None:
    """Create alert_rules, alert_history, and alert_rule_drafts tables."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS alert_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL
                CHECK (timeframe IN ('1m', '5m', '15m', '30m', '1h', '4h', '1d')),
            feed_type TEXT NOT NULL
                CHECK (feed_type IN ('replay', 'polling_csv', 'yahoo_finance')),
            source_ref TEXT DEFAULT '',
            pattern_type TEXT NOT NULL DEFAULT 'fvg'
                CHECK (pattern_type IN ('fvg')),
            direction TEXT NOT NULL DEFAULT 'ALL'
                CHECK (direction IN ('ALL', 'LONG', 'SHORT')),
            min_size REAL NOT NULL DEFAULT 0.0 CHECK (min_size >= 0),
            poll_interval_seconds INTEGER NOT NULL DEFAULT 60 CHECK (poll_interval_seconds >= 5),
            notify_channel TEXT NOT NULL DEFAULT 'telegram'
                CHECK (notify_channel IN ('telegram', 'simulated')),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            last_baseline_time TEXT,
            last_checked_at TEXT,
            last_status TEXT DEFAULT 'idle',
            last_error TEXT,
            replay_cursor INTEGER NOT NULL DEFAULT 3,
            consecutive_errors INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS alert_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER NOT NULL,
            event_key TEXT NOT NULL UNIQUE,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            feed_type TEXT NOT NULL,
            is_replay INTEGER NOT NULL DEFAULT 0,
            is_synthetic INTEGER NOT NULL DEFAULT 0,
            formed_time TEXT NOT NULL,
            direction TEXT NOT NULL CHECK (direction IN ('LONG', 'SHORT')),
            fvg_lower REAL NOT NULL,
            fvg_upper REAL NOT NULL,
            fvg_size REAL NOT NULL,
            fvg_midpoint REAL NOT NULL,
            message_text TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('pending', 'sent', 'failed', 'simulated', 'delivery_unknown')),
            error_detail TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (rule_id) REFERENCES alert_rules(id) ON DELETE CASCADE
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS alert_rule_drafts (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'confirmed', 'cancelled')),
            payload_json TEXT NOT NULL,
            confirmed_rule_id INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
            FOREIGN KEY (confirmed_rule_id) REFERENCES alert_rules(id) ON DELETE SET NULL
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_alert_history_rule_time
        ON alert_history(rule_id, created_at DESC)
    """)


MIGRATIONS: list[tuple[int, str, Any]] = [
    (1, "001_base_trades", _migration_001_base_trades),
    (2, "002_chat_memory", _migration_002_chat_memory),
    (3, "003_trade_import_keys_cascade", _migration_003_ensure_trade_import_keys_cascade),
    (4, "004_trade_journals_and_drafts", _migration_004_trade_journals_and_drafts),
    (5, "005_message_feedback", _migration_005_message_feedback),
    (6, "006_strategy_notes_and_drafts", _migration_006_strategy_notes_and_drafts),
    (7, "007_ohlcv_and_backtests", _migration_007_ohlcv_and_backtests),
    (8, "008_market_monitoring_and_alerts", _migration_008_market_monitoring_and_alerts),
]


def run_migrations(db_path: str | Path | None = None) -> list[int]:
    """Run pending non-destructive schema migrations idempotently."""
    applied_now: list[int] = []
    with open_connection(db_path=db_path) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
        """)
        existing_rows = connection.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()
        applied_versions = {row["version"] for row in existing_rows}

        for version, name, migration_fn in MIGRATIONS:
            if version in applied_versions:
                continue
            migration_fn(connection)
            connection.execute(
                """
                INSERT INTO schema_migrations (version, name, applied_at)
                VALUES (?, ?, ?)
                """,
                (version, name, _utc_now_iso()),
            )
            applied_now.append(version)

    return applied_now


def initialize_database(
    db_path: str | Path | None = None,
    quiet: bool = False,
) -> Path:
    """Initialize database and run all schema migrations."""
    target = get_db_path(db_path)
    run_migrations(db_path=target)
    if not quiet:
        print(f"資料庫初始化成功：{target}")
    return target


def create_session(
    title: str = "新對話",
    session_id: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a new persistent chat session."""
    sid = session_id or uuid.uuid4().hex
    now = _utc_now_iso()
    clean_title = (title or "新對話").strip() or "新對話"

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        connection.execute(
            """
            INSERT INTO chat_sessions (id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (sid, clean_title, now, now),
        )
    return {
        "id": sid,
        "title": clean_title,
        "created_at": now,
        "updated_at": now,
    }


def get_session(
    session_id: str,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch a chat session by ID."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT id, title, created_at, updated_at FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return dict(row) if row else None


def list_sessions(
    limit: int = 50,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List chat sessions ordered by most recently updated."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            """
            SELECT id, title, created_at, updated_at
            FROM chat_sessions
            ORDER BY updated_at DESC, created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def update_session_title(
    session_id: str,
    title: str,
    db_path: str | Path | None = None,
) -> bool:
    """Update a chat session title."""
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("對話標題不能為空")
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            """
            UPDATE chat_sessions
            SET title = ?, updated_at = ?
            WHERE id = ?
            """,
            (clean_title, _utc_now_iso(), session_id),
        )
    return cursor.rowcount > 0


def delete_session(
    session_id: str,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a chat session and its cascaded messages."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM chat_sessions WHERE id = ?",
            (session_id,),
        )
    return cursor.rowcount > 0


def append_message(
    session_id: str,
    role: str,
    content: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    tool_name: str | None = None,
    trace: list[dict[str, Any]] | None = None,
    db_path: str | Path | None = None,
) -> int:
    """Append a message to an existing chat session."""
    if role not in ("system", "user", "assistant", "tool"):
        raise ValueError(f"不支援的訊息角色：{role}")

    now = _utc_now_iso()
    tool_calls_json = (
        json.dumps(tool_calls, ensure_ascii=False)
        if tool_calls is not None else None
    )
    trace_json = (
        json.dumps(trace, ensure_ascii=False)
        if trace is not None else None
    )

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO chat_messages (
                session_id, role, content, tool_calls_json,
                tool_name, trace_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                role,
                content or "",
                tool_calls_json,
                tool_name,
                trace_json,
                now,
            ),
        )
        connection.execute(
            "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
            (now, session_id),
        )
        return int(cursor.lastrowid)


def get_session_messages(
    session_id: str,
    limit: int | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Load chat messages for a session in chronological order."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        if limit is not None:
            if limit <= 0:
                return []
            rows = connection.execute(
                """
                SELECT * FROM (
                    SELECT id, session_id, role, content, tool_calls_json,
                           tool_name, trace_json, created_at
                    FROM chat_messages
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                )
                ORDER BY id ASC
                """,
                (session_id, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, session_id, role, content, tool_calls_json,
                       tool_name, trace_json, created_at
                FROM chat_messages
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (session_id,),
            ).fetchall()

    messages: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["tool_calls"] = (
            json.loads(item["tool_calls_json"])
            if item["tool_calls_json"] else None
        )
        item["trace"] = (
            json.loads(item["trace_json"])
            if item["trace_json"] else None
        )
        messages.append(item)
    return messages


def set_message_feedback(
    session_id: str,
    message_id: int,
    rating: str,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Save or clear user feedback (up/down/none) for an assistant message."""
    if rating not in ("up", "down", "none"):
        raise ValueError("rating 必須為 up、down 或 none")

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        msg_row = connection.execute(
            "SELECT id, session_id, role FROM chat_messages WHERE id = ?",
            (message_id,),
        ).fetchone()
        if not msg_row or msg_row["session_id"] != session_id:
            raise ValueError("找不到對應的對話訊息")

        if rating == "none":
            connection.execute(
                "DELETE FROM message_feedback WHERE message_id = ?",
                (message_id,),
            )
            return {"message_id": message_id, "rating": None}

        now = _utc_now_iso()
        connection.execute(
            """
            INSERT INTO message_feedback (message_id, session_id, rating, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                rating = excluded.rating,
                updated_at = excluded.updated_at
            """,
            (message_id, session_id, rating, now),
        )
    return {"message_id": message_id, "rating": rating}


def get_session_feedback_map(
    session_id: str,
    db_path: str | Path | None = None,
) -> dict[int, str]:
    """Return {message_id: rating} for a session."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            "SELECT message_id, rating FROM message_feedback WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    return {int(r["message_id"]): str(r["rating"]) for r in rows}


if __name__ == "__main__":
    initialize_database()
