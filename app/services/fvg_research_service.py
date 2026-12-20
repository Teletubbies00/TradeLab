from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from app.services.ohlcv_service import get_ohlcv_dataset, query_ohlcv_bars
from app.services.pattern_detector import FVGPatternDetector


def _summarize_fvg_group(
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    total = len(items)
    if total == 0:
        return {
            "total": 0,
            "completed_observation_count": 0,
            "censored_count": 0,
            "first_touch_rate": None,
            "fill_50_rate": None,
            "full_fill_rate": None,
            "avg_bars_to_full_fill": None,
            "avg_ref_mfe_points": None,
            "avg_ref_mae_points": None,
        }

    # Exclude censored samples consistently from all completion/touch rate denominators
    # so incomplete observation windows never bias touch or fill rates downward.
    uncensored = [p for p in items if not p["is_censored"]]
    denom_uncensored = len(uncensored)

    touched_uncensored = sum(
        1 for p in uncensored if p["first_touch_time"] is not None
    )
    fill_50_uncensored = sum(
        1 for p in uncensored if p["fill_50_time"] is not None
    )
    full_filled_uncensored = sum(
        1 for p in uncensored if p["full_fill_time"] is not None
    )
    fill_bars = [
        p["full_fill_bars"]
        for p in uncensored
        if p["full_fill_bars"] is not None
    ]

    return {
        "total": total,
        "completed_observation_count": denom_uncensored,
        "censored_count": total - denom_uncensored,
        "first_touch_rate": (
            round(touched_uncensored / denom_uncensored * 100, 2)
            if denom_uncensored > 0
            else None
        ),
        "fill_50_rate": (
            round(fill_50_uncensored / denom_uncensored * 100, 2)
            if denom_uncensored > 0
            else None
        ),
        "full_fill_rate": (
            round(full_filled_uncensored / denom_uncensored * 100, 2)
            if denom_uncensored > 0
            else None
        ),
        "avg_bars_to_full_fill": (
            round(sum(fill_bars) / len(fill_bars), 2) if fill_bars else None
        ),
        "avg_ref_mfe_points": round(
            sum(p["ref_mfe_points"] for p in items) / total, 4
        ),
        "avg_ref_mae_points": round(
            sum(p["ref_mae_points"] for p in items) / total, 4
        ),
    }


def run_fvg_research(
    dataset_id: int,
    *,
    direction: str = "ALL",
    min_size: float = 0.0,
    tick_size: float | None = None,
    lookahead_bars: int = 20,
    start_time: str | None = None,
    end_time: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run independent FVG statistical research without coupling to any trading strategy."""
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
    if len(bars) < 3:
        return {
            "has_data": False,
            "dataset": dataset,
            "total_bars": len(bars),
            "total_fvg": 0,
            "message": "K 線數量少於 3 根，無法進行 FVG 偵測。",
        }

    detector = FVGPatternDetector()
    patterns = detector.detect(
        bars,
        symbol=dataset["symbol"],
        timeframe=dataset["timeframe"],
        direction=direction,
        min_size=min_size,
        tick_size=tick_size,
        lookahead_bars=lookahead_bars,
    )

    bullish = [p for p in patterns if p["direction"] == "LONG"]
    bearish = [p for p in patterns if p["direction"] == "SHORT"]
    sizes = [p["size"] for p in patterns]

    by_hour: dict[str, list[dict[str, Any]]] = {}
    for p in patterns:
        h = datetime.fromisoformat(p["formed_time"]).hour
        key = f"{h:02d}:00-{h:02d}:59"
        by_hour.setdefault(key, []).append(p)

    overall_summary = _summarize_fvg_group(patterns)

    return {
        "has_data": True,
        "dataset": dataset,
        "parameters": {
            "direction": direction,
            "min_size": min_size,
            "tick_size": tick_size,
            "lookahead_bars": lookahead_bars,
            "start_time": start_time,
            "end_time": end_time,
        },
        "total_bars": len(bars),
        "total_fvg": len(patterns),
        "direction_distribution": {
            "LONG": len(bullish),
            "SHORT": len(bearish),
        },
        "size_distribution": {
            "min": round(min(sizes), 4) if sizes else None,
            "max": round(max(sizes), 4) if sizes else None,
            "mean": round(sum(sizes) / len(sizes), 4) if sizes else None,
            "median": round(median(sizes), 4) if sizes else None,
        },
        "overall": overall_summary,
        "by_direction": {
            "LONG": _summarize_fvg_group(bullish),
            "SHORT": _summarize_fvg_group(bearish),
        },
        "by_hour": {
            k: _summarize_fvg_group(v) for k, v in sorted(by_hour.items())
        },
        "mfe_mae_reference": (
            f"以型態成立第 3 根 K 線收盤價 (bar3.close) 為參考價，觀察未來最多 {lookahead_bars} 根 K 線，"
            "非實際交易進場 MFE/MAE。"
        ),
        "censored_note": (
            f"共 {overall_summary['censored_count']} 筆樣本因接近資料結尾導致觀察期不足 {lookahead_bars} 根且尚未完全回補，"
            "已標示為截尾樣本並自完全回補率分母排除。"
        ),
        "research_disclaimer": (
            "型態偵測與統計研究不等於交易訊號，不得宣稱偵測到 FVG 即代表存在獲利機會。"
        ),
        "patterns": patterns,
    }
