import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection
from app.services.journal_service import _normalize_date


def _parse_dt(ts_str: str) -> datetime:
    return datetime.fromisoformat(ts_str.strip())


def _safe_round(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def compute_trade_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute exact objective trade performance metrics without NaN/Infinity."""
    if not trades:
        return {
            "has_data": False,
            "total": 0,
            "wins": 0,
            "losses": 0,
            "breakeven": 0,
            "win_rate": None,
            "total_net_pnl": 0.0,
            "gross_profit": 0.0,
            "gross_loss": 0.0,
            "avg_win": None,
            "avg_loss": None,
            "expectancy": None,
            "profit_factor": None,
            "profit_factor_note": "無交易資料",
            "max_drawdown": 0.0,
            "max_consecutive_wins": 0,
            "max_consecutive_losses": 0,
            "unit_note": "net_pnl 沿用原始資料數值，未假設幣別或單位。",
        }

    ordered = sorted(trades, key=lambda t: (str(t["exit_time"]), int(t["id"])))
    total = len(ordered)
    pnls = [float(t["net_pnl"]) for t in ordered]

    win_pnls = [p for p in pnls if p > 0]
    loss_pnls = [p for p in pnls if p < 0]
    wins = len(win_pnls)
    losses = len(loss_pnls)
    breakeven = total - wins - losses

    total_net_pnl = sum(pnls)
    gross_profit = sum(win_pnls)
    gross_loss = sum(loss_pnls)

    win_rate = round(wins / total * 100, 2)
    avg_win = round(gross_profit / wins, 2) if wins > 0 else None
    avg_loss = round(gross_loss / losses, 2) if losses > 0 else None
    expectancy = round(total_net_pnl / total, 2)

    if losses == 0 or abs(gross_loss) == 0:
        profit_factor = None
        pf_note = "無虧損交易，Profit Factor 未定義"
    else:
        profit_factor = round(gross_profit / abs(gross_loss), 2)
        pf_note = None

    # Maximum drawdown on cumulative realized net_pnl curve starting at 0
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    cur_wins = 0
    cur_losses = 0
    max_consec_wins = 0
    max_consec_losses = 0

    for p in pnls:
        cum += p
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd

        if p > 0:
            cur_wins += 1
            cur_losses = 0
            if cur_wins > max_consec_wins:
                max_consec_wins = cur_wins
        elif p < 0:
            cur_losses += 1
            cur_wins = 0
            if cur_losses > max_consec_losses:
                max_consec_losses = cur_losses
        else:
            cur_wins = 0
            cur_losses = 0

    return {
        "has_data": True,
        "total": total,
        "wins": wins,
        "losses": losses,
        "breakeven": breakeven,
        "win_rate": win_rate,
        "total_net_pnl": _safe_round(total_net_pnl),
        "gross_profit": _safe_round(gross_profit),
        "gross_loss": _safe_round(gross_loss),
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "expectancy": expectancy,
        "profit_factor": profit_factor,
        "profit_factor_note": pf_note,
        "max_drawdown": _safe_round(max_dd),
        "max_drawdown_note": "以依出場時間排序的累積已實現淨損益曲線計算（初始為 0），不含未實現損益。",
        "max_consecutive_wins": max_consec_wins,
        "max_consecutive_losses": max_consec_losses,
        "unit_note": "net_pnl 沿用原始資料數值，未假設幣別或單位。",
    }


def _fetch_filtered_trades(
    *,
    symbol: str | None = None,
    side: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    conditions: list[str] = []
    params: list[Any] = []

    if symbol and symbol.strip():
        conditions.append("symbol = ?")
        params.append(symbol.strip().upper())

    if side and side.strip():
        clean_side = side.strip().upper()
        if clean_side not in ("LONG", "SHORT"):
            raise ValueError("side 必須是 LONG 或 SHORT")
        conditions.append("side = ?")
        params.append(clean_side)

    if date_from and date_from.strip():
        conditions.append("substr(exit_time, 1, 10) >= ?")
        params.append(_normalize_date(date_from))

    if date_to and date_to.strip():
        conditions.append("substr(exit_time, 1, 10) <= ?")
        params.append(_normalize_date(date_to))

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    try:
        with open_connection(db_path=db_path, readonly=True) as connection:
            rows = connection.execute(
                f"""
                SELECT id, symbol, side, entry_time, exit_time,
                       quantity, entry_price, exit_price, net_pnl, notes
                FROM trades
                {where_clause}
                ORDER BY exit_time ASC, id ASC
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def get_performance_analysis(
    *,
    symbol: str | None = None,
    side: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    timezone_offset_hours: float | None = None,
    custom_sessions: list[dict[str, Any]] | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Compute multi-dimensional objective trade performance analysis."""
    trades = _fetch_filtered_trades(
        symbol=symbol,
        side=side,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )
    overall = compute_trade_metrics(trades)

    offset_hours = float(timezone_offset_hours or 0.0)
    time_basis = (
        "原始紀錄時間（資料未包含時區資訊，未自行假設時區）"
        if offset_hours == 0.0
        else f"原始紀錄時間位移 {offset_hours:+.1f} 小時（僅供分析對齊，原始資料無時區欄位）"
    )

    # Group by symbol
    sym_groups: dict[str, list[dict[str, Any]]] = {}
    side_groups: dict[str, list[dict[str, Any]]] = {}
    hour_groups: dict[str, list[dict[str, Any]]] = {}

    for t in trades:
        sym_groups.setdefault(t["symbol"], []).append(t)
        side_groups.setdefault(t["side"], []).append(t)
        entry_dt = _parse_dt(t["entry_time"]) + timedelta(hours=offset_hours)
        hour_key = f"{entry_dt.hour:02d}:00-{entry_dt.hour:02d}:59"
        hour_groups.setdefault(hour_key, []).append(t)

    by_symbol = {
        k: compute_trade_metrics(v) for k, v in sorted(sym_groups.items())
    }
    by_side = {
        k: compute_trade_metrics(v) for k, v in sorted(side_groups.items())
    }
    by_hour = {
        k: compute_trade_metrics(v) for k, v in sorted(hour_groups.items())
    }

    by_custom_session: dict[str, Any] = {}
    if custom_sessions:
        for sess in custom_sessions:
            name = str(sess.get("name", "")).strip()
            start_h = int(sess["start_hour"])
            end_h = int(sess["end_hour"])
            if not name or not (0 <= start_h <= 23) or not (0 <= end_h <= 23):
                raise ValueError("自訂時段須包含有效名稱與 0~23 的 start_hour / end_hour")
            matched = []
            for t in trades:
                h = (_parse_dt(t["entry_time"]) + timedelta(hours=offset_hours)).hour
                if start_h <= end_h:
                    in_range = start_h <= h <= end_h
                else:
                    in_range = h >= start_h or h <= end_h
                if in_range:
                    matched.append(t)
            by_custom_session[name] = compute_trade_metrics(matched)

    return {
        "filters": {
            "symbol": symbol.strip().upper() if symbol and symbol.strip() else None,
            "side": side.strip().upper() if side and side.strip() else None,
            "date_from": date_from,
            "date_to": date_to,
        },
        "time_basis": time_basis,
        "overall": overall,
        "by_symbol": by_symbol,
        "by_side": by_side,
        "by_entry_hour": by_hour,
        "by_custom_session": by_custom_session,
    }


def analyze_journal_behavior(
    *,
    symbol: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Analyze subjective trade journals, mistakes, rule compliance, and linked trade metrics."""
    j_conds: list[str] = []
    j_params: list[Any] = []
    if symbol and symbol.strip():
        j_conds.append("symbol = ?")
        j_params.append(symbol.strip().upper())
    if date_from and date_from.strip():
        j_conds.append("journal_date >= ?")
        j_params.append(_normalize_date(date_from))
    if date_to and date_to.strip():
        j_conds.append("journal_date <= ?")
        j_params.append(_normalize_date(date_to))

    j_where = f"WHERE {' AND '.join(j_conds)}" if j_conds else ""

    all_trades = _fetch_filtered_trades(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )
    trades_by_id = {int(t["id"]): t for t in all_trades}

    try:
        with open_connection(db_path=db_path, readonly=True) as connection:
            j_rows = connection.execute(
                f"SELECT * FROM trade_journals {j_where} ORDER BY journal_date DESC, id DESC",
                j_params,
            ).fetchall()

            link_rows = connection.execute(
                """
                SELECT l.journal_id, l.trade_id
                FROM journal_trade_links l
                JOIN trades t ON t.id = l.trade_id
                """
            ).fetchall()
    except Exception:
        j_rows = []
        link_rows = []

    links_by_journal: dict[int, list[int]] = {}
    for lr in link_rows:
        links_by_journal.setdefault(int(lr["journal_id"]), []).append(int(lr["trade_id"]))

    type_counts: Counter[str] = Counter()
    rule_counts: Counter[str] = Counter()
    mistake_counts: Counter[str] = Counter()
    strategy_counts: Counter[str] = Counter()
    emotion_counts: Counter[str] = Counter()

    yes_trade_ids: set[int] = set()
    no_trade_ids: set[int] = set()
    linked_trade_ids_all: set[int] = set()

    sample_evidence: list[dict[str, Any]] = []

    for row in j_rows:
        jid = int(row["id"])
        type_counts[row["journal_type"]] += 1
        fr = row["followed_rules"]
        rule_counts[fr] += 1

        mistakes = json.loads(row["mistakes_json"] or "[]")
        for m in mistakes:
            mistake_counts[m] += 1

        if row["strategy_name"]:
            strategy_counts[row["strategy_name"]] += 1
        if row["emotion_state"]:
            emotion_counts[row["emotion_state"]] += 1

        linked_ids = [
            tid for tid in links_by_journal.get(jid, [])
            if tid in trades_by_id or not (symbol or date_from or date_to)
        ]
        # Fetch any linked trade even if outside date filter? Keep consistent with scope if filtered,
        # or only include trades present in trades_by_id when filtered.
        valid_linked_ids = [tid for tid in linked_ids if tid in trades_by_id]
        linked_trade_ids_all.update(valid_linked_ids)

        if fr == "yes":
            yes_trade_ids.update(valid_linked_ids)
        elif fr == "no":
            no_trade_ids.update(valid_linked_ids)

        if len(sample_evidence) < 10:
            sample_evidence.append(
                {
                    "journal_id": jid,
                    "journal_date": row["journal_date"],
                    "journal_type": row["journal_type"],
                    "symbol": row["symbol"],
                    "strategy_name": row["strategy_name"],
                    "emotion_state": row["emotion_state"],
                    "followed_rules": fr,
                    "mistakes": mistakes,
                    "raw_text": row["raw_text"],
                    "linked_trade_ids": valid_linked_ids,
                }
            )

    # Detect and exclude conflicting classifications (same trade marked both yes and no)
    conflicting_ids = sorted(yes_trade_ids & no_trade_ids)
    clean_yes_ids = sorted(yes_trade_ids - set(conflicting_ids))
    clean_no_ids = sorted(no_trade_ids - set(conflicting_ids))

    yes_trades = [trades_by_id[tid] for tid in clean_yes_ids]
    no_trades = [trades_by_id[tid] for tid in clean_no_ids]

    total_trades_in_scope = len(all_trades)
    coverage_pct = (
        round(len(linked_trade_ids_all) / total_trades_in_scope * 100, 2)
        if total_trades_in_scope > 0
        else 0.0
    )

    # Loss-streak post-trade behavior check (strictly chronological)
    loss_streak_events: list[dict[str, Any]] = []
    ordered_trades = sorted(all_trades, key=lambda t: (str(t["exit_time"]), int(t["id"])))
    journals_by_trade: dict[int, list[dict[str, Any]]] = {}
    for row in j_rows:
        jid = int(row["id"])
        for tid in links_by_journal.get(jid, []):
            journals_by_trade.setdefault(tid, []).append(
                {
                    "journal_id": jid,
                    "followed_rules": row["followed_rules"],
                    "emotion_state": row["emotion_state"],
                    "mistakes": json.loads(row["mistakes_json"] or "[]"),
                }
            )

    consec_losses = 0
    for idx, t in enumerate(ordered_trades):
        if consec_losses >= 2:
            tid = int(t["id"])
            loss_streak_events.append(
                {
                    "after_consecutive_losses": consec_losses,
                    "next_trade_id": tid,
                    "next_trade_symbol": t["symbol"],
                    "next_trade_net_pnl": t["net_pnl"],
                    "linked_journals": journals_by_trade.get(tid, []),
                }
            )
        if float(t["net_pnl"]) < 0:
            consec_losses += 1
        else:
            consec_losses = 0

    return {
        "total_journals": len(j_rows),
        "by_type": dict(type_counts),
        "followed_rules_counts": {
            "yes": rule_counts.get("yes", 0),
            "no": rule_counts.get("no", 0),
            "unknown": rule_counts.get("unknown", 0),
        },
        "top_mistakes": [
            {"mistake": m, "count": c} for m, c in mistake_counts.most_common(10)
        ],
        "by_strategy": dict(strategy_counts),
        "by_emotion": dict(emotion_counts),
        "rule_compliance_comparison": {
            "followed_yes": compute_trade_metrics(yes_trades),
            "followed_no": compute_trade_metrics(no_trades),
            "conflicting_trade_ids": conflicting_ids,
            "excluded_unknown_journals": rule_counts.get("unknown", 0),
            "total_trades_in_scope": total_trades_in_scope,
            "linked_trades_count": len(linked_trade_ids_all),
            "journal_coverage_pct": coverage_pct,
            "note": (
                "僅納入明確標記有遵守(yes)或未遵守(no)且已關聯交易之紀錄；"
                "未知狀態不混入任一組，未記錄日誌之交易亦不視為正常交易。"
            ),
        },
        "loss_streak_followups": {
            "event_count": len(loss_streak_events),
            "events": loss_streak_events[:10],
            "sufficient_data": any(e["linked_journals"] for e in loss_streak_events),
        },
        "sample_evidence": sample_evidence,
    }


def build_diagnosis_context(
    *,
    symbol: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    timezone_offset_hours: float | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Combine objective trade analytics and subjective journal behavior for AI diagnosis."""
    objective = get_performance_analysis(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        timezone_offset_hours=timezone_offset_hours,
        db_path=db_path,
    )
    subjective = analyze_journal_behavior(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )

    warnings: list[str] = []
    overall = objective["overall"]
    total_trades = overall["total"]
    comp = subjective["rule_compliance_comparison"]
    linked_count = comp["linked_trades_count"]
    total_journals = subjective["total_journals"]

    if total_trades == 0:
        warnings.append("查詢範圍內沒有客觀交易紀錄。")
    elif total_trades < 10:
        warnings.append(f"客觀交易樣本數僅 {total_trades} 筆（少於 10 筆），統計結論僅供參考，不得推斷策略長期有效性。")

    if total_journals == 0:
        warnings.append("查詢範圍內沒有主觀交易日誌，無法進行行為與規則遵守診斷。")
    elif linked_count == 0:
        warnings.append(
            f"雖有 {total_journals} 篇日誌，但均尚未關聯任何客觀交易（已關聯交易數 = 0），"
            "因此無法比較遵守與未遵守規則的客觀損益差異，未關聯日誌之交易不得歸類為未遵守規則。"
        )

    if comp["conflicting_trade_ids"]:
        warnings.append(
            f"偵測到衝突分類交易 ID {comp['conflicting_trade_ids']}，已於規則比較中排除。"
        )

    scope_label = (
        f"指定商品 {objective['filters']['symbol']}"
        if objective["filters"]["symbol"]
        else f"全部交易（包含 {', '.join(objective['by_symbol'].keys()) or '無'}）"
    )

    # Compact, unambiguous summary for LLM & UI direct rendering
    verified_lines = [
        f"### 客觀交易統計摘要（分析範圍：{scope_label}）",
        "",
        "| 指標 | 數值 | 說明 |",
        "|---|---:|---|",
        f"| 總交易筆數 | {overall['total']} | 獲利 {overall['wins']} / 虧損 {overall['losses']} / 平手 {overall['breakeven']} |",
        f"| 勝率 | {overall['win_rate'] if overall['win_rate'] is not None else '無'}% | 含損益兩平於分母 |",
        f"| 總淨損益 | {overall['total_net_pnl']} | 原始數值，未定義幣別 |",
        f"| 平均獲利 | {overall['avg_win'] if overall['avg_win'] is not None else '無'} | 僅計獲利交易 |",
        f"| 平均虧損 | {overall['avg_loss'] if overall['avg_loss'] is not None else '無'} | 僅計虧損交易 |",
        f"| 期望值 (Expectancy) | {overall['expectancy'] if overall['expectancy'] is not None else '無'} | 總淨損益 / 總交易筆數 |",
        f"| Profit Factor | {overall['profit_factor'] if overall['profit_factor'] is not None else '未定義'} | {overall.get('profit_factor_note') or '總獲利 / 總虧損絕對值'} |",
        f"| 最大回撤 | {overall['max_drawdown']} | 已實現累積淨損益曲線 |",
        "",
        f"- **主觀日誌總數**：{total_journals} 篇（有遵守 {subjective['followed_rules_counts']['yes']} / 未遵守 {subjective['followed_rules_counts']['no']} / 未知 {subjective['followed_rules_counts']['unknown']}）",
        f"- **已關聯日誌之客觀交易筆數**：{linked_count} / {total_trades} 筆（涵蓋率 {comp['journal_coverage_pct']}%）",
        f"- **能否比較規則遵守績效**：{'可' if linked_count > 0 else '否（目前無已關聯交易，禁止將未關聯交易歸類為遵守或未遵守）'}",
    ]

    return {
        "scope_label": scope_label,
        "can_compare_rule_compliance": linked_count > 0,
        "verified_summary_markdown": "\n".join(verified_lines),
        "objective_performance": objective,
        "subjective_behavior": subjective,
        "data_sufficiency_warnings": warnings,
        "analysis_disclaimer": (
            "統計觀察僅呈現相關性與歷史樣本分佈，不得直接推論為因果關係；"
            "不得因少數交易獲利就宣稱策略極為成功；不提供即時買賣或自動下單建議。"
        ),
    }



def get_dashboard_data(
    *,
    symbol: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Aggregate objective trade metrics, curves, journal behavior, and strategy summary for Dashboard."""
    from app.services.strategy_service import get_strategy_summary

    trades = _fetch_filtered_trades(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )
    perf = get_performance_analysis(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )
    behavior = analyze_journal_behavior(
        symbol=symbol,
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
    )
    strategy_summary = get_strategy_summary(symbol=symbol, db_path=db_path)

    # Build equity & drawdown curves ordered deterministically by (exit_time, id)
    ordered = sorted(trades, key=lambda t: (str(t["exit_time"]), int(t["id"])))
    equity_curve: list[dict[str, Any]] = []
    drawdown_curve: list[dict[str, Any]] = []
    cum = 0.0
    peak = 0.0
    for idx, t in enumerate(ordered, start=1):
        pnl = float(t["net_pnl"])
        cum += pnl
        if cum > peak:
            peak = cum
        dd = peak - cum
        equity_curve.append(
            {
                "index": idx,
                "trade_id": int(t["id"]),
                "symbol": t["symbol"],
                "exit_time": t["exit_time"],
                "net_pnl": round(pnl, 2),
                "cum_pnl": round(cum, 2),
            }
        )
        drawdown_curve.append(
            {
                "index": idx,
                "exit_time": t["exit_time"],
                "drawdown": round(dd, 2),
            }
        )

    # Available symbols from all trades for filter dropdown
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        sym_rows = connection.execute(
            "SELECT DISTINCT symbol FROM trades ORDER BY symbol ASC"
        ).fetchall()

    return {
        "filters": perf["filters"],
        "available_symbols": [r["symbol"] for r in sym_rows],
        "trade_summary": perf["overall"],
        "by_symbol": perf["by_symbol"],
        "by_side": perf["by_side"],
        "by_entry_hour": perf["by_entry_hour"],
        "equity_curve": equity_curve,
        "drawdown_curve": drawdown_curve,
        "behavior_summary": {
            "total_journals": behavior["total_journals"],
            "followed_rules_counts": behavior["followed_rules_counts"],
            "linked_trades_count": behavior["rule_compliance_comparison"]["linked_trades_count"],
            "journal_coverage_pct": behavior["rule_compliance_comparison"]["journal_coverage_pct"],
            "top_mistakes": behavior["top_mistakes"],
            "by_emotion": behavior["by_emotion"],
            "note": "未關聯交易的日誌不納入客觀績效歸因。",
        },
        "strategy_summary": strategy_summary,
    }
