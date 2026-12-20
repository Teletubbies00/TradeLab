import json
import math
import sqlite3
import uuid
from datetime import date as Date, datetime, timezone
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection


VALID_JOURNAL_TYPES = {"single_trade", "daily", "reflection"}
VALID_FOLLOWED_RULES = {"yes", "no", "unknown"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = [part.strip() for part in value.split(",")]
    elif isinstance(value, list):
        items = [str(part).strip() for part in value]
    else:
        raise ValueError("標籤與錯誤欄位必須為字串陣列")

    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _normalize_followed_rules(value: Any) -> str:
    if value is None or value == "":
        return "unknown"
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = str(value).strip().lower()
    if text in ("yes", "true", "1", "有", "有遵守", "遵守"):
        return "yes"
    if text in ("no", "false", "0", "否", "未遵守", "沒有"):
        return "no"
    if text in ("unknown", "未知", "未提供", "null", "none"):
        return "unknown"
    raise ValueError("followed_rules 必須為 yes、no 或 unknown")


def _normalize_date(value: str | None) -> str:
    if value is None or not str(value).strip():
        return Date.today().isoformat()
    text = str(value).strip()
    try:
        parsed = Date.fromisoformat(text)
        if parsed.isoformat() != text:
            raise ValueError()
        return text
    except ValueError as error:
        raise ValueError("journal_date 必須使用 YYYY-MM-DD 格式") from error


def _normalize_trade_ids(value: Any) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("trade_ids 必須為整數陣列")
    result: list[int] = []
    seen: set[int] = set()
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise ValueError("trade_ids 必須為正整數")
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


def validate_journal_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize trade journal fields."""
    raw_text = (data.get("raw_text") or "").strip()
    if not raw_text:
        raise ValueError("raw_text（原始紀錄文字）不能為空")

    journal_type = (data.get("journal_type") or "single_trade").strip()
    if journal_type not in VALID_JOURNAL_TYPES:
        raise ValueError(
            f"journal_type 必須為 {', '.join(sorted(VALID_JOURNAL_TYPES))}"
        )

    journal_date = _normalize_date(data.get("journal_date"))
    title = (data.get("title") or "").strip()
    if not title:
        title = raw_text[:28] + ("..." if len(raw_text) > 28 else "")

    symbol_raw = data.get("symbol")
    symbol = (
        symbol_raw.strip().upper()
        if isinstance(symbol_raw, str) and symbol_raw.strip()
        else None
    )

    def _opt_str(key: str) -> str | None:
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        return None

    return {
        "journal_type": journal_type,
        "title": title,
        "journal_date": journal_date,
        "raw_text": raw_text,
        "summary": _opt_str("summary") or "",
        "symbol": symbol,
        "strategy_name": _opt_str("strategy_name"),
        "entry_reason": _opt_str("entry_reason"),
        "exit_reason": _opt_str("exit_reason"),
        "emotion_state": _opt_str("emotion_state"),
        "followed_rules": _normalize_followed_rules(data.get("followed_rules")),
        "mistakes": _normalize_str_list(data.get("mistakes")),
        "reflection": _opt_str("reflection"),
        "tags": _normalize_str_list(data.get("tags")),
        "trade_ids": _normalize_trade_ids(data.get("trade_ids")),
        "source": (_opt_str("source") or "chat"),
    }


def _verify_trade_ids_exist(
    connection: sqlite3.Connection,
    trade_ids: list[int],
) -> None:
    if not trade_ids:
        return
    placeholders = ",".join("?" for _ in trade_ids)
    rows = connection.execute(
        f"SELECT id FROM trades WHERE id IN ({placeholders})",
        trade_ids,
    ).fetchall()
    found = {int(r["id"]) for r in rows}
    missing = [tid for tid in trade_ids if tid not in found]
    if missing:
        raise ValueError(f"找不到指定的交易 ID：{missing}")


def _row_to_journal_dict(
    row: sqlite3.Row,
    linked_trades: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    item = dict(row)
    item["mistakes"] = json.loads(item.pop("mistakes_json", "[]") or "[]")
    item["tags"] = json.loads(item.pop("tags_json", "[]") or "[]")
    if linked_trades is not None:
        item["linked_trades"] = linked_trades
        item["trade_ids"] = [t["id"] for t in linked_trades]
    return item


def _fetch_linked_trades_map(
    connection: sqlite3.Connection,
    journal_ids: list[int],
) -> dict[int, list[dict[str, Any]]]:
    if not journal_ids:
        return {}
    placeholders = ",".join("?" for _ in journal_ids)
    rows = connection.execute(
        f"""
        SELECT l.journal_id, t.id, t.symbol, t.side, t.entry_time,
               t.exit_time, t.quantity, t.entry_price, t.exit_price, t.net_pnl
        FROM journal_trade_links l
        JOIN trades t ON t.id = l.trade_id
        WHERE l.journal_id IN ({placeholders})
        ORDER BY t.exit_time ASC, t.id ASC
        """,
        journal_ids,
    ).fetchall()
    mapping: dict[int, list[dict[str, Any]]] = {jid: [] for jid in journal_ids}
    for row in rows:
        data = dict(row)
        jid = data.pop("journal_id")
        mapping.setdefault(jid, []).append(data)
    return mapping


def search_candidate_trades(
    *,
    symbol: str | None = None,
    date: str | None = None,
    side: str | None = None,
    min_pnl: float | None = None,
    max_pnl: float | None = None,
    trade_id: int | None = None,
    limit: int = 20,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Search objective trades as candidates for journal linking."""
    conditions: list[str] = []
    params: list[Any] = []

    if trade_id is not None:
        if isinstance(trade_id, bool) or not isinstance(trade_id, int) or trade_id <= 0:
            raise ValueError("trade_id 必須為正整數")
        conditions.append("id = ?")
        params.append(trade_id)

    if symbol is not None and str(symbol).strip():
        conditions.append("symbol = ?")
        params.append(str(symbol).strip().upper())

    if date is not None and str(date).strip():
        clean_date = _normalize_date(str(date).strip())
        conditions.append("substr(exit_time, 1, 10) = ?")
        params.append(clean_date)

    if side is not None and str(side).strip():
        clean_side = str(side).strip().upper()
        if clean_side not in ("LONG", "SHORT"):
            raise ValueError("side 必須為 LONG 或 SHORT")
        conditions.append("side = ?")
        params.append(clean_side)

    if min_pnl is not None:
        conditions.append("net_pnl >= ?")
        params.append(float(min_pnl))

    if max_pnl is not None:
        conditions.append("net_pnl <= ?")
        params.append(float(max_pnl))

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    safe_limit = max(1, min(int(limit), 50))

    try:
        with open_connection(db_path=db_path, readonly=True) as connection:
            rows = connection.execute(
                f"""
                SELECT id, symbol, side, entry_time, exit_time,
                       quantity, entry_price, exit_price, net_pnl, notes
                FROM trades
                {where_clause}
                ORDER BY exit_time DESC, id DESC
                LIMIT ?
                """,
                [*params, safe_limit],
            ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []


def create_journal(
    data: dict[str, Any],
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a confirmed trade journal and link trades atomically."""
    clean = validate_journal_payload(data)
    now = _utc_now_iso()

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        _verify_trade_ids_exist(connection, clean["trade_ids"])
        cursor = connection.execute(
            """
            INSERT INTO trade_journals (
                journal_type, title, journal_date, raw_text, summary,
                symbol, strategy_name, entry_reason, exit_reason,
                emotion_state, followed_rules, mistakes_json,
                reflection, tags_json, source, version, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                clean["journal_type"],
                clean["title"],
                clean["journal_date"],
                clean["raw_text"],
                clean["summary"],
                clean["symbol"],
                clean["strategy_name"],
                clean["entry_reason"],
                clean["exit_reason"],
                clean["emotion_state"],
                clean["followed_rules"],
                json.dumps(clean["mistakes"], ensure_ascii=False),
                clean["reflection"],
                json.dumps(clean["tags"], ensure_ascii=False),
                clean["source"],
                now,
                now,
            ),
        )
        journal_id = int(cursor.lastrowid)
        for tid in clean["trade_ids"]:
            connection.execute(
                """
                INSERT INTO journal_trade_links (journal_id, trade_id, created_at)
                VALUES (?, ?, ?)
                """,
                (journal_id, tid, now),
            )

    created = get_journal(journal_id, db_path=db_path)
    assert created is not None
    return created


def get_journal(
    journal_id: int,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch a single trade journal with its linked trades."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM trade_journals WHERE id = ?",
            (journal_id,),
        ).fetchone()
        if not row:
            return None
        links = _fetch_linked_trades_map(connection, [journal_id])
        return _row_to_journal_dict(row, links.get(journal_id, []))


def list_journals(
    *,
    symbol: str | None = None,
    strategy_name: str | None = None,
    emotion_state: str | None = None,
    mistake: str | None = None,
    tag: str | None = None,
    followed_rules: str | None = None,
    journal_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    page: int = 1,
    page_size: int = 20,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Query confirmed trade journals with filters and pagination."""
    if page < 1:
        raise ValueError("頁碼必須大於或等於 1")
    if page_size < 1 or page_size > 100:
        raise ValueError("每頁筆數必須介於 1 與 100 之間")

    conditions: list[str] = []
    params: list[Any] = []

    if symbol and symbol.strip():
        conditions.append("symbol = ?")
        params.append(symbol.strip().upper())

    if strategy_name and strategy_name.strip():
        conditions.append("LOWER(COALESCE(strategy_name, '')) LIKE ?")
        params.append(f"%{strategy_name.strip().lower()}%")

    if emotion_state and emotion_state.strip():
        conditions.append("LOWER(COALESCE(emotion_state, '')) LIKE ?")
        params.append(f"%{emotion_state.strip().lower()}%")

    if followed_rules and followed_rules.strip():
        clean_fr = _normalize_followed_rules(followed_rules)
        conditions.append("followed_rules = ?")
        params.append(clean_fr)

    if journal_type and journal_type.strip():
        jt = journal_type.strip()
        if jt not in VALID_JOURNAL_TYPES:
            raise ValueError("不支援的日誌類型")
        conditions.append("journal_type = ?")
        params.append(jt)

    if date_from and date_from.strip():
        conditions.append("journal_date >= ?")
        params.append(_normalize_date(date_from))

    if date_to and date_to.strip():
        conditions.append("journal_date <= ?")
        params.append(_normalize_date(date_to))

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT * FROM trade_journals
            {where_clause}
            ORDER BY journal_date DESC, id DESC
            """,
            params,
        ).fetchall()

        all_items = [_row_to_journal_dict(r) for r in rows]

        if mistake and mistake.strip():
            m_q = mistake.strip().lower()
            all_items = [
                item for item in all_items
                if any(m_q in m.lower() for m in item["mistakes"])
            ]

        if tag and tag.strip():
            t_q = tag.strip().lower()
            all_items = [
                item for item in all_items
                if any(t_q in t.lower() for t in item["tags"])
            ]

        total = len(all_items)
        offset = (page - 1) * page_size
        page_items = all_items[offset : offset + page_size]
        links_map = _fetch_linked_trades_map(
            connection,
            [item["id"] for item in page_items],
        )
        for item in page_items:
            linked = links_map.get(item["id"], [])
            item["linked_trades"] = linked
            item["trade_ids"] = [t["id"] for t in linked]

    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return {
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def update_journal(
    journal_id: int,
    data: dict[str, Any],
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update an existing journal and optionally replace its linked trades."""
    existing = get_journal(journal_id, db_path=db_path)
    if not existing:
        return None

    merged = {**existing, **data}
    if "trade_ids" not in data:
        merged["trade_ids"] = existing["trade_ids"]

    clean = validate_journal_payload(merged)
    now = _utc_now_iso()

    with open_connection(db_path=db_path) as connection:
        _verify_trade_ids_exist(connection, clean["trade_ids"])
        connection.execute(
            """
            UPDATE trade_journals
            SET journal_type = ?, title = ?, journal_date = ?, raw_text = ?,
                summary = ?, symbol = ?, strategy_name = ?, entry_reason = ?,
                exit_reason = ?, emotion_state = ?, followed_rules = ?,
                mistakes_json = ?, reflection = ?, tags_json = ?,
                version = version + 1, updated_at = ?
            WHERE id = ?
            """,
            (
                clean["journal_type"],
                clean["title"],
                clean["journal_date"],
                clean["raw_text"],
                clean["summary"],
                clean["symbol"],
                clean["strategy_name"],
                clean["entry_reason"],
                clean["exit_reason"],
                clean["emotion_state"],
                clean["followed_rules"],
                json.dumps(clean["mistakes"], ensure_ascii=False),
                clean["reflection"],
                json.dumps(clean["tags"], ensure_ascii=False),
                now,
                journal_id,
            ),
        )
        if "trade_ids" in data:
            connection.execute(
                "DELETE FROM journal_trade_links WHERE journal_id = ?",
                (journal_id,),
            )
            for tid in clean["trade_ids"]:
                connection.execute(
                    """
                    INSERT INTO journal_trade_links (journal_id, trade_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (journal_id, tid, now),
                )

    return get_journal(journal_id, db_path=db_path)


def delete_journal(
    journal_id: int,
    *,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a trade journal by ID."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM trade_journals WHERE id = ?",
            (journal_id,),
        )
    return cursor.rowcount > 0


# ---- Draft Lifecycle (Session-bound, non-persistent until confirmed) ----

def create_journal_draft(
    session_id: str,
    data: dict[str, Any],
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a pending journal draft bound to a chat session without writing to trade_journals."""
    clean = validate_journal_payload(data)
    draft_id = uuid.uuid4().hex
    now = _utc_now_iso()

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        session_row = connection.execute(
            "SELECT id FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if not session_row:
            raise ValueError(f"找不到對話 Session：{session_id}")

        _verify_trade_ids_exist(connection, clean["trade_ids"])
        connection.execute(
            """
            INSERT INTO journal_drafts (
                id, session_id, status, payload_json, created_at, updated_at
            )
            VALUES (?, ?, 'pending', ?, ?, ?)
            """,
            (
                draft_id,
                session_id,
                json.dumps(clean, ensure_ascii=False),
                now,
                now,
            ),
        )

    candidates = search_candidate_trades(
        symbol=clean["symbol"],
        date=clean["journal_date"],
        limit=10,
        db_path=db_path,
    )
    if not candidates and clean["symbol"]:
        candidates = search_candidate_trades(
            symbol=clean["symbol"],
            limit=10,
            db_path=db_path,
        )

    return {
        "draft_id": draft_id,
        "session_id": session_id,
        "status": "pending",
        "draft": clean,
        "candidate_trades": candidates,
        "created_at": now,
    }


def list_session_drafts(
    session_id: str,
    *,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List pending journal drafts belonging to a session."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            """
            SELECT * FROM journal_drafts
            WHERE session_id = ? AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (session_id,),
        ).fetchall()

    results: list[dict[str, Any]] = []
    for row in rows:
        payload = json.loads(row["payload_json"])
        candidates = search_candidate_trades(
            symbol=payload.get("symbol"),
            date=payload.get("journal_date"),
            limit=10,
            db_path=db_path,
        )
        results.append(
            {
                "draft_id": row["id"],
                "session_id": row["session_id"],
                "status": row["status"],
                "draft": payload,
                "candidate_trades": candidates,
                "created_at": row["created_at"],
            }
        )
    return results


def confirm_journal_draft(
    draft_id: str,
    session_id: str,
    overrides: dict[str, Any] | None = None,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Confirm a session-owned draft and atomically persist it as a trade journal."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM journal_drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()
        if not row:
            raise ValueError("找不到指定的日誌草稿")
        if row["session_id"] != session_id:
            raise PermissionError("無權確認屬於其他對話的日誌草稿")
        if row["status"] == "cancelled":
            raise ValueError("此日誌草稿已取消，無法確認儲存")
        if row["status"] == "confirmed":
            existing_jid = row["confirmed_journal_id"]
            if existing_jid is not None:
                existing = get_journal(int(existing_jid), db_path=db_path)
                return {"journal": existing, "already_confirmed": True}
            raise ValueError("此日誌草稿已確認")

        base_payload = json.loads(row["payload_json"])
        merged = {**base_payload, **(overrides or {})}
        clean = validate_journal_payload(merged)
        _verify_trade_ids_exist(connection, clean["trade_ids"])

        now = _utc_now_iso()
        cursor = connection.execute(
            """
            INSERT INTO trade_journals (
                journal_type, title, journal_date, raw_text, summary,
                symbol, strategy_name, entry_reason, exit_reason,
                emotion_state, followed_rules, mistakes_json,
                reflection, tags_json, source, version, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                clean["journal_type"],
                clean["title"],
                clean["journal_date"],
                clean["raw_text"],
                clean["summary"],
                clean["symbol"],
                clean["strategy_name"],
                clean["entry_reason"],
                clean["exit_reason"],
                clean["emotion_state"],
                clean["followed_rules"],
                json.dumps(clean["mistakes"], ensure_ascii=False),
                clean["reflection"],
                json.dumps(clean["tags"], ensure_ascii=False),
                clean["source"],
                now,
                now,
            ),
        )
        journal_id = int(cursor.lastrowid)
        for tid in clean["trade_ids"]:
            connection.execute(
                """
                INSERT INTO journal_trade_links (journal_id, trade_id, created_at)
                VALUES (?, ?, ?)
                """,
                (journal_id, tid, now),
            )
        connection.execute(
            """
            UPDATE journal_drafts
            SET status = 'confirmed',
                confirmed_journal_id = ?,
                payload_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (journal_id, json.dumps(clean, ensure_ascii=False), now, draft_id),
        )

    journal = get_journal(journal_id, db_path=db_path)
    return {"journal": journal, "already_confirmed": False}


def cancel_journal_draft(
    draft_id: str,
    session_id: str,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Cancel a pending session-owned draft."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM journal_drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()
        if not row:
            raise ValueError("找不到指定的日誌草稿")
        if row["session_id"] != session_id:
            raise PermissionError("無權取消屬於其他對話的日誌草稿")
        if row["status"] == "confirmed":
            raise ValueError("已正式儲存的日誌草稿無法取消")
        if row["status"] == "cancelled":
            return {"draft_id": draft_id, "status": "cancelled"}

        connection.execute(
            """
            UPDATE journal_drafts
            SET status = 'cancelled', updated_at = ?
            WHERE id = ?
            """,
            (_utc_now_iso(), draft_id),
        )
    return {"draft_id": draft_id, "status": "cancelled"}
