import json
from pathlib import Path
from typing import Any

from app.database import get_session_messages
from app.services.backtest_engine import (
    get_backtest_run as svc_get_backtest_run,
    list_backtest_runs as svc_list_backtest_runs,
    run_fvg_backtest as svc_run_fvg_backtest,
)
from app.services.fvg_research_service import run_fvg_research as svc_run_fvg_research
from app.services.ohlcv_service import list_ohlcv_datasets as svc_list_ohlcv_datasets
from app.tools.registry import ToolSpec


def _resolve_dataset_id(
    dataset_id: int | None,
    symbol: str | None,
    timeframe: str | None,
    dataset_name: str | None = None,
    db_path: Path | str | None = None,
) -> int:
    if dataset_id is not None:
        return int(dataset_id)
    if dataset_name and dataset_name.strip():
        all_ds = svc_list_ohlcv_datasets(db_path=db_path)
        target = dataset_name.strip().lower()
        exact = [d for d in all_ds if str(d.get("name", "")).strip().lower() == target]
        if exact:
            return int(exact[0]["id"])
        partial = [d for d in all_ds if target in str(d.get("name", "")).strip().lower()]
        if len(partial) == 1:
            return int(partial[0]["id"])
        raise ValueError(f"資料庫中找不到名稱為「{dataset_name}」的 OHLCV 行情資料集。")
    datasets = svc_list_ohlcv_datasets(symbol=symbol, timeframe=timeframe, db_path=db_path)
    if not datasets:
        sym_txt = symbol or "指定商品"
        tf_txt = timeframe or "指定週期"
        raise ValueError(
            f"資料庫中找不到 {sym_txt} ({tf_txt}) 的 OHLCV 行情資料集，請先匯入行情 CSV。"
        )
    return int(datasets[0]["id"])


