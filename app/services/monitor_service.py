"""Market monitoring, FVG alert scanning, deduplication, and background worker."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection
from app.services.market_feeds import get_feed
from app.services.ohlcv_service import get_ohlcv_dataset
from app.services.pattern_detector import FVGPatternDetector
from app.services.telegram_service import check_telegram_status, send_telegram_message

VALID_TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")
VALID_FEED_TYPES = ("replay", "polling_csv", "yahoo_finance")
VALID_DIRECTIONS = ("ALL", "LONG", "SHORT")
VALID_NOTIFY_CHANNELS = ("telegram", "simulated")
VALID_ALERT_STATUSES = ("pending", "sent", "failed", "simulated", "delivery_unknown")

_RULE_LOCKS: dict[int, threading.Lock] = {}
_RULE_LOCKS_GUARD = threading.Lock()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _get_rule_lock(rule_id: int) -> threading.Lock:
    with _RULE_LOCKS_GUARD:
        lock = _RULE_LOCKS.get(rule_id)
        if lock is None:
            lock = threading.Lock()
            _RULE_LOCKS[rule_id] = lock
        return lock


def _normalize_rule_fields(
    *,
    name: str,
    symbol: str,
    timeframe: str = "15m",
    feed_type: str = "replay",
    source_ref: str = "",
    pattern_type: str = "fvg",
    direction: str = "ALL",
    min_size: float = 0.0,
    poll_interval_seconds: int = 60,
    notify_channel: str = "telegram",
    enabled: bool = True,
) -> dict[str, Any]:
    clean_name = (name or "").strip()
    clean_symbol = (symbol or "").strip().upper()
    clean_tf = (timeframe or "15m").strip()
    clean_feed = (feed_type or "replay").strip().lower()
    clean_source = (source_ref or "").strip()
    clean_pattern = (pattern_type or "fvg").strip().lower()
    clean_dir = (direction or "ALL").strip().upper()
    clean_channel = (notify_channel or "telegram").strip().lower()

    if not clean_name:
        raise ValueError("規則名稱不得為空。")
    if not clean_symbol:
        raise ValueError("商品代碼不得為空。")
    if clean_tf not in VALID_TIMEFRAMES:
        raise ValueError(f"不支援的時間週期：{clean_tf}，支援 {', '.join(VALID_TIMEFRAMES)}")
    if clean_feed not in VALID_FEED_TYPES:
        raise ValueError(f"不支援的行情來源：{clean_feed}，支援 {', '.join(VALID_FEED_TYPES)}")
    if clean_pattern != "fvg":
        raise ValueError("目前僅支援 fvg 型態。")
    if clean_dir not in VALID_DIRECTIONS:
        raise ValueError(f"不支援的方向：{clean_dir}，支援 {', '.join(VALID_DIRECTIONS)}")
    if clean_channel not in VALID_NOTIFY_CHANNELS:
        raise ValueError(f"不支援的通知方式：{clean_channel}，支援 {', '.join(VALID_NOTIFY_CHANNELS)}")

    try:
        clean_min_size = float(min_size)
    except (TypeError, ValueError) as exc:
        raise ValueError("min_size 必須為數字。") from exc
    if clean_min_size < 0:
        raise ValueError("min_size 不可小於 0。")

    try:
        clean_interval = int(poll_interval_seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError("poll_interval_seconds 必須為整數。") from exc
    if clean_interval < 5:
        raise ValueError("poll_interval_seconds 不可小於 5 秒。")

    return {
        "name": clean_name,
        "symbol": clean_symbol,
        "timeframe": clean_tf,
        "feed_type": clean_feed,
        "source_ref": clean_source,
        "pattern_type": clean_pattern,
        "direction": clean_dir,
        "min_size": clean_min_size,
        "poll_interval_seconds": clean_interval,
        "notify_channel": clean_channel,
        "enabled": 1 if enabled else 0,
    }


def _validate_rule_source_ref(
    feed_type: str,
    source_ref: str,
    *,
    db_path: Path | str | None = None,
) -> None:
    """Validate feed-specific source_ref at rule creation/update time."""
    if feed_type == "replay":
        if not source_ref or not str(source_ref).strip().isdigit():
            raise ValueError("ReplayFeed 規則必須提供有效的 OHLCV 資料集 ID (source_ref)。")
        ds_id = int(str(source_ref).strip())
        if ds_id <= 0 or get_ohlcv_dataset(ds_id, db_path=db_path) is None:
            raise ValueError(f"找不到 OHLCV 資料集 #{ds_id}，無法建立或更新回放規則。")
    elif feed_type == "polling_csv":
        if not source_ref or not str(source_ref).strip():
            raise ValueError("PollingCsvFeed 規則必須提供 CSV 檔案路徑 (source_ref)。")


def _row_to_rule(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "symbol": row["symbol"],
        "timeframe": row["timeframe"],
        "feed_type": row["feed_type"],
        "source_ref": row["source_ref"] or "",
        "pattern_type": row["pattern_type"],
        "direction": row["direction"],
        "min_size": float(row["min_size"] or 0.0),
        "poll_interval_seconds": int(row["poll_interval_seconds"]),
        "notify_channel": row["notify_channel"],
        "enabled": bool(row["enabled"]),
        "last_baseline_time": row["last_baseline_time"],
        "last_checked_at": row["last_checked_at"],
        "last_status": row["last_status"],
        "last_error": row["last_error"],
        "replay_cursor": int(row["replay_cursor"] or 3),
        "consecutive_errors": int(row["consecutive_errors"] or 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_alert_history(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "rule_id": row["rule_id"],
        "event_key": row["event_key"],
        "symbol": row["symbol"],
        "timeframe": row["timeframe"],
        "feed_type": row["feed_type"],
        "is_replay": bool(row["is_replay"]),
        "is_synthetic": bool(row["is_synthetic"]),
        "formed_time": row["formed_time"],
        "direction": row["direction"],
        "fvg_lower": float(row["fvg_lower"]),
        "fvg_upper": float(row["fvg_upper"]),
        "fvg_size": float(row["fvg_size"]),
        "fvg_midpoint": float(row["fvg_midpoint"]),
        "message_text": row["message_text"],
        "status": row["status"],
        "error_detail": row["error_detail"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _row_to_draft(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row["payload_json"])
    return {
        "draft_id": row["id"],
        "session_id": row["session_id"],
        "status": row["status"],
        "payload": payload,
        "confirmed_rule_id": row["confirmed_rule_id"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


# ---------------------------------------------------------------------------
# Alert Rule CRUD
# ---------------------------------------------------------------------------


def create_alert_rule(
    *,
    name: str,
    symbol: str,
    timeframe: str = "15m",
    feed_type: str = "replay",
    source_ref: str = "",
    pattern_type: str = "fvg",
    direction: str = "ALL",
    min_size: float = 0.0,
    poll_interval_seconds: int = 60,
    notify_channel: str = "telegram",
    enabled: bool = True,
    replay_cursor: int = 3,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    initialize_database(db_path=db_path, quiet=True)
    fields = _normalize_rule_fields(
        name=name,
        symbol=symbol,
        timeframe=timeframe,
        feed_type=feed_type,
        source_ref=source_ref,
        pattern_type=pattern_type,
        direction=direction,
        min_size=min_size,
        poll_interval_seconds=poll_interval_seconds,
        notify_channel=notify_channel,
        enabled=enabled,
    )
    _validate_rule_source_ref(fields["feed_type"], fields["source_ref"], db_path=db_path)
    cursor_val = max(3, int(replay_cursor))
    now = _utc_now_iso()
    with open_connection(db_path=db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO alert_rules (
                name, symbol, timeframe, feed_type, source_ref, pattern_type,
                direction, min_size, poll_interval_seconds, notify_channel,
                enabled, replay_cursor, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fields["name"],
                fields["symbol"],
                fields["timeframe"],
                fields["feed_type"],
                fields["source_ref"],
                fields["pattern_type"],
                fields["direction"],
                fields["min_size"],
                fields["poll_interval_seconds"],
                fields["notify_channel"],
                fields["enabled"],
                cursor_val,
                now,
                now,
            ),
        )
        rule_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (rule_id,)).fetchone()
        return _row_to_rule(row)


def list_alert_rules(
    *,
    enabled_only: bool = False,
    symbol: str | None = None,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path, readonly=True) as conn:
        clauses: list[str] = []
        params: list[Any] = []
        if enabled_only:
            clauses.append("enabled = 1")
        if symbol and symbol.strip():
            clauses.append("UPPER(symbol) = ?")
            params.append(symbol.strip().upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM alert_rules {where} ORDER BY id DESC",
            tuple(params),
        ).fetchall()
        return [_row_to_rule(r) for r in rows]


def get_alert_rule(rule_id: int, db_path: Path | str | None = None) -> dict[str, Any] | None:
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path, readonly=True) as conn:
        row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (int(rule_id),)).fetchone()
        return _row_to_rule(row) if row else None


def update_alert_rule(
    rule_id: int,
    updates: dict[str, Any],
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    initialize_database(db_path=db_path, quiet=True)
    existing = get_alert_rule(rule_id, db_path=db_path)
    if existing is None:
        return None

    merged = _normalize_rule_fields(
        name=updates.get("name", existing["name"]),
        symbol=updates.get("symbol", existing["symbol"]),
        timeframe=updates.get("timeframe", existing["timeframe"]),
        feed_type=updates.get("feed_type", existing["feed_type"]),
        source_ref=updates.get("source_ref", existing["source_ref"]),
        pattern_type=updates.get("pattern_type", existing["pattern_type"]),
        direction=updates.get("direction", existing["direction"]),
        min_size=updates.get("min_size", existing["min_size"]),
        poll_interval_seconds=updates.get(
            "poll_interval_seconds", existing["poll_interval_seconds"]
        ),
        notify_channel=updates.get("notify_channel", existing["notify_channel"]),
        enabled=updates.get("enabled", existing["enabled"]),
    )
    _validate_rule_source_ref(merged["feed_type"], merged["source_ref"], db_path=db_path)
    replay_cursor = max(3, int(updates.get("replay_cursor", existing["replay_cursor"])))
    now = _utc_now_iso()
    with open_connection(db_path=db_path) as conn:
        conn.execute(
            """
            UPDATE alert_rules
            SET name = ?, symbol = ?, timeframe = ?, feed_type = ?, source_ref = ?,
                pattern_type = ?, direction = ?, min_size = ?, poll_interval_seconds = ?,
                notify_channel = ?, enabled = ?, replay_cursor = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                merged["name"],
                merged["symbol"],
                merged["timeframe"],
                merged["feed_type"],
                merged["source_ref"],
                merged["pattern_type"],
                merged["direction"],
                merged["min_size"],
                merged["poll_interval_seconds"],
                merged["notify_channel"],
                merged["enabled"],
                replay_cursor,
                now,
                int(rule_id),
            ),
        )
        row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (int(rule_id),)).fetchone()
        return _row_to_rule(row)


