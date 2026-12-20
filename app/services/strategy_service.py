import json
import math
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection
from app.services.journal_service import _normalize_str_list


VALID_NOTE_TYPES = {"strategy", "idea", "hypothesis", "finding"}
VALID_STATUSES = {
    "draft",
    "pending_validation",
    "researching",
    "completed",
    "archived",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_strategy_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize strategy knowledge base record fields."""
    raw_text = (data.get("raw_text") or "").strip()
    if not raw_text:
        raise ValueError("raw_text（原始敘述）不能為空")

    note_type = (data.get("note_type") or "idea").strip()
    if note_type not in VALID_NOTE_TYPES:
        raise ValueError(
            f"note_type 必須為 {', '.join(sorted(VALID_NOTE_TYPES))}"
        )

    status = (data.get("status") or "draft").strip()
    if status not in VALID_STATUSES:
        raise ValueError(
            f"status 必須為 {', '.join(sorted(VALID_STATUSES))}"
        )

    title = (data.get("title") or "").strip()
    if not title:
        title = raw_text[:30] + ("..." if len(raw_text) > 30 else "")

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

    backtest_ref_id = data.get("backtest_ref_id")
    if backtest_ref_id is not None:
        if (
            isinstance(backtest_ref_id, bool)
            or not isinstance(backtest_ref_id, int)
            or backtest_ref_id <= 0
        ):
            raise ValueError("backtest_ref_id 必須為正整數")

    return {
        "note_type": note_type,
        "title": title,
        "symbol": symbol,
        "strategy_name": _opt_str("strategy_name"),
        "raw_text": raw_text,
        "summary": _opt_str("summary") or "",
        "research_question": _opt_str("research_question"),
        "market_conditions": _opt_str("market_conditions"),
        "entry_rules": _opt_str("entry_rules"),
        "exit_rules": _opt_str("exit_rules"),
        "risk_rules": _opt_str("risk_rules"),
        "hypothesis": _opt_str("hypothesis"),
        "validation_method": _opt_str("validation_method"),
        "research_result": _opt_str("research_result"),
        "evidence_limitations": _opt_str("evidence_limitations"),
        "evidence_sources": _normalize_str_list(data.get("evidence_sources")),
        "backtest_ref_id": backtest_ref_id,
        "tags": _normalize_str_list(data.get("tags")),
        "status": status,
        "source": _opt_str("source") or "chat",
    }


def _row_to_strategy_dict(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["evidence_sources"] = json.loads(
        item.pop("evidence_sources_json", "[]") or "[]"
    )
    item["tags"] = json.loads(item.pop("tags_json", "[]") or "[]")
    return item


def create_strategy_note(
    data: dict[str, Any],
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a confirmed strategy/research note in SQLite."""
    clean = validate_strategy_payload(data)
    now = _utc_now_iso()

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO strategy_notes (
                note_type, title, symbol, strategy_name, raw_text, summary,
                research_question, market_conditions, entry_rules, exit_rules,
                risk_rules, hypothesis, validation_method, research_result,
                evidence_limitations, evidence_sources_json, backtest_ref_id,
                tags_json, status, source, version, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                clean["note_type"],
                clean["title"],
                clean["symbol"],
                clean["strategy_name"],
                clean["raw_text"],
                clean["summary"],
                clean["research_question"],
                clean["market_conditions"],
                clean["entry_rules"],
                clean["exit_rules"],
                clean["risk_rules"],
                clean["hypothesis"],
                clean["validation_method"],
                clean["research_result"],
                clean["evidence_limitations"],
                json.dumps(clean["evidence_sources"], ensure_ascii=False),
                clean["backtest_ref_id"],
                json.dumps(clean["tags"], ensure_ascii=False),
                clean["status"],
                clean["source"],
                now,
                now,
            ),
        )
        note_id = int(cursor.lastrowid)

    created = get_strategy_note(note_id, db_path=db_path)
    assert created is not None
    return created


def get_strategy_note(
    note_id: int,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch a single strategy/research note by ID."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM strategy_notes WHERE id = ?",
            (note_id,),
        ).fetchone()
    return _row_to_strategy_dict(row) if row else None