def list_ohlcv_datasets(
    symbol: str | None = None,
    timeframe: str | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """List available OHLCV market datasets and their time ranges."""
    db_path = (_context or {}).get("db_path")
    datasets = svc_list_ohlcv_datasets(symbol=symbol, timeframe=timeframe, db_path=db_path)
    return {
        "count": len(datasets),
        "datasets": datasets,
    }


def run_fvg_research(
    dataset_id: int | None = None,
    dataset_name: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    direction: str = "ALL",
    min_size: float = 0.0,
    lookahead_bars: int = 20,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run FVG pattern statistical research on an imported OHLCV dataset."""
    db_path = (_context or {}).get("db_path")
    resolved_id = _resolve_dataset_id(
        dataset_id, symbol, timeframe, dataset_name=dataset_name, db_path=db_path
    )
    res = svc_run_fvg_research(
        resolved_id,
        direction=direction,
        min_size=min_size,
        lookahead_bars=lookahead_bars,
        db_path=db_path,
    )
    if not res.get("has_data"):
        return res

    ov = res["overall"]
    ds = res["dataset"]
    patterns = res.get("patterns", [])
    obs_first_touch = sum(1 for p in patterns if p.get("first_touch_time") is not None)
    obs_fill_50 = sum(1 for p in patterns if p.get("fill_50_time") is not None)
    obs_full_fill = sum(1 for p in patterns if p.get("full_fill_time") is not None)
    completed_cnt = int(ov["completed_observation_count"])
    censored_cnt = int(ov["censored_count"])
    completed_unfilled = sum(
        1 for p in patterns if not p.get("is_censored") and p.get("full_fill_time") is None
    )

    def _fmt_rate(val: float | None, num: int) -> str:
        if val is not None:
            return f"{val}%（{num}/{completed_cnt}）"
        return "未定義（有效完整觀察樣本數為 0）"

    uncensored_touch = sum(
        1 for p in patterns if not p.get("is_censored") and p.get("first_touch_time") is not None
    )
    uncensored_50 = sum(
        1 for p in patterns if not p.get("is_censored") and p.get("fill_50_time") is not None
    )
    uncensored_full = sum(
        1 for p in patterns if not p.get("is_censored") and p.get("full_fill_time") is not None
    )

    md = "\n".join(
        [
            f"### FVG 型態統計研究摘要（{ds['symbol']} {ds['timeframe']}｜資料集 #{ds['id']} {ds['name']}）",
            "",
            "| 指標 | 數值 | 說明 / 分子分母與排除條件 |",
            "|---|---:|---|",
            f"| K 線總數 / 時間範圍 | {res['total_bars']} | {ds['start_time']} ~ {ds['end_time']}（資料性質：{ds.get('source', 'csv')}） |",
            f"| 實際觀察期限 | {lookahead_bars} 根 K 線 | 型態成立後最多向後觀察 {lookahead_bars} 根 |",
            f"| 全部偵測樣本數 (FVG 總數) | {res['total_fvg']} | 多頭 {res['direction_distribution']['LONG']} / 空頭 {res['direction_distribution']['SHORT']} |",
            f"| 完整觀察 / 截尾樣本數 | {completed_cnt} / {censored_cnt} | 截尾＝接近資料結尾不足 {lookahead_bars} 根且尚未完全回補；已確認期內未完全回補：{completed_unfilled} 筆 |",
            f"| 實際已觀察事件數（含截尾期內已發生） | 觸及 {obs_first_touch} / 50%回補 {obs_fill_50} / 完全回補 {obs_full_fill} | 於現有 K 線範圍內實際觀察到的事件次數 |",
            f"| 首次觸及率（現行定義） | {_fmt_rate(ov['first_touch_rate'], uncensored_touch)} | 分母僅計完整觀察樣本（排除 {censored_cnt} 筆截尾） |",
            f"| 50% 回補率（現行定義） | {_fmt_rate(ov['fill_50_rate'], uncensored_50)} | 分母僅計完整觀察樣本（排除 {censored_cnt} 筆截尾） |",
            f"| 完全回補率（現行定義） | {_fmt_rate(ov['full_fill_rate'], uncensored_full)} | 分母僅計完整觀察樣本（排除 {censored_cnt} 筆截尾） |",
            f"| 平均完全回補 K 線數 | {ov['avg_bars_to_full_fill'] if ov['avg_bars_to_full_fill'] is not None else '無'} | 僅計已完成觀察且完全回補者 |",
            "",
            f"- **參考價 MFE / MAE**：{res['mfe_mae_reference']}",
            f"- **事件區分說明**：共有 {censored_cnt} 筆樣本因觀察期不足屬於「尚未完成觀察（截尾）」，與「完整觀察期內已確認未發生事件（{completed_unfilled} 筆）」不同，不可混為一談。",
            f"- **研究限制**：{res['research_disclaimer']}",
        ]
    )
    compact = {k: v for k, v in res.items() if k != "patterns"}
    compact["observed_events"] = {
        "total_detected_fvg": res["total_fvg"],
        "lookahead_bars": lookahead_bars,
        "completed_observation_count": completed_cnt,
        "censored_count": censored_cnt,
        "confirmed_unfilled_within_window": completed_unfilled,
        "observed_first_touch_count": obs_first_touch,
        "observed_fill_50_count": obs_fill_50,
        "observed_full_fill_count": obs_full_fill,
    }
    compact["verified_research_markdown"] = md
    return compact


def _get_last_successful_backtest_context(
    session_id: str | None,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Return dataset and parameters snapshot from the most recent successful backtest in this session."""
    if not session_id:
        return None
    try:
        msgs = get_session_messages(session_id=session_id, limit=100, db_path=db_path)
    except Exception:
        return None
    for msg in reversed(msgs):
        if msg.get("role") == "tool" and msg.get("tool_name") == "run_fvg_backtest":
            raw_content = msg.get("content") or ""
            try:
                obs = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
            except (json.JSONDecodeError, TypeError):
                continue
            if (
                isinstance(obs, dict)
                and not obs.get("error")
                and obs.get("run_id")
                and isinstance(obs.get("parameters"), dict)
            ):
                return obs
    return None


def run_fvg_backtest(
    dataset_id: int | None = None,
    dataset_name: str | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    direction: str | None = None,
    min_fvg_size: float | None = None,
    entry_mode: str | None = None,
    entry_level: str | None = None,
    order_expiry_bars: int | None = None,
    stop_buffer_ticks: int | None = None,
    reward_risk_ratio: float | None = None,
    max_hold_bars: int | None = None,
    quantity: int | None = None,
    tick_size: float | None = None,
    tick_value: float | None = None,
    fee_per_side: float | None = None,
    slippage_ticks: float | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run FVG pullback strategy backtest and return deterministic metrics."""
    ctx = _context or {}
    db_path = ctx.get("db_path")
    session_id = ctx.get("session_id")

    prev_obs = _get_last_successful_backtest_context(session_id, db_path=db_path)
    prev_params = (prev_obs or {}).get("parameters") or {}
    prev_ds = (prev_obs or {}).get("dataset") or {}

    eff_dataset_id = dataset_id
    if (
        eff_dataset_id is None
        and not dataset_name
        and not symbol
        and not timeframe
        and prev_ds.get("id") is not None
    ):
        eff_dataset_id = int(prev_ds["id"])

    resolved_id = _resolve_dataset_id(
        eff_dataset_id, symbol, timeframe, dataset_name=dataset_name, db_path=db_path
    )

    eff_direction = direction if direction is not None else prev_params.get("direction", "ALL")
    eff_min_fvg_size = min_fvg_size if min_fvg_size is not None else prev_params.get("min_fvg_size", 0.0)
    eff_entry_mode = entry_mode if entry_mode is not None else prev_params.get("entry_mode", "limit_pullback")
    eff_entry_level = entry_level if entry_level is not None else prev_params.get("entry_level", "mid_50")
    eff_order_expiry = order_expiry_bars if order_expiry_bars is not None else prev_params.get("order_expiry_bars", 10)
    eff_stop_buffer = stop_buffer_ticks if stop_buffer_ticks is not None else prev_params.get("stop_buffer_ticks", 0)
    eff_rr = reward_risk_ratio if reward_risk_ratio is not None else prev_params.get("reward_risk_ratio", 2.0)
    eff_max_hold = max_hold_bars if max_hold_bars is not None else prev_params.get("max_hold_bars", 30)
    eff_qty = quantity if quantity is not None else prev_params.get("quantity", 1)
    eff_tick_size = tick_size if tick_size is not None else prev_params.get("tick_size")
    eff_tick_value = tick_value if tick_value is not None else prev_params.get("tick_value")
    eff_fee = fee_per_side if fee_per_side is not None else prev_params.get("fee_per_side", 0.0)
    eff_slippage = slippage_ticks if slippage_ticks is not None else prev_params.get("slippage_ticks", 0.0)

    res = svc_run_fvg_backtest(
        resolved_id,
        direction=eff_direction,
        min_fvg_size=eff_min_fvg_size,
        entry_mode=eff_entry_mode,
        entry_level=eff_entry_level,
        order_expiry_bars=eff_order_expiry,
        stop_buffer_ticks=eff_stop_buffer,
        reward_risk_ratio=eff_rr,
        max_hold_bars=eff_max_hold,
        quantity=eff_qty,
        tick_size=eff_tick_size,
        tick_value=eff_tick_value,
        fee_per_side=eff_fee,
        slippage_ticks=eff_slippage,
        save_run=True,
        db_path=db_path,
    )
    ov = res["summary"]["overall"]
    ds = res["dataset"]
    params = res["parameters"]
    trades_list = res.get("trades", [])
    gross_sum = round(sum(float(t.get("gross_pnl", 0.0)) for t in trades_list), 2)
    cost_sum = round(sum(float(t.get("trading_cost", 0.0)) for t in trades_list), 2)
    win_rate_str = f"{ov['win_rate']}%" if ov["win_rate"] is not None else "未定義"
    md = "\n".join(
        [
            f"### FVG 回踩策略回測摘要（Run #{res['run_id']}｜{ds['symbol']} {ds['timeframe']}）",
            "",
            "| 指標 | 數值 | 說明 |",
            "|---|---:|---|",
            f"| 進場設定 | {params['entry_mode']} ({params['entry_level']}) / {params['direction']} | 停利 {params['reward_risk_ratio']}R / 掛單效期 {params['order_expiry_bars']} 根 / 最大持有 {params['max_hold_bars']} 根 |",
            f"| 規格與成本 | 數量 {params['quantity']} / Buffer {params['stop_buffer_ticks']} ticks | Tick {params['tick_size']}/{params['tick_value']} / 單邊手續費 {params['fee_per_side']} / 滑價 {params['slippage_ticks']} ticks |",
            f"| 回測交易筆數 | {ov['total']} | 獲利 {ov['wins']} / 虧損 {ov['losses']} / 平手 {ov['breakeven']} |",
            f"| 勝率 | {win_rate_str} | 含平手於分母 |",
            f"| 毛損益 / 交易成本 | {gross_sum} / {cost_sum} | {res['summary']['pnl_unit']} |",
            f"| 淨損益 | {ov['total_net_pnl']} | {res['summary']['pnl_unit']} |",
            f"| 平均虧損 | {ov['avg_loss'] if ov['avg_loss'] is not None else 'null（無虧損交易）'} | 僅計虧損交易 |",
            f"| Expectancy | {ov['expectancy'] if ov['expectancy'] is not None else '未定義'} | 每筆平均淨損益 |",
            f"| Profit Factor | {ov['profit_factor'] if ov['profit_factor'] is not None else '未定義'} | {ov.get('profit_factor_note') or '總獲利 / 總虧損'} |",
            f"| 最大已實現回撤 | {ov['max_drawdown']} | K 線內歧義事件：{res['summary']['ambiguous_bar_count']} 筆 |",
        ]
    )
    return {
        "run_id": res["run_id"],
        "dataset": ds,
        "parameters": params,
        "inherited_from_run_id": prev_obs.get("run_id") if prev_obs else None,
        "overall": ov,
        "trades": res.get("trades", []),
        "ambiguous_bar_count": res["summary"]["ambiguous_bar_count"],
        "limitations": res["summary"]["limitations"],
        "verified_backtest_markdown": md,
    }


def query_backtest_runs(
    symbol: str | None = None,
    limit: int = 10,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Query historical backtest runs saved in SQLite."""
    db_path = (_context or {}).get("db_path")
    runs = svc_list_backtest_runs(symbol=symbol, limit=limit, db_path=db_path)
    compact = [
        {
            "run_id": r["id"],
            "symbol": r["symbol"],
            "timeframe": r["timeframe"],
            "strategy_name": r["strategy_name"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "parameters": r.get("parameters", {}),
            "overall": r["summary"]["overall"],
            "pnl_unit": r["summary"].get("pnl_unit"),
            "ambiguous_bar_count": r["summary"].get("ambiguous_bar_count", 0),
            "limitations": r["summary"].get("limitations", []),
            "created_at": r["created_at"],
        }
        for r in runs
    ]
    return {
        "count": len(compact),
        "runs": compact,
        "comparison_note": "以上為歷史策略回測結果，與使用者的真實交易紀錄完全隔離；若樣本數極少，不得宣稱已驗證策略長期有效性。",
    }


def _get_session_successful_backtest_run_ids(
    session_id: str | None,
    db_path: Path | str | None = None,
) -> list[int]:
    """Return ordered unique run IDs of successful run_fvg_backtest tool calls in the session."""
    if not session_id:
        return []
    try:
        msgs = get_session_messages(session_id=session_id, limit=150, db_path=db_path)
    except Exception:
        return []
    ids: list[int] = []
    for msg in msgs:
        if msg.get("role") == "tool" and msg.get("tool_name") == "run_fvg_backtest":
            raw_content = msg.get("content") or ""
            try:
                obs = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(obs, dict) and not obs.get("error") and obs.get("run_id"):
                rid = int(obs["run_id"])
                if rid not in ids:
                    ids.append(rid)
    return ids


def compare_backtest_runs(
    run_ids: list[int] | None = None,
    *,
    _context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically compare two persisted backtest runs from SQLite."""
    ctx = _context or {}
    db_path = ctx.get("db_path")
    session_id = ctx.get("session_id")

    target_ids: list[int] = []
    if run_ids:
        target_ids = [int(x) for x in run_ids][:2]
    else:
        session_ids = _get_session_successful_backtest_run_ids(session_id, db_path=db_path)
        if len(session_ids) >= 2:
            target_ids = session_ids[-2:]
        elif session_id is None:
            recent = svc_list_backtest_runs(limit=2, db_path=db_path)
            target_ids = [int(r["id"]) for r in reversed(recent)]
        else:
            return {
                "has_comparison": False,
                "available_session_run_ids": session_ids,
                "message": (
                    f"目前此對話僅有 {len(session_ids)} 筆成功的回測紀錄（至少需要 2 筆才能比較），"
                    "因此無法進行比較；系統不會自動執行額外回測。"
                ),
            }

    if len(target_ids) < 2:
        return {
            "has_comparison": False,
            "available_run_ids": target_ids,
            "message": f"目前僅找到 {len(target_ids)} 筆回測紀錄（至少需要 2 筆才能比較），無法進行比較。",
        }

    runs: list[dict[str, Any]] = []
    for rid in target_ids:
        r = svc_get_backtest_run(rid, db_path=db_path)
        if r is None:
            return {
                "has_comparison": False,
                "message": f"找不到回測紀錄 Run #{rid}，無法進行比較。",
            }
        runs.append(r)

    r1, r2 = runs[0], runs[1]

    def _run_stats(r: dict[str, Any]) -> dict[str, Any]:
        ov = r["summary"]["overall"]
        trades = r.get("trades", [])
        gross = round(sum(float(t.get("gross_pnl", 0.0)) for t in trades), 2)
        cost = round(sum(float(t.get("trading_cost", 0.0)) for t in trades), 2)
        p = r.get("parameters", {})
        return {
            "run_id": int(r["id"]),
            "dataset_id": r.get("dataset_id"),
            "symbol": r.get("symbol"),
            "timeframe": r.get("timeframe"),
            "parameters": p,
            "total_trades": int(ov["total"]),
            "wins": int(ov["wins"]),
            "losses": int(ov["losses"]),
            "breakeven": int(ov["breakeven"]),
            "win_rate_str": f"{ov['win_rate']}%" if ov["win_rate"] is not None else "未定義",
            "gross_pnl": gross,
            "trading_cost": cost,
            "net_pnl": float(ov["total_net_pnl"]),
            "expectancy": ov["expectancy"],
            "expectancy_str": str(ov["expectancy"]) if ov["expectancy"] is not None else "未定義",
            "profit_factor_str": str(ov["profit_factor"]) if ov["profit_factor"] is not None else "未定義（無虧損交易）",
            "avg_loss": ov["avg_loss"],
            "avg_loss_str": str(ov["avg_loss"]) if ov["avg_loss"] is not None else "null（無虧損交易）",
            "max_drawdown": float(ov["max_drawdown"]),
            "signal_times": [t.get("signal_time") for t in trades],
        }

    s1 = _run_stats(r1)
    s2 = _run_stats(r2)
    same_dataset = s1["dataset_id"] == s2["dataset_id"]
    same_signals = same_dataset and s1["signal_times"] == s2["signal_times"] and s1["total_trades"] > 0

    param_keys = (
        "direction", "entry_mode", "entry_level", "reward_risk_ratio",
        "order_expiry_bars", "max_hold_bars", "stop_buffer_ticks",
        "quantity", "tick_size", "tick_value", "fee_per_side", "slippage_ticks",
    )
    param_diffs = [
        f"`{k}`: {s1['parameters'].get(k)} → {s2['parameters'].get(k)}"
        for k in param_keys
        if s1["parameters"].get(k) != s2["parameters"].get(k)
    ]
    diff_text = "、".join(param_diffs) if param_diffs else "參數完全相同"
    cost_diff = round(s2["trading_cost"] - s1["trading_cost"], 2)
    net_diff = round(s2["net_pnl"] - s1["net_pnl"], 2)

    md_lines = [
        f"### 回測結果比較（Run #{s1['run_id']} vs Run #{s2['run_id']}）",
        "",
        "| 指標 | Run #{0} | Run #{1} |".format(s1["run_id"], s2["run_id"]),
        "|---|---:|---:|",
        f"| 商品 / 週期 | {s1['symbol']} {s1['timeframe']} | {s2['symbol']} {s2['timeframe']} |",
        f"| 停利 R 倍數 / 單邊手續費 | {s1['parameters'].get('reward_risk_ratio')}R / {s1['parameters'].get('fee_per_side')} | {s2['parameters'].get('reward_risk_ratio')}R / {s2['parameters'].get('fee_per_side')} |",
        f"| 交易筆數 (勝/敗/平) | {s1['total_trades']} ({s1['wins']}/{s1['losses']}/{s1['breakeven']}) | {s2['total_trades']} ({s2['wins']}/{s2['losses']}/{s2['breakeven']}) |",
        f"| 勝率 | {s1['win_rate_str']} | {s2['win_rate_str']} |",
        f"| 毛損益 | {s1['gross_pnl']} | {s2['gross_pnl']} |",
        f"| 交易成本（雙邊總計） | {s1['trading_cost']} | {s2['trading_cost']} |",
        f"| 淨損益 | {s1['net_pnl']} | {s2['net_pnl']} |",
        f"| Expectancy（期望值） | {s1['expectancy_str']} | {s2['expectancy_str']} |",
        f"| Profit Factor | {s1['profit_factor_str']} | {s2['profit_factor_str']} |",
        f"| 平均虧損 | {s1['avg_loss_str']} | {s2['avg_loss_str']} |",
        f"| 最大已實現回撤 | {s1['max_drawdown']} | {s2['max_drawdown']} |",
        "",
        f"- **參數差異**：{diff_text}。",
        f"- **成本與損益差異**：總交易成本差異 `{cost_diff:+}`（Run #{s1['run_id']} 為 {s1['trading_cost']}，Run #{s2['run_id']} 為 {s2['trading_cost']}）；淨損益差異 `{net_diff:+}`。",
        f"- **樣本與研究限制**：{'兩次回測來自相同資料集與同一筆交易訊號，並非兩筆獨立市場樣本；' if same_signals else ''}僅各有 {s1['total_trades']} / {s2['total_trades']} 筆交易（樣本極少），**不足以證明策略長期有效**，且回測結果與真實交易紀錄完全隔離。",
    ]

    return {
        "has_comparison": True,
        "run_a": s1,
        "run_b": s2,
        "parameter_diffs": param_diffs,
        "same_dataset": same_dataset,
        "same_signals": same_signals,
        "cost_diff": cost_diff,
        "net_pnl_diff": net_diff,
        "verified_backtest_comparison_markdown": "\n".join(md_lines),
    }


MARKET_TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="list_ohlcv_datasets",
        description="查詢已匯入的 OHLCV 歷史行情資料集、商品代碼、時間週期與可用時間範圍。",
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "timeframe": {"type": "string", "description": "選填，時間週期（1m, 5m, 15m, 30m, 1h, 4h, 1d）"},
            },
            "required": [],
        },
        handler=list_ohlcv_datasets,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="run_fvg_research",
        description=(
            "對指定 OHLCV 行情資料集執行 Fair Value Gap (FVG) 型態統計研究，"
            "計算 FVG 總數、多空分布、觸及率、50%/完全回補率與截尾樣本。"
            "若缺少對應行情資料集，必須明確告知使用者。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "選填，OHLCV 資料集 ID"},
                "dataset_name": {"type": "string", "description": "選填，OHLCV 資料集名稱（例如 Agent_Integration_MNQ_15m）"},
                "symbol": {"type": "string", "description": "選填，商品代碼（如 MNQ）"},
                "timeframe": {"type": "string", "description": "選填，時間週期（如 15m）"},
                "direction": {"type": "string", "enum": ["ALL", "LONG", "SHORT"], "description": "選填，ALL、LONG 或 SHORT"},
                "min_size": {"type": "number", "description": "選填，最小 FVG 大小"},
                "lookahead_bars": {"type": "integer", "description": "選填，觀察期限 K 線數（預設 20）"},
            },
            "required": [],
        },
        handler=run_fvg_research,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="run_fvg_backtest",
        description=(
            "對指定 OHLCV 行情資料集執行可設定參數的 FVG 回踩策略回測（預設 50% 回踩、外緣停損、2R 停利）。"
            "若無對應行情資料集，不得捏造回測結果。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "dataset_id": {"type": "integer", "description": "選填，OHLCV 資料集 ID"},
                "dataset_name": {"type": "string", "description": "選填，OHLCV 資料集名稱（例如 Agent_Integration_MNQ_15m）"},
                "symbol": {"type": "string", "description": "選填，商品代碼（如 MNQ）"},
                "timeframe": {"type": "string", "description": "選填，時間週期（如 15m）"},
                "direction": {"type": "string", "enum": ["ALL", "LONG", "SHORT"], "description": "選填，ALL、LONG 或 SHORT"},
                "min_fvg_size": {"type": "number", "description": "選填，最小 FVG 大小（預設 0.0）"},
                "entry_mode": {"type": "string", "enum": ["limit_pullback", "next_bar_open"], "description": "選填，limit_pullback 或 next_bar_open"},
                "entry_level": {"type": "string", "enum": ["near", "mid_50", "far"], "description": "選填，near（近端）、mid_50（50%）或 far（遠端）"},
                "order_expiry_bars": {"type": "integer", "description": "選填，掛單有效期限 K 線數（預設 10）"},
                "stop_buffer_ticks": {"type": "integer", "description": "選填，停損緩衝 Tick 數（預設 0）"},
                "reward_risk_ratio": {"type": "number", "description": "選填，停利 R 倍數（預設 2.0）"},
                "max_hold_bars": {"type": "integer", "description": "選填，最大持有 K 線數（預設 30）"},
                "quantity": {"type": "integer", "description": "選填，固定交易數量（預設 1）"},
                "tick_size": {"type": "number", "description": "選填，Tick Size"},
                "tick_value": {"type": "number", "description": "選填，Tick Value"},
                "fee_per_side": {"type": "number", "description": "選填，單邊手續費"},
                "slippage_ticks": {"type": "number", "description": "選填，滑價 Tick 數"},
            },
            "required": [],
        },
        handler=run_fvg_backtest,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="query_backtest_runs",
        description="查詢歷史已保存的回測紀錄與績效摘要。",
        parameters={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "選填，商品代碼"},
                "limit": {"type": "integer", "description": "選填，最多回傳筆數"},
            },
            "required": [],
        },
        handler=query_backtest_runs,
        requires_confirmation=False,
        pass_context=True,
    ),
    ToolSpec(
        name="compare_backtest_runs",
        description=(
            "從 SQLite 讀取兩筆實際保存的回測紀錄進行確定性數值比較（預設取同對話最近兩次成功回測），"
            "輸出參數差異、毛損益、交易成本、淨損益、Expectancy、Profit Factor、平均虧損與樣本限制。"
            "使用者要求比較前述或歷史回測時必須呼叫此工具。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "run_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "選填，指定欲比較的兩筆回測 Run ID 清單；若省略則自動取本對話最近兩次成功回測。",
                },
            },
            "required": [],
        },
        handler=compare_backtest_runs,
        requires_confirmation=False,
        pass_context=True,
    ),
]
