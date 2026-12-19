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


MIGRATIONS: list[tuple[int, str, Any]] = [
    (1, "001_base_trades", _migration_001_base_trades),
    (2, "002_chat_memory", _migration_002_chat_memory),
    (3, "003_trade_import_keys_cascade", _migration_003_ensure_trade_import_keys_cascade),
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


if __name__ == "__main__":
    initialize_database()
