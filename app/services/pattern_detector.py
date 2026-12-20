from abc import ABC, abstractmethod
from typing import Any


class BasePatternDetector(ABC):
    """Extensible interface for closed-bar market pattern detectors."""

    pattern_name: str = "base"

    @abstractmethod
    def detect(
        self,
        bars: list[dict[str, Any]],
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """Detect patterns strictly using closed bars without look-ahead bias."""


class FVGPatternDetector(BasePatternDetector):
    """Three-bar Fair Value Gap (FVG) detector with forward fill and reference MFE/MAE tracking."""

    pattern_name = "fvg"

    def detect(
        self,
        bars: list[dict[str, Any]],
        *,
        symbol: str = "",
        timeframe: str = "",
        direction: str = "ALL",
        min_size: float = 0.0,
        tick_size: float | None = None,
        lookahead_bars: int | None = 20,
    ) -> list[dict[str, Any]]:
        clean_dir = (direction or "ALL").strip().upper()
        if clean_dir not in ("ALL", "LONG", "SHORT"):
            raise ValueError("direction 必須為 ALL、LONG 或 SHORT")
        if min_size < 0:
            raise ValueError("min_size 不能為負數")
        if tick_size is not None and tick_size <= 0:
            raise ValueError("tick_size 必須大於 0")
        if lookahead_bars is not None and lookahead_bars <= 0:
            raise ValueError("lookahead_bars 必須大於 0")

        patterns: list[dict[str, Any]] = []
        n = len(bars)

        for i in range(2, n):
            b1 = bars[i - 2]
            b3 = bars[i]

            fvg_dir: str | None = None
            lower = 0.0
            upper = 0.0

            if float(b3["low"]) > float(b1["high"]):
                fvg_dir = "LONG"
                lower = float(b1["high"])
                upper = float(b3["low"])
            elif float(b3["high"]) < float(b1["low"]):
                fvg_dir = "SHORT"
                lower = float(b3["high"])
                upper = float(b1["low"])

            if fvg_dir is None:
                continue
            if clean_dir != "ALL" and fvg_dir != clean_dir:
                continue

            size = round(upper - lower, 6)
            if size < min_size:
                continue

            midpoint = round((lower + upper) / 2.0, 6)
            size_ticks = (
                round(size / tick_size, 2) if tick_size is not None else None
            )

            # Strictly observe bars AFTER formation bar i (j >= i + 1)
            end_idx = (
                min(n, i + 1 + lookahead_bars)
                if lookahead_bars is not None
                else n
            )
            available_forward = end_idx - (i + 1)

            first_touch_time: str | None = None
            first_touch_bars: int | None = None
            fill_50_time: str | None = None
            fill_50_bars: int | None = None
            full_fill_time: str | None = None
            full_fill_bars: int | None = None

            ref_price = float(b3["close"])
            ref_mfe = 0.0
            ref_mae = 0.0

            for j in range(i + 1, end_idx):
                fb = bars[j]
                step_bars = j - i
                fb_high = float(fb["high"])
                fb_low = float(fb["low"])
                fb_ts = str(fb["timestamp"])

                if fvg_dir == "LONG":
                    # Bullish FVG [lower, upper]: price pulls back down into upper -> midpoint -> lower
                    if first_touch_time is None and fb_low <= upper:
                        first_touch_time = fb_ts
                        first_touch_bars = step_bars
                    if fill_50_time is None and fb_low <= midpoint:
                        fill_50_time = fb_ts
                        fill_50_bars = step_bars
                    if full_fill_time is None and fb_low <= lower:
                        full_fill_time = fb_ts
                        full_fill_bars = step_bars

                    fav = max(0.0, fb_high - ref_price)
                    adv = max(0.0, ref_price - fb_low)
                else:
                    # Bearish FVG [lower, upper]: price pulls back up into lower -> midpoint -> upper
                    if first_touch_time is None and fb_high >= lower:
                        first_touch_time = fb_ts
                        first_touch_bars = step_bars
                    if fill_50_time is None and fb_high >= midpoint:
                        fill_50_time = fb_ts
                        fill_50_bars = step_bars
                    if full_fill_time is None and fb_high >= upper:
                        full_fill_time = fb_ts
                        full_fill_bars = step_bars

                    fav = max(0.0, ref_price - fb_low)
                    adv = max(0.0, fb_high - ref_price)

                if fav > ref_mfe:
                    ref_mfe = fav
                if adv > ref_mae:
                    ref_mae = adv

            is_censored = (
                lookahead_bars is not None
                and available_forward < lookahead_bars
                and full_fill_time is None
            )

            patterns.append(
                {
                    "pattern_type": "FVG",
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "formed_index": i,
                    "formed_time": str(b3["timestamp"]),
                    "direction": fvg_dir,
                    "lower": round(lower, 6),
                    "upper": round(upper, 6),
                    "midpoint": midpoint,
                    "size": size,
                    "size_ticks": size_ticks,
                    "ref_close_price": ref_price,
                    "first_touch_time": first_touch_time,
                    "first_touch_bars": first_touch_bars,
                    "fill_50_time": fill_50_time,
                    "fill_50_bars": fill_50_bars,
                    "full_fill_time": full_fill_time,
                    "full_fill_bars": full_fill_bars,
                    "is_unfilled": full_fill_time is None,
                    "is_censored": is_censored,
                    "observed_forward_bars": available_forward,
                    "ref_mfe_points": round(ref_mfe, 6),
                    "ref_mae_points": round(ref_mae, 6),
                }
            )

        return patterns
