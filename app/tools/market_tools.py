from typing import Any

from app.services.backtest_engine import (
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
) -> int:
    if dataset_id is not None:
        return int(dataset_id)
    datasets = svc_list_ohlcv_datasets(symbol=symbol, timeframe=timeframe)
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
) -> dict[str, Any]:
    """List available OHLCV market datasets and their time ranges."""
    datasets = svc_list_ohlcv_datasets(symbol=symbol, timeframe=timeframe)
    return {
        "count": len(datasets),
        "datasets": datasets,
    }


def run_fvg_research(
    dataset_id: int | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    direction: str = "ALL",
    min_size: float = 0.0,
    lookahead_bars: int = 20,
) -> dict[str, Any]:
    """Run FVG pattern statistical research on an imported OHLCV dataset."""
    resolved_id = _resolve_dataset_id(dataset_id, symbol, timeframe)
    res = svc_run_fvg_research(
        resolved_id,
        direction=direction,
        min_size=min_size,
        lookahead_bars=lookahead_bars,
    )
    if not res.get("has_data"):
        return res

    ov = res["overall"]
    ds = res["dataset"]
    def _fmt_rate(val: float | None) -> str:
        return f"{val}%" if val is not None else "未定義（有效觀察樣本數為 0）"

    md = "\n".join(
        [
            f"### FVG 型態統計研究摘要（{ds['symbol']} {ds['timeframe']}）",
            "",
            "| 指標 | 數值 | 說明 |",
            "|---|---:|---|",
            f"| K 線總數 / 時間範圍 | {res['total_bars']} | {ds['start_time']} ~ {ds['end_time']} |",
            f"| FVG 總數 | {res['total_fvg']} | 多頭 {res['direction_distribution']['LONG']} / 空頭 {res['direction_distribution']['SHORT']} |",
            f"| 首次觸及率 | {_fmt_rate(ov['first_touch_rate'])} | 觀察期 {lookahead_bars} 根內（分母={ov['completed_observation_count']}，排除 {ov['censored_count']} 筆截尾） |",
            f"| 50% 回補率 | {_fmt_rate(ov['fill_50_rate'])} | 觀察期 {lookahead_bars} 根內（分母={ov['completed_observation_count']}，排除 {ov['censored_count']} 筆截尾） |",
            f"| 完全回補率 | {_fmt_rate(ov['full_fill_rate'])} | 觀察期 {lookahead_bars} 根內（分母={ov['completed_observation_count']}，排除 {ov['censored_count']} 筆截尾） |",
            f"| 平均完全回補 K 線數 | {ov['avg_bars_to_full_fill'] if ov['avg_bars_to_full_fill'] is not None else '無'} | 僅計已完成回補者 |",
            "",
            f"- **參考價 MFE / MAE**：{res['mfe_mae_reference']}",
            f"- **研究限制**：{res['research_disclaimer']}",
        ]
    )
    compact = {k: v for k, v in res.items() if k != "patterns"}
    compact["verified_research_markdown"] = md
    return compact


