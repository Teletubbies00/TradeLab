import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.database import initialize_database, open_connection
from app.services.analytics_service import compute_trade_metrics
from app.services.ohlcv_service import get_ohlcv_dataset, query_ohlcv_bars
from app.services.pattern_detector import FVGPatternDetector


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _align_to_tick(price: float, tick_size: float | None) -> float:
    if tick_size is None or tick_size <= 0:
        return round(price, 6)
    return round(round(price / tick_size) * tick_size, 6)


def _compute_pnl(
    direction: str,
    entry_price: float,
    exit_price: float,
    quantity: int,
    tick_size: float | None,
    tick_value: float | None,
    fee_per_side: float,
) -> tuple[float, float, float, str]:
    diff = (exit_price - entry_price) if direction == "LONG" else (entry_price - exit_price)
    if tick_size is not None and tick_value is not None:
        gross = (diff / tick_size) * tick_value * quantity
        unit = "currency"
    else:
        gross = diff * quantity
        unit = "price_points"

    cost = 2.0 * fee_per_side * quantity
    net = gross - cost
    return round(gross, 4), round(cost, 4), round(net, 4), unit


def run_fvg_backtest(
    dataset_id: int,
    *,
    direction: str = "ALL",
    start_time: str | None = None,
    end_time: str | None = None,
    min_fvg_size: float = 0.0,
    entry_mode: str = "limit_pullback",
    entry_level: str = "mid_50",
    order_expiry_bars: int = 10,
    stop_buffer_ticks: int = 0,
    reward_risk_ratio: float = 2.0,
    max_hold_bars: int = 30,
    quantity: int = 1,
    tick_size: float | None = None,
    tick_value: float | None = None,
    fee_per_side: float = 0.0,
    slippage_ticks: float = 0.0,
    strategy_note_id: int | None = None,
    save_run: bool = True,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run configurable FVG pullback backtest without look-ahead bias."""
    clean_dir = (direction or "ALL").strip().upper()
    if clean_dir not in ("ALL", "LONG", "SHORT"):
        raise ValueError("direction 必須為 ALL、LONG 或 SHORT")
    if entry_mode not in ("limit_pullback", "next_bar_open"):
        raise ValueError("entry_mode 必須為 limit_pullback 或 next_bar_open")
    if entry_level not in ("near", "mid_50", "far"):
        raise ValueError("entry_level 必須為 near、mid_50 或 far")
    if order_expiry_bars <= 0 or max_hold_bars <= 0 or quantity <= 0:
        raise ValueError("order_expiry_bars、max_hold_bars 與 quantity 必須大於 0")
    if reward_risk_ratio <= 0:
        raise ValueError("reward_risk_ratio 必須大於 0")
    if tick_size is not None and tick_size <= 0:
        raise ValueError("tick_size 必須大於 0")
    if tick_value is not None and tick_value <= 0:
        raise ValueError("tick_value 必須大於 0")
    if fee_per_side < 0 or slippage_ticks < 0 or stop_buffer_ticks < 0:
        raise ValueError("手續費、滑價與停損緩衝不能為負數")

    dataset = get_ohlcv_dataset(dataset_id, db_path=db_path)
    if not dataset:
        raise ValueError(f"找不到 OHLCV 資料集 #{dataset_id}")

    bars = query_ohlcv_bars(
        dataset_id,
        start_time=start_time,
        end_time=end_time,
        limit=None,
        db_path=db_path,
    )
    if len(bars) < 4:
        raise ValueError("K 線數量不足（至少需 4 根）以執行回測")

    detector = FVGPatternDetector()
    all_fvgs = detector.detect(
        bars,
        symbol=dataset["symbol"],
        timeframe=dataset["timeframe"],
        direction=clean_dir,
        min_size=min_fvg_size,
        tick_size=tick_size,
        lookahead_bars=None,
    )
    fvgs_by_formed_idx: dict[int, dict[str, Any]] = {
        f["formed_index"]: f for f in all_fvgs
    }

    slippage_price = (
        slippage_ticks * tick_size if tick_size is not None else slippage_ticks
    )
    buffer_price = (
        stop_buffer_ticks * tick_size if tick_size is not None else float(stop_buffer_ticks)
    )

    trades: list[dict[str, Any]] = []
    pending_order: dict[str, Any] | None = None
    open_pos: dict[str, Any] | None = None
    ambiguous_count = 0
    expired_order_count = 0
    skipped_zero_risk_count = 0

    for i, bar in enumerate(bars):
        ts = str(bar["timestamp"])
        b_open = float(bar["open"])
        b_high = float(bar["high"])
        b_low = float(bar["low"])
        b_close = float(bar["close"])

        # 1. Manage existing open position first
        if open_pos is not None:
            p_dir = open_pos["direction"]
            sl = open_pos["stop_loss"]
            tp = open_pos["take_profit"]
            held_bars = i - open_pos["entry_index"]
            exit_price: float | None = None
            exit_reason: str | None = None
            is_ambig = 0

            if p_dir == "LONG":
                if b_open <= sl:
                    exit_price = b_open - slippage_price
                    exit_reason = "gap_stop_loss"
                elif b_low <= sl and b_high >= tp:
                    exit_price = sl - slippage_price
                    exit_reason = "same_bar_ambiguous_sl"
                    is_ambig = 1
                elif b_low <= sl:
                    exit_price = sl - slippage_price
                    exit_reason = "stop_loss"
                elif b_high >= tp:
                    exit_price = tp
                    exit_reason = "take_profit"
                elif held_bars >= max_hold_bars:
                    exit_price = b_close - slippage_price
                    exit_reason = "max_bars"
            else:
                if b_open >= sl:
                    exit_price = b_open + slippage_price
                    exit_reason = "gap_stop_loss"
                elif b_high >= sl and b_low <= tp:
                    exit_price = sl + slippage_price
                    exit_reason = "same_bar_ambiguous_sl"
                    is_ambig = 1
                elif b_high >= sl:
                    exit_price = sl + slippage_price
                    exit_reason = "stop_loss"
                elif b_low <= tp:
                    exit_price = tp
                    exit_reason = "take_profit"
                elif held_bars >= max_hold_bars:
                    exit_price = b_close + slippage_price
                    exit_reason = "max_bars"

            if exit_price is not None and exit_reason is not None:
                ambiguous_count += is_ambig
                gross, cost, net, pnl_unit = _compute_pnl(
                    p_dir,
                    open_pos["entry_price"],
                    exit_price,
                    quantity,
                    tick_size,
                    tick_value,
                    fee_per_side,
                )
                trades.append(
                    {
                        "id": len(trades) + 1,
                        "direction": p_dir,
                        "signal_time": open_pos["signal_time"],
                        "entry_time": open_pos["entry_time"],
                        "exit_time": ts,
                        "entry_price": round(open_pos["entry_price"], 6),
                        "exit_price": round(exit_price, 6),
                        "stop_loss": round(sl, 6),
                        "take_profit": round(tp, 6),
                        "quantity": quantity,
                        "exit_reason": exit_reason,
                        "gross_pnl": gross,
                        "trading_cost": cost,
                        "net_pnl": net,
                        "pnl_unit": pnl_unit,
                        "ambiguous_bar": is_ambig,
                    }
                )
                open_pos = None

        # 2. Check pending order fill if flat (max_open_positions == 1)
        if open_pos is None and pending_order is not None:
            if i > pending_order["expires_at_index"]:
                expired_order_count += 1
                pending_order = None
            else:
                o_dir = pending_order["direction"]
                target_entry = pending_order["entry_price"]
                filled_price: float | None = None

                if pending_order["entry_mode"] == "next_bar_open":
                    filled_price = (
                        b_open + slippage_price
                        if o_dir == "LONG"
                        else b_open - slippage_price
                    )
                else:
                    if o_dir == "LONG":
                        if b_open <= target_entry:
                            filled_price = b_open
                        elif b_low <= target_entry:
                            filled_price = target_entry
                    else:
                        if b_open >= target_entry:
                            filled_price = b_open
                        elif b_high >= target_entry:
                            filled_price = target_entry

                if filled_price is not None:
                    sl = pending_order["stop_loss"]
                    risk = (
                        filled_price - sl if o_dir == "LONG" else sl - filled_price
                    )
                    if risk > 0:
                        tp = _align_to_tick(
                            filled_price + risk * reward_risk_ratio
                            if o_dir == "LONG"
                            else filled_price - risk * reward_risk_ratio,
                            tick_size,
                        )
                        # Conservative entry-bar exit check:
                        # On the fill bar itself, if SL is within bar range, treat conservatively as ambiguous SL!
                        hit_sl_on_entry = (
                            b_low <= sl if o_dir == "LONG" else b_high >= sl
                        )
                        if hit_sl_on_entry:
                            ambiguous_count += 1
                            ex_p = (
                                sl - slippage_price
                                if o_dir == "LONG"
                                else sl + slippage_price
                            )
                            gross, cost, net, pnl_unit = _compute_pnl(
                                o_dir,
                                filled_price,
                                ex_p,
                                quantity,
                                tick_size,
                                tick_value,
                                fee_per_side,
                            )
                            trades.append(
                                {
                                    "id": len(trades) + 1,
                                    "direction": o_dir,
                                    "signal_time": pending_order["signal_time"],
                                    "entry_time": ts,
                                    "exit_time": ts,
                                    "entry_price": round(filled_price, 6),
                                    "exit_price": round(ex_p, 6),
                                    "stop_loss": round(sl, 6),
                                    "take_profit": round(tp, 6),
                                    "quantity": quantity,
                                    "exit_reason": "same_bar_ambiguous_sl",
                                    "gross_pnl": gross,
                                    "trading_cost": cost,
                                    "net_pnl": net,
                                    "pnl_unit": pnl_unit,
                                    "ambiguous_bar": 1,
                                }
                            )
                        else:
                            open_pos = {
                                "direction": o_dir,
                                "signal_time": pending_order["signal_time"],
                                "entry_time": ts,
                                "entry_index": i,
                                "entry_price": filled_price,
                                "stop_loss": sl,
                                "take_profit": tp,
                            }
                    else:
                        skipped_zero_risk_count += 1
                    pending_order = None

        # 3. After bar i closes, register new FVG signal for bar i + 1 onward
        if open_pos is None and pending_order is None and i in fvgs_by_formed_idx:
            fvg = fvgs_by_formed_idx[i]
            f_dir = fvg["direction"]
            if f_dir == "LONG":
                if entry_level == "near":
                    raw_entry = fvg["upper"]
                elif entry_level == "mid_50":
                    raw_entry = fvg["midpoint"]
                else:
                    raw_entry = fvg["lower"]
                raw_sl = fvg["lower"] - buffer_price
            else:
                if entry_level == "near":
                    raw_entry = fvg["lower"]
                elif entry_level == "mid_50":
                    raw_entry = fvg["midpoint"]
                else:
                    raw_entry = fvg["upper"]
                raw_sl = fvg["upper"] + buffer_price

            pending_order = {
                "direction": f_dir,
                "signal_time": ts,
                "entry_mode": entry_mode,
                "entry_price": _align_to_tick(raw_entry, tick_size),
                "stop_loss": _align_to_tick(raw_sl, tick_size),
                "expires_at_index": i + order_expiry_bars,
            }

    # Close any remaining open position at end of data
    if open_pos is not None:
        last_bar = bars[-1]
        p_dir = open_pos["direction"]
        ex_p = (
            float(last_bar["close"]) - slippage_price
            if p_dir == "LONG"
            else float(last_bar["close"]) + slippage_price
        )
        gross, cost, net, pnl_unit = _compute_pnl(
            p_dir,
            open_pos["entry_price"],
            ex_p,
            quantity,
            tick_size,
            tick_value,
            fee_per_side,
        )
        trades.append(
            {
                "id": len(trades) + 1,
                "direction": p_dir,
                "signal_time": open_pos["signal_time"],
                "entry_time": open_pos["entry_time"],
                "exit_time": str(last_bar["timestamp"]),
                "entry_price": round(open_pos["entry_price"], 6),
                "exit_price": round(ex_p, 6),
                "stop_loss": round(open_pos["stop_loss"], 6),
                "take_profit": round(open_pos["take_profit"], 6),
                "quantity": quantity,
                "exit_reason": "end_of_data",
                "gross_pnl": gross,
                "trading_cost": cost,
                "net_pnl": net,
                "pnl_unit": pnl_unit,
                "ambiguous_bar": 0,
            }
        )

    # Metrics & curves
    overall_metrics = compute_trade_metrics(trades)
    long_metrics = compute_trade_metrics(
        [t for t in trades if t["direction"] == "LONG"]
    )
    short_metrics = compute_trade_metrics(
        [t for t in trades if t["direction"] == "SHORT"]
    )

    by_month_groups: dict[str, list[dict[str, Any]]] = {}
    for t in trades:
        m_key = str(t["exit_time"])[:7]
        by_month_groups.setdefault(m_key, []).append(t)
    monthly_metrics = {
        k: compute_trade_metrics(v) for k, v in sorted(by_month_groups.items())
    }

    equity_curve: list[dict[str, Any]] = []
    drawdown_curve: list[dict[str, Any]] = []
    cum = 0.0
    peak = 0.0
    for idx, t in enumerate(trades, start=1):
        cum += float(t["net_pnl"])
        if cum > peak:
            peak = cum
        dd = peak - cum
        equity_curve.append(
            {"index": idx, "exit_time": t["exit_time"], "cum_pnl": round(cum, 4)}
        )
        drawdown_curve.append(
            {"index": idx, "exit_time": t["exit_time"], "drawdown": round(dd, 4)}
        )

    pnl_unit_label = (
        "currency (依設定 Tick Size/Value 換算)"
        if (tick_size is not None and tick_value is not None)
        else "price_points (未設定商品規格，不換算貨幣損益)"
    )

    params_snapshot = {
        "dataset_id": dataset_id,
        "direction": clean_dir,
        "start_time": start_time,
        "end_time": end_time,
        "min_fvg_size": min_fvg_size,
        "entry_mode": entry_mode,
        "entry_level": entry_level,
        "order_expiry_bars": order_expiry_bars,
        "stop_buffer_ticks": stop_buffer_ticks,
        "reward_risk_ratio": reward_risk_ratio,
        "max_hold_bars": max_hold_bars,
        "quantity": quantity,
        "tick_size": tick_size,
        "tick_value": tick_value,
        "fee_per_side": fee_per_side,
        "slippage_ticks": slippage_ticks,
        "max_open_positions": 1,
    }

    limitations = [
        "OHLCV 無法得知單根 K 線內的精確價格路徑；同根 K 線同時觸及停損與停利或進場 K 線觸及停損時，一律採保守停損優先規則。",
        f"本次回測共發生 {ambiguous_count} 筆 K 線內路徑歧義事件（same_bar_ambiguous_sl）。",
        f"未成交統計：掛單過期 {expired_order_count} 筆、零/負風險（如遠端進場且停損緩衝為 0）跳過 {skipped_zero_risk_count} 筆。",
        f"損益單位：{pnl_unit_label}。",
        "預設參數僅為可執行研究範例，不代表已驗證有效的獲利策略；回測結果與真實交易紀錄完全隔離。",
    ]

    summary_payload = {
        "overall": overall_metrics,
        "long_metrics": long_metrics,
        "short_metrics": short_metrics,
        "monthly_metrics": monthly_metrics,
        "equity_curve": equity_curve,
        "drawdown_curve": drawdown_curve,
        "ambiguous_bar_count": ambiguous_count,
        "expired_order_count": expired_order_count,
        "skipped_zero_risk_count": skipped_zero_risk_count,
        "pnl_unit": pnl_unit_label,
        "total_bars": len(bars),
        "total_fvg_detected": len(all_fvgs),
        "limitations": limitations,
    }

    run_id: int | None = None
    if save_run:
        now = _utc_now_iso()
        initialize_database(db_path=db_path, quiet=True)
        with open_connection(db_path=db_path) as connection:
            if strategy_note_id is not None:
                sn = connection.execute(
                    "SELECT id FROM strategy_notes WHERE id = ?",
                    (strategy_note_id,),
                ).fetchone()
                if not sn:
                    raise ValueError(f"找不到欲關聯的策略研究紀錄 #{strategy_note_id}")

            cur = connection.execute(
                """
                INSERT INTO backtest_runs (
                    dataset_id, strategy_name, symbol, timeframe,
                    start_time, end_time, params_json, summary_json,
                    strategy_note_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset_id,
                    "FVG Pullback",
                    dataset["symbol"],
                    dataset["timeframe"],
                    bars[0]["timestamp"],
                    bars[-1]["timestamp"],
                    json.dumps(params_snapshot, ensure_ascii=False),
                    json.dumps(summary_payload, ensure_ascii=False),
                    strategy_note_id,
                    now,
                ),
            )
            run_id = int(cur.lastrowid)
            if trades:
                connection.executemany(
                    """
                    INSERT INTO backtest_trades (
                        run_id, direction, signal_time, entry_time, exit_time,
                        entry_price, exit_price, stop_loss, take_profit,
                        quantity, exit_reason, gross_pnl, trading_cost,
                        net_pnl, pnl_unit, ambiguous_bar
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            run_id,
                            t["direction"],
                            t["signal_time"],
                            t["entry_time"],
                            t["exit_time"],
                            t["entry_price"],
                            t["exit_price"],
                            t["stop_loss"],
                            t["take_profit"],
                            t["quantity"],
                            t["exit_reason"],
                            t["gross_pnl"],
                            t["trading_cost"],
                            t["net_pnl"],
                            t["pnl_unit"],
                            t["ambiguous_bar"],
                        )
                        for t in trades
                    ],
                )

    return {
        "run_id": run_id,
        "dataset": dataset,
        "strategy_name": "FVG Pullback",
        "strategy_note_id": strategy_note_id,
        "parameters": params_snapshot,
        "summary": summary_payload,
        "trades": trades,
    }


def list_backtest_runs(
    *,
    dataset_id: int | None = None,
    symbol: str | None = None,
    limit: int = 30,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List saved historical backtest runs."""
    conditions: list[str] = []
    params: list[Any] = []
    if dataset_id is not None:
        conditions.append("dataset_id = ?")
        params.append(dataset_id)
    if symbol and symbol.strip():
        conditions.append("symbol = ?")
        params.append(symbol.strip().upper())

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        rows = connection.execute(
            f"""
            SELECT * FROM backtest_runs
            {where_clause}
            ORDER BY id DESC
            LIMIT ?
            """,
            [*params, max(1, int(limit))],
        ).fetchall()

    results: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["parameters"] = json.loads(item.pop("params_json"))
        item["summary"] = json.loads(item.pop("summary_json"))
        results.append(item)
    return results


def get_backtest_run(
    run_id: int,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Fetch a saved backtest run with its full trade list."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        row = connection.execute(
            "SELECT * FROM backtest_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if not row:
            return None
        trade_rows = connection.execute(
            "SELECT * FROM backtest_trades WHERE run_id = ? ORDER BY id ASC",
            (run_id,),
        ).fetchall()

    item = dict(row)
    item["parameters"] = json.loads(item.pop("params_json"))
    item["summary"] = json.loads(item.pop("summary_json"))
    item["trades"] = [dict(tr) for tr in trade_rows]
    return item


def link_backtest_to_strategy(
    run_id: int,
    strategy_note_id: int,
    *,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Associate a backtest run with an M4 strategy knowledge base record."""
    initialize_database(db_path=db_path, quiet=True)
    with open_connection(db_path=db_path) as connection:
        run_row = connection.execute(
            "SELECT id FROM backtest_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if not run_row:
            raise ValueError(f"找不到回測紀錄 #{run_id}")
        note_row = connection.execute(
            "SELECT id FROM strategy_notes WHERE id = ?",
            (strategy_note_id,),
        ).fetchone()
        if not note_row:
            raise ValueError(f"找不到策略研究紀錄 #{strategy_note_id}")

        connection.execute(
            "UPDATE backtest_runs SET strategy_note_id = ? WHERE id = ?",
            (strategy_note_id, run_id),
        )
        connection.execute(
            "UPDATE strategy_notes SET backtest_ref_id = ? WHERE id = ?",
            (run_id, strategy_note_id),
        )
    updated = get_backtest_run(run_id, db_path=db_path)
    assert updated is not None
    return updated


def export_backtest_trades_csv(
    run_id: int,
    *,
    db_path: str | Path | None = None,
) -> str:
    """Export backtest trade details as CSV text."""
    run = get_backtest_run(run_id, db_path=db_path)
    if not run:
        raise ValueError(f"找不到回測紀錄 #{run_id}")

    buf = io.StringIO()
    fieldnames = [
        "id",
        "direction",
        "signal_time",
        "entry_time",
        "exit_time",
        "entry_price",
        "exit_price",
        "stop_loss",
        "take_profit",
        "quantity",
        "exit_reason",
        "gross_pnl",
        "trading_cost",
        "net_pnl",
        "pnl_unit",
        "ambiguous_bar",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for t in run["trades"]:
        writer.writerow({k: t.get(k) for k in fieldnames})
    return buf.getvalue()