def list_strategy_notes(
    *,
    symbol: str | None = None,
    strategy_name: str | None = None,
    tag: str | None = None,
    keyword: str | None = None,
    status: str | None = None,
    note_type: str | None = None,
    page: int = 1,
    page_size: int = 20,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Query strategy/research notes with structured filters and keyword search."""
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

    if status and status.strip():
        st = status.strip()
        if st not in VALID_STATUSES:
            raise ValueError("不支援的研究狀態")
        conditions.append("status = ?")
        params.append(st)

    if note_type and note_type.strip():
        nt = note_type.strip()
        if nt not in VALID_NOTE_TYPES:
            raise ValueError("不支援的研究紀錄類型")
        conditions.append("note_type = ?")
        params.append(nt)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT * FROM strategy_notes
            {where_clause}
            ORDER BY updated_at DESC, id DESC
            """,
            params,
        ).fetchall()

    items = [_row_to_strategy_dict(r) for r in rows]

    if tag and tag.strip():
        t_q = tag.strip().lower()
        items = [
            it for it in items
            if any(t_q in t.lower() for t in it["tags"])
        ]

    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        searchable_fields = (
            "title",
            "strategy_name",
            "raw_text",
            "summary",
            "research_question",
            "market_conditions",
            "entry_rules",
            "exit_rules",
            "risk_rules",
            "hypothesis",
            "research_result",
        )
        items = [
            it
            for it in items
            if any(kw in str(it.get(f) or "").lower() for f in searchable_fields)
            or any(kw in t.lower() for t in it["tags"])
        ]

    total = len(items)
    offset = (page - 1) * page_size
    page_items = items[offset : offset + page_size]
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    return {
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def update_strategy_note(
    note_id: int,
    data: dict[str, Any],
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update an existing strategy/research note."""
    existing = get_strategy_note(note_id, db_path=db_path)
    if not existing:
        return None

    merged = {**existing, **data}
    clean = validate_strategy_payload(merged)
    now = _utc_now_iso()

    with open_connection(db_path=db_path) as connection:
        connection.execute(
            """
            UPDATE strategy_notes
            SET note_type = ?, title = ?, symbol = ?, strategy_name = ?,
                raw_text = ?, summary = ?, research_question = ?,
                market_conditions = ?, entry_rules = ?, exit_rules = ?,
                risk_rules = ?, hypothesis = ?, validation_method = ?,
                research_result = ?, evidence_limitations = ?,
                evidence_sources_json = ?, backtest_ref_id = ?,
                tags_json = ?, status = ?, version = version + 1, updated_at = ?
            WHERE id = ?
            """,
            (
                clean["note_type"],
                clean["title"],
                clean["symbol"],
                clean["strategy_name"],
                clean["raw_text"],
                clean["summary"],
                clean["research_question"],
                clean["market_conditions"],
                clean["entry_rules"],
                clean["exit_rules"],
                clean["risk_rules"],
                clean["hypothesis"],
                clean["validation_method"],
                clean["research_result"],
                clean["evidence_limitations"],
                json.dumps(clean["evidence_sources"], ensure_ascii=False),
                clean["backtest_ref_id"],
                json.dumps(clean["tags"], ensure_ascii=False),
                clean["status"],
                now,
                note_id,
            ),
        )
    return get_strategy_note(note_id, db_path=db_path)


def delete_strategy_note(
    note_id: int,
    *,
    db_path: str | Path | None = None,
) -> bool:
    """Delete a strategy/research note by ID."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM strategy_notes WHERE id = ?",
            (note_id,),
        )
    return cursor.rowcount > 0


def get_strategy_summary(
    *,
    symbol: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return strategy knowledge base summary counts and recent records for Dashboard."""
    conditions: list[str] = []
    params: list[Any] = []
    if symbol and symbol.strip():
        conditions.append("symbol = ?")
        params.append(symbol.strip().upper())

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            f"SELECT * FROM strategy_notes {where_clause} ORDER BY updated_at DESC, id DESC",
            params,
        ).fetchall()

    counts = {st: 0 for st in VALID_STATUSES}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    recent = [_row_to_strategy_dict(r) for r in rows[:5]]
    return {
        "total": len(rows),
        "by_status": counts,
        "pending_validation": counts["pending_validation"],
        "researching": counts["researching"],
        "completed": counts["completed"],
        "recent_notes": recent,
    }


# ---- Draft Lifecycle (Session-bound confirmation guardrail) ----

def create_strategy_draft(
    session_id: str,
    data: dict[str, Any],
    *,
    action_type: str = "create",
    target_note_id: int | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Create a pending strategy draft bound to a session without modifying strategy_notes."""
    if action_type not in ("create", "update"):
        raise ValueError("action_type 必須為 create 或 update")

    if action_type == "update":
        if not target_note_id:
            raise ValueError("更新草稿必須指定 target_note_id")
        existing = get_strategy_note(target_note_id, db_path=db_path)
        if not existing:
            raise ValueError(f"找不到欲更新的研究紀錄 #{target_note_id}")
        merged = {**existing, **{k: v for k, v in data.items() if v is not None}}
        clean = validate_strategy_payload(merged)
    else:
        clean = validate_strategy_payload(data)

    draft_id = uuid.uuid4().hex
    now = _utc_now_iso()

    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        sess = connection.execute(
            "SELECT id FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if not sess:
            raise ValueError(f"找不到對話 Session：{session_id}")

        connection.execute(
            """
            INSERT INTO strategy_drafts (
                id, session_id, action_type, target_note_id,
                status, payload_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                draft_id,
                session_id,
                action_type,
                target_note_id,
                json.dumps(clean, ensure_ascii=False),
                now,
                now,
            ),
        )

    return {
        "draft_id": draft_id,
        "draft_kind": "strategy",
        "session_id": session_id,
        "action_type": action_type,
        "target_note_id": target_note_id,
        "status": "pending",
        "draft": clean,
        "created_at": now,
    }


def list_session_strategy_drafts(
    session_id: str,
    *,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List pending strategy drafts for a session."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            """
            SELECT * FROM strategy_drafts
            WHERE session_id = ? AND status = 'pending'
            ORDER BY created_at DESC
            """,
            (session_id,),
        ).fetchall()

    return [
        {
            "draft_id": r["id"],
            "draft_kind": "strategy",
            "session_id": r["session_id"],
            "action_type": r["action_type"],
            "target_note_id": r["target_note_id"],
            "status": r["status"],
            "draft": json.loads(r["payload_json"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def confirm_strategy_draft(
    draft_id: str,
    session_id: str,
    overrides: dict[str, Any] | None = None,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Confirm a session-owned strategy draft and persist to strategy_notes."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM strategy_drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()
        if not row:
            raise ValueError("找不到指定的策略研究草稿")
        if row["session_id"] != session_id:
            raise PermissionError("無權確認屬於其他對話的策略研究草稿")
        if row["status"] == "cancelled":
            raise ValueError("此策略研究草稿已取消，無法確認儲存")
        if row["status"] == "confirmed":
            nid = row["confirmed_note_id"]
            if nid is not None:
                existing_note = get_strategy_note(int(nid), db_path=db_path)
                return {"note": existing_note, "already_confirmed": True}
            raise ValueError("此策略研究草稿已確認")

        base_payload = json.loads(row["payload_json"])
        merged = {**base_payload, **(overrides or {})}
        clean = validate_strategy_payload(merged)
        now = _utc_now_iso()

        if row["action_type"] == "update" and row["target_note_id"] is not None:
            note_id = int(row["target_note_id"])
            connection.execute(
                """
                UPDATE strategy_notes
                SET note_type = ?, title = ?, symbol = ?, strategy_name = ?,
                    raw_text = ?, summary = ?, research_question = ?,
                    market_conditions = ?, entry_rules = ?, exit_rules = ?,
                    risk_rules = ?, hypothesis = ?, validation_method = ?,
                    research_result = ?, evidence_limitations = ?,
                    evidence_sources_json = ?, backtest_ref_id = ?,
                    tags_json = ?, status = ?, version = version + 1, updated_at = ?
                WHERE id = ?
                """,
                (
                    clean["note_type"],
                    clean["title"],
                    clean["symbol"],
                    clean["strategy_name"],
                    clean["raw_text"],
                    clean["summary"],
                    clean["research_question"],
                    clean["market_conditions"],
                    clean["entry_rules"],
                    clean["exit_rules"],
                    clean["risk_rules"],
                    clean["hypothesis"],
                    clean["validation_method"],
                    clean["research_result"],
                    clean["evidence_limitations"],
                    json.dumps(clean["evidence_sources"], ensure_ascii=False),
                    clean["backtest_ref_id"],
                    json.dumps(clean["tags"], ensure_ascii=False),
                    clean["status"],
                    now,
                    note_id,
                ),
            )
        else:
            cursor = connection.execute(
                """
                INSERT INTO strategy_notes (
                    note_type, title, symbol, strategy_name, raw_text, summary,
                    research_question, market_conditions, entry_rules, exit_rules,
                    risk_rules, hypothesis, validation_method, research_result,
                    evidence_limitations, evidence_sources_json, backtest_ref_id,
                    tags_json, status, source, version, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    clean["note_type"],
                    clean["title"],
                    clean["symbol"],
                    clean["strategy_name"],
                    clean["raw_text"],
                    clean["summary"],
                    clean["research_question"],
                    clean["market_conditions"],
                    clean["entry_rules"],
                    clean["exit_rules"],
                    clean["risk_rules"],
                    clean["hypothesis"],
                    clean["validation_method"],
                    clean["research_result"],
                    clean["evidence_limitations"],
                    json.dumps(clean["evidence_sources"], ensure_ascii=False),
                    clean["backtest_ref_id"],
                    json.dumps(clean["tags"], ensure_ascii=False),
                    clean["status"],
                    clean["source"],
                    now,
                    now,
                ),
            )
            note_id = int(cursor.lastrowid)

        connection.execute(
            """
            UPDATE strategy_drafts
            SET status = 'confirmed',
                confirmed_note_id = ?,
                payload_json = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (note_id, json.dumps(clean, ensure_ascii=False), now, draft_id),
        )

    note = get_strategy_note(note_id, db_path=db_path)
    return {"note": note, "already_confirmed": False}


def cancel_strategy_draft(
    draft_id: str,
    session_id: str,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Cancel a pending session-owned strategy draft."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM strategy_drafts WHERE id = ?",
            (draft_id,),
        ).fetchone()
        if not row:
            raise ValueError("找不到指定的策略研究草稿")
        if row["session_id"] != session_id:
            raise PermissionError("無權取消屬於其他對話的策略研究草稿")
        if row["status"] == "confirmed":
            raise ValueError("已正式儲存的策略研究草稿無法取消")
        if row["status"] == "cancelled":
            return {"draft_id": draft_id, "status": "cancelled"}

        connection.execute(
            "UPDATE strategy_drafts SET status = 'cancelled', updated_at = ? WHERE id = ?",
            (_utc_now_iso(), draft_id),
        )
    return {"draft_id": draft_id, "status": "cancelled"}