def delete_alert_rule(rule_id: int, db_path: Path | str | None = None) -> bool:
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as conn:
        cur = conn.execute("DELETE FROM alert_rules WHERE id = ?", (int(rule_id),))
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Session-Bound Draft Lifecycle (Confirmation Guardrail)
# ---------------------------------------------------------------------------


def create_alert_rule_draft(
    *,
    session_id: str,
    raw_text: str,
    name: str,
    symbol: str,
    timeframe: str = "15m",
    feed_type: str = "yahoo_finance",
    source_ref: str = "",
    direction: str = "ALL",
    min_size: float = 0.0,
    poll_interval_seconds: int = 60,
    notify_channel: str = "telegram",
    enabled: bool = True,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    initialize_database(db_path=db_path, quiet=True)
    fields = _normalize_rule_fields(
        name=name,
        symbol=symbol,
        timeframe=timeframe,
        feed_type=feed_type,
        source_ref=source_ref,
        pattern_type="fvg",
        direction=direction,
        min_size=min_size,
        poll_interval_seconds=poll_interval_seconds,
        notify_channel=notify_channel,
        enabled=enabled,
    )
    payload = {
        **fields,
        "enabled": bool(fields["enabled"]),
        "raw_text": (raw_text or "").strip(),
    }
    draft_id = f"alertdraft-{uuid.uuid4().hex[:12]}"
    now = _utc_now_iso()
    with open_connection(db_path=db_path) as conn:
        conn.execute(
            """
            INSERT INTO alert_rule_drafts (
                id, session_id, status, payload_json, created_at, updated_at
            )
            VALUES (?, ?, 'pending', ?, ?, ?)
            """,
            (draft_id, session_id, json.dumps(payload, ensure_ascii=False), now, now),
        )
        row = conn.execute("SELECT * FROM alert_rule_drafts WHERE id = ?", (draft_id,)).fetchone()
        return _row_to_draft(row)


def list_session_alert_drafts(
    session_id: str,
    *,
    status: str | None = "pending",
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path, readonly=True) as conn:
        if status:
            rows = conn.execute(
                """
                SELECT * FROM alert_rule_drafts
                WHERE session_id = ? AND status = ?
                ORDER BY created_at ASC
                """,
                (session_id, status),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM alert_rule_drafts
                WHERE session_id = ?
                ORDER BY created_at ASC
                """,
                (session_id,),
            ).fetchall()
        return [_row_to_draft(r) for r in rows]


def confirm_alert_rule_draft(
    *,
    session_id: str,
    draft_id: str,
    overrides: dict[str, Any] | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    initialize_database(db_path=db_path, quiet=True)
    overrides = overrides or {}
    with open_connection(db_path=db_path) as conn:
        row = conn.execute(
            "SELECT * FROM alert_rule_drafts WHERE id = ? AND session_id = ?",
            (draft_id, session_id),
        ).fetchone()
        if row is None:
            raise LookupError("找不到屬於此對話的監控規則草稿。")
        if row["status"] != "pending":
            raise ValueError(f"草稿狀態為 {row['status']}，不可重複確認或取消。")

        payload = json.loads(row["payload_json"])
        merged = _normalize_rule_fields(
            name=overrides.get("name", payload.get("name", "")),
            symbol=overrides.get("symbol", payload.get("symbol", "")),
            timeframe=overrides.get("timeframe", payload.get("timeframe", "15m")),
            feed_type=overrides.get("feed_type", payload.get("feed_type", "yahoo_finance")),
            source_ref=overrides.get("source_ref", payload.get("source_ref", "")),
            pattern_type="fvg",
            direction=overrides.get("direction", payload.get("direction", "ALL")),
            min_size=overrides.get("min_size", payload.get("min_size", 0.0)),
            poll_interval_seconds=overrides.get(
                "poll_interval_seconds", payload.get("poll_interval_seconds", 60)
            ),
            notify_channel=overrides.get(
                "notify_channel", payload.get("notify_channel", "telegram")
            ),
            enabled=overrides.get("enabled", payload.get("enabled", True)),
        )
        _validate_rule_source_ref(merged["feed_type"], merged["source_ref"], db_path=db_path)
        now = _utc_now_iso()
        cur = conn.execute(
            """
            INSERT INTO alert_rules (
                name, symbol, timeframe, feed_type, source_ref, pattern_type,
                direction, min_size, poll_interval_seconds, notify_channel,
                enabled, replay_cursor, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 3, ?, ?)
            """,
            (
                merged["name"],
                merged["symbol"],
                merged["timeframe"],
                merged["feed_type"],
                merged["source_ref"],
                merged["pattern_type"],
                merged["direction"],
                merged["min_size"],
                merged["poll_interval_seconds"],
                merged["notify_channel"],
                merged["enabled"],
                now,
                now,
            ),
        )
        rule_id = int(cur.lastrowid)
        conn.execute(
            """
            UPDATE alert_rule_drafts
            SET status = 'confirmed', confirmed_rule_id = ?, updated_at = ?
            WHERE id = ? AND session_id = ? AND status = 'pending'
            """,
            (rule_id, now, draft_id, session_id),
        )
        rule_row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (rule_id,)).fetchone()
        draft_row = conn.execute("SELECT * FROM alert_rule_drafts WHERE id = ?", (draft_id,)).fetchone()
        return {
            "draft": _row_to_draft(draft_row),
            "rule": _row_to_rule(rule_row),
        }


def cancel_alert_rule_draft(
    *,
    session_id: str,
    draft_id: str,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as conn:
        row = conn.execute(
            "SELECT * FROM alert_rule_drafts WHERE id = ? AND session_id = ?",
            (draft_id, session_id),
        ).fetchone()
        if row is None:
            raise LookupError("找不到屬於此對話的監控規則草稿。")
        if row["status"] != "pending":
            raise ValueError(f"草稿狀態為 {row['status']}，不可取消。")
        now = _utc_now_iso()
        conn.execute(
            """
            UPDATE alert_rule_drafts
            SET status = 'cancelled', updated_at = ?
            WHERE id = ? AND session_id = ? AND status = 'pending'
            """,
            (now, draft_id, session_id),
        )
        draft_row = conn.execute("SELECT * FROM alert_rule_drafts WHERE id = ?", (draft_id,)).fetchone()
        return _row_to_draft(draft_row)


# ---------------------------------------------------------------------------
# FVG Scanning, Deduplication & Notification Dispatch
# ---------------------------------------------------------------------------


def format_fvg_alert_message(
    *,
    rule: dict[str, Any],
    fvg: dict[str, Any],
    source_label: str,
    is_replay: bool,
    is_synthetic: bool,
    delay_info: str,
) -> str:
    tags: list[str] = []
    if is_replay:
        tags.append("歷史回放")
    if is_synthetic:
        tags.append("合成資料")
    if not tags:
        tags.append("外部行情")
    tag_str = " / ".join(tags)
    dir_zh = "多頭 Bullish FVG" if fvg["direction"] == "LONG" else "空頭 Bearish FVG"
    lines = [
        f"[TradeLab 型態通知｜{tag_str}]",
        f"規則：{rule['name']} (#{rule['id']})",
        f"商品：{rule['symbol']} | 週期：{rule['timeframe']}",
        f"型態：{dir_zh}",
        f"成立時間：{fvg['formed_time']}",
        f"區間：{fvg['lower']:.4f} ~ {fvg['upper']:.4f}（大小：{fvg['size']:.4f}）",
        f"50% 位置：{fvg['midpoint']:.4f}",
        f"行情來源：{source_label}（{delay_info}）",
        "註：此通知僅代表型態成立，不構成交易建議或保證獲利。",
    ]
    return "\n".join(lines)


def scan_rule_once(
    rule_id: int,
    *,
    advance_replay: bool = False,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Run one scan cycle for an alert rule with per-rule lock and deduplication."""
    initialize_database(db_path=db_path, quiet=True)
    lock = _get_rule_lock(int(rule_id))
    if not lock.acquire(blocking=False):
        return {
            "rule_id": rule_id,
            "ok": False,
            "status": "locked",
            "message": "此規則正在掃描中，略過重複執行。",
            "new_alerts": [],
        }

    try:
        rule = get_alert_rule(rule_id, db_path=db_path)
        if rule is None:
            raise LookupError(f"找不到監控規則 #{rule_id}")

        cursor_to_use = int(rule["replay_cursor"] or 3)
        if rule["feed_type"] == "replay" and advance_replay:
            cursor_to_use += 1

        feed = get_feed(rule["feed_type"])
        feed_res = feed.fetch_closed_bars(
            symbol=rule["symbol"],
            timeframe=rule["timeframe"],
            source_ref=rule["source_ref"],
            replay_cursor=cursor_to_use,
            db_path=db_path,
        )
        now = _utc_now_iso()

        if feed_res.status == "error":
            with open_connection(db_path=db_path) as conn:
                conn.execute(
                    """
                    UPDATE alert_rules
                    SET last_checked_at = ?, last_status = 'error', last_error = ?,
                        consecutive_errors = consecutive_errors + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, feed_res.error or "行情取得失敗", now, rule_id),
                )
            return {
                "rule_id": rule_id,
                "ok": False,
                "status": "error",
                "error": feed_res.error,
                "feed": {
                    "source_label": feed_res.source_label,
                    "delay_info": feed_res.delay_info,
                    "is_replay": feed_res.is_replay,
                    "is_synthetic": feed_res.is_synthetic,
                },
                "new_alerts": [],
            }

        bars = feed_res.bars
        if not bars or len(bars) < 3:
            with open_connection(db_path=db_path) as conn:
                conn.execute(
                    """
                    UPDATE alert_rules
                    SET last_checked_at = ?, last_status = 'insufficient_bars',
                        last_error = NULL, consecutive_errors = 0, updated_at = ?
                    WHERE id = ?
                    """,
                    (now, now, rule_id),
                )
            return {
                "rule_id": rule_id,
                "ok": True,
                "status": "insufficient_bars",
                "bars_count": len(bars),
                "new_alerts": [],
            }

        latest_ts = str(bars[-1]["timestamp"])
        total_bars = int(feed_res.extra.get("total_bars", len(bars)))
        effective_cursor = min(cursor_to_use, total_bars) if rule["feed_type"] == "replay" else cursor_to_use

        # For non-replay feeds, establish baseline on first successful check
        # so startup never floods historical FVGs.
        if rule["feed_type"] != "replay" and not rule["last_baseline_time"]:
            with open_connection(db_path=db_path) as conn:
                conn.execute(
                    """
                    UPDATE alert_rules
                    SET last_baseline_time = ?, last_checked_at = ?,
                        last_status = 'baseline_set', last_error = NULL,
                        consecutive_errors = 0, updated_at = ?
                    WHERE id = ?
                    """,
                    (latest_ts, now, now, rule_id),
                )
            return {
                "rule_id": rule_id,
                "ok": True,
                "status": "baseline_set",
                "baseline_time": latest_ts,
                "bars_count": len(bars),
                "new_alerts": [],
            }

        detector = FVGPatternDetector()
        fvgs = detector.detect(
            bars,
            symbol=rule["symbol"],
            timeframe=rule["timeframe"],
            direction=rule["direction"],
            min_size=rule["min_size"],
            lookahead_bars=None,
        )

        baseline = rule["last_baseline_time"]
        candidate_fvgs: list[dict[str, Any]] = []
        for fvg in fvgs:
            if rule["feed_type"] != "replay" and baseline and str(fvg["formed_time"]) <= str(baseline):
                continue
            candidate_fvgs.append(fvg)

        new_alerts: list[dict[str, Any]] = []
        for fvg in candidate_fvgs:
            event_key = (
                f"{rule_id}|{rule['feed_type']}|{rule['symbol']}|{rule['timeframe']}|"
                f"{fvg['formed_time']}|{fvg['direction']}"
            )
            msg_text = format_fvg_alert_message(
                rule=rule,
                fvg=fvg,
                source_label=feed_res.source_label,
                is_replay=feed_res.is_replay,
                is_synthetic=feed_res.is_synthetic,
                delay_info=feed_res.delay_info,
            )

            alert_id: int | None = None
            with open_connection(db_path=db_path) as conn:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO alert_history (
                        rule_id, event_key, symbol, timeframe, feed_type,
                        is_replay, is_synthetic, formed_time, direction,
                        fvg_lower, fvg_upper, fvg_size, fvg_midpoint,
                        message_text, status, error_detail, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?)
                    """,
                    (
                        rule_id,
                        event_key,
                        rule["symbol"],
                        rule["timeframe"],
                        rule["feed_type"],
                        1 if feed_res.is_replay else 0,
                        1 if feed_res.is_synthetic else 0,
                        fvg["formed_time"],
                        fvg["direction"],
                        float(fvg["lower"]),
                        float(fvg["upper"]),
                        float(fvg["size"]),
                        float(fvg["midpoint"]),
                        msg_text,
                        now,
                        now,
                    ),
                )
                if cur.rowcount == 0:
                    continue
                alert_id = int(cur.lastrowid)

            send_res = send_telegram_message(
                msg_text,
                force_simulated=(rule["notify_channel"] == "simulated"),
            )
            final_status = send_res["status"]
            if final_status not in VALID_ALERT_STATUSES:
                final_status = "failed"
            upd_time = _utc_now_iso()

            with open_connection(db_path=db_path) as conn:
                conn.execute(
                    """
                    UPDATE alert_history
                    SET status = ?, error_detail = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (final_status, send_res.get("error"), upd_time, alert_id),
                )
                row = conn.execute(
                    "SELECT * FROM alert_history WHERE id = ?", (alert_id,)
                ).fetchone()
                if row:
                    new_alerts.append(_row_to_alert_history(row))

        with open_connection(db_path=db_path) as conn:
            conn.execute(
                """
                UPDATE alert_rules
                SET last_baseline_time = ?, last_checked_at = ?,
                    last_status = 'ok', last_error = NULL,
                    consecutive_errors = 0, replay_cursor = ?, updated_at = ?
                WHERE id = ?
                """,
                (latest_ts, now, effective_cursor, now, rule_id),
            )

        return {
            "rule_id": rule_id,
            "ok": True,
            "status": "ok",
            "bars_count": len(bars),
            "replay_cursor": effective_cursor,
            "latest_bar_time": latest_ts,
            "feed": {
                "source_label": feed_res.source_label,
                "delay_info": feed_res.delay_info,
                "is_replay": feed_res.is_replay,
                "is_synthetic": feed_res.is_synthetic,
                "total_bars": total_bars,
            },
            "new_alerts": new_alerts,
        }
    finally:
        lock.release()


def list_alert_history(
    *,
    rule_id: int | None = None,
    symbol: str | None = None,
    status: str | None = None,
    limit: int = 100,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path, readonly=True) as conn:
        clauses: list[str] = []
        params: list[Any] = []
        if rule_id is not None:
            clauses.append("rule_id = ?")
            params.append(int(rule_id))
        if symbol and symbol.strip():
            clauses.append("UPPER(symbol) = ?")
            params.append(symbol.strip().upper())
        if status and status.strip():
            clauses.append("status = ?")
            params.append(status.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(int(limit), 500))
        rows = conn.execute(
            f"SELECT * FROM alert_history {where} ORDER BY id DESC LIMIT ?",
            (*params, safe_limit),
        ).fetchall()
        return [_row_to_alert_history(r) for r in rows]


def send_manual_test_alert(
    *,
    message: str | None = None,
    force_simulated: bool = False,
) -> dict[str, Any]:
    text = (message or "").strip() or (
        "[TradeLab 測試通知]\n"
        "此訊息為手動測試通知，用於驗證 Telegram Bot 連線與本地模擬通知機制。\n"
        "註：不構成任何交易建議。"
    )
    res = send_telegram_message(text, force_simulated=force_simulated)
    return {
        **res,
        "telegram_status": check_telegram_status(),
    }


# ---------------------------------------------------------------------------
# Singleton Background Monitor Worker
# ---------------------------------------------------------------------------


class MonitorWorker:
    """Background polling thread for enabled non-replay alert rules."""

    def __init__(self, db_path: Path | str | None = None, tick_seconds: float = 2.0) -> None:
        self._db_path = db_path
        self._tick_seconds = tick_seconds
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._next_run_at: dict[int, float] = {}
        self._last_loop_at: str | None = None
        self._last_error: str | None = None

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="TradeLabMonitorWorker",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, timeout: float = 5.0) -> bool:
        with self._lock:
            thread = self._thread
            if thread is None:
                return False
            self._stop_event.set()
        thread.join(timeout=timeout)
        with self._lock:
            self._thread = None
        return True

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def get_status(self) -> dict[str, Any]:
        rules = list_alert_rules(db_path=self._db_path)
        enabled_count = sum(1 for r in rules if r["enabled"])
        return {
            "running": self.is_running(),
            "last_loop_at": self._last_loop_at,
            "last_error": self._last_error,
            "total_rules": len(rules),
            "enabled_rules": enabled_count,
            "telegram": check_telegram_status(),
        }

    def run_pending_once(self) -> list[dict[str, Any]]:
        """Execute one due check across enabled non-replay rules (useful for testing)."""
        results: list[dict[str, Any]] = []
        now_mono = time.monotonic()
        self._last_loop_at = _utc_now_iso()
        rules = list_alert_rules(enabled_only=True, db_path=self._db_path)
        for rule in rules:
            if rule["feed_type"] == "replay":
                continue
            rid = int(rule["id"])
            due_at = self._next_run_at.get(rid, 0.0)
            if now_mono < due_at:
                continue
            res = scan_rule_once(rid, advance_replay=False, db_path=self._db_path)
            results.append(res)
            base_interval = max(5, int(rule["poll_interval_seconds"]))
            if res.get("ok"):
                self._next_run_at[rid] = now_mono + base_interval
            else:
                updated = get_alert_rule(rid, db_path=self._db_path)
                errs = int(updated["consecutive_errors"]) if updated else 1
                backoff = min(600, base_interval * (2 ** min(errs, 4)))
                self._next_run_at[rid] = now_mono + backoff
        return results

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.run_pending_once()
                self._last_error = None
            except Exception as exc:  # pragma: no cover - defensive loop guard
                self._last_error = str(exc)
            self._stop_event.wait(self._tick_seconds)


monitor_worker = MonitorWorker()