def run_fvg_backtest(
    dataset_id: int | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    direction: str = "ALL",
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
) -> dict[str, Any]:
    """Run FVG pullback strategy backtest and return deterministic metrics."""
    resolved_id = _resolve_dataset_id(dataset_id, symbol, timeframe)
    res = svc_run_fvg_backtest(
        resolved_id,
        direction=direction,
        min_fvg_size=min_fvg_size,
        entry_mode=entry_mode,
        entry_level=entry_level,
        order_expiry_bars=order_expiry_bars,
        stop_buffer_ticks=stop_buffer_ticks,
        reward_risk_ratio=reward_risk_ratio,
        max_hold_bars=max_hold_bars,
        quantity=quantity,
        tick_size=tick_size,
        tick_value=tick_value,
        fee_per_side=fee_per_side,
        slippage_ticks=slippage_ticks,
        save_run=True,
    )
    ov = res["summary"]["overall"]
    ds = res["dataset"]
    md = "\n".join(
        [
            f"### FVG 回踩策略回測摘要（Run #{res['run_id']}｜{ds['symbol']} {ds['timeframe']}）",
            "",
            "| 指標 | 數值 | 說明 |",
            "|---|---:|---|",
            f"| 進場設定 | {entry_mode} ({entry_level}) | 停利 {reward_risk_ratio}R / 最大持有 {max_hold_bars} 根 |",
            f"| 回測交易筆數 | {ov['total']} | 獲利 {ov['wins']} / 虧損 {ov['losses']} / 平手 {ov['breakeven']} |",
            f"| 勝率 | {ov['win_rate'] if ov['win_rate'] is not None else '無'}% | 含平手於分母 |",
            f"| 淨損益 | {ov['total_net_pnl']} | {res['summary']['pnl_unit']} |",
            f"| Expectancy | {ov['expectancy'] if ov['expectancy'] is not None else '無'} | 每筆平均淨損益 |",
            f"| Profit Factor | {ov['profit_factor'] if ov['profit_factor'] is not None else '未定義'} | {ov.get('profit_factor_note') or '總獲利 / 總虧損'} |",
            f"| 最大已實現回撤 | {ov['max_drawdown']} | K 線內歧義事件：{res['summary']['ambiguous_bar_count']} 筆 |",
        ]
    )
    return {
        "run_id": res["run_id"],
        "dataset": ds,
        "parameters": res["parameters"],
        "overall": ov,
        "ambiguous_bar_count": res["summary"]["ambiguous_bar_count"],
        "limitations": res["summary"]["limitations"],
        "verified_backtest_markdown": md,
    }


def query_backtest_runs(
    symbol: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Query historical backtest runs saved in SQLite."""
    runs = svc_list_backtest_runs(symbol=symbol, limit=limit)
    compact = [
        {
            "run_id": r["id"],
            "symbol": r["symbol"],
            "timeframe": r["timeframe"],
            "strategy_name": r["strategy_name"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "overall": r["summary"]["overall"],
            "created_at": r["created_at"],
        }
        for r in runs
    ]
    return {"count": len(compact), "runs": compact}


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
                "symbol": {"type": "string", "description": "選填，商品代碼（如 MNQ）"},
                "timeframe": {"type": "string", "description": "選填，時間週期（如 15m）"},
                "direction": {"type": "string", "description": "選填，ALL、LONG 或 SHORT"},
                "min_size": {"type": "number", "description": "選填，最小 FVG 大小"},
                "lookahead_bars": {"type": "integer", "description": "選填，觀察期限 K 線數（預設 20）"},
            },
            "required": [],
        },
        handler=run_fvg_research,
        requires_confirmation=False,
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
                "symbol": {"type": "string", "description": "選填，商品代碼（如 MNQ）"},
                "timeframe": {"type": "string", "description": "選填，時間週期（如 15m）"},
                "direction": {"type": "string", "description": "選填，ALL、LONG 或 SHORT"},
                "entry_mode": {"type": "string", "description": "選填，limit_pullback 或 next_bar_open"},
                "entry_level": {"type": "string", "description": "選填，near、mid_50 或 far"},
                "reward_risk_ratio": {"type": "number", "description": "選填，停利 R 倍數（預設 2.0）"},
                "max_hold_bars": {"type": "integer", "description": "選填，最大持有 K 線數（預設 30）"},
                "tick_size": {"type": "number", "description": "選填，Tick Size"},
                "tick_value": {"type": "number", "description": "選填，Tick Value"},
                "fee_per_side": {"type": "number", "description": "選填，單邊手續費"},
                "slippage_ticks": {"type": "number", "description": "選填，滑價 Tick 數"},
            },
            "required": [],
        },
        handler=run_fvg_backtest,
        requires_confirmation=False,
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
    ),
]
