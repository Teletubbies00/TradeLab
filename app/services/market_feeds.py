import json
import math
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.services.ohlcv_service import (
    get_ohlcv_dataset,
    parse_and_validate_ohlcv_csv,
    query_ohlcv_bars,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class FeedResult:
    bars: list[dict[str, Any]]
    source_label: str
    feed_type: str
    symbol: str
    timeframe: str
    is_replay: bool
    is_synthetic: bool
    delay_info: str
    latest_bar_time: str | None
    fetched_at: str
    excluded_unclosed_bar: bool = False
    status: str = "ok"  # ok | empty | error
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class MarketDataFeed(ABC):
    """Abstract replaceable market data feed interface."""

    feed_type: str = "base"

    @abstractmethod
    def fetch_closed_bars(
        self,
        symbol: str,
        timeframe: str,
        *,
        source_ref: str = "",
        replay_cursor: int | None = None,
        db_path: str | Path | None = None,
    ) -> FeedResult:
        """Fetch closed OHLCV bars for pattern scanning."""


class ReplayFeed(MarketDataFeed):
    """Replays imported OHLCV bars sequentially by replay_cursor."""

    feed_type = "replay"

    def fetch_closed_bars(
        self,
        symbol: str,
        timeframe: str,
        *,
        source_ref: str = "",
        replay_cursor: int | None = None,
        db_path: str | Path | None = None,
    ) -> FeedResult:
        now = _utc_now_iso()
        if not source_ref or not str(source_ref).strip().isdigit():
            return FeedResult(
                bars=[],
                source_label="ReplayFeed",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=True,
                is_synthetic=True,
                delay_info="歷史資料回放（非即時行情）",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error="ReplayFeed 需要有效的 OHLCV 資料集 ID (source_ref)",
            )

        dataset_id = int(str(source_ref).strip())
        ds = get_ohlcv_dataset(dataset_id, db_path=db_path)
        if not ds:
            return FeedResult(
                bars=[],
                source_label=f"Replay Dataset #{dataset_id}",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=True,
                is_synthetic=True,
                delay_info="歷史資料回放（非即時行情）",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error=f"找不到 OHLCV 資料集 #{dataset_id}",
            )

        all_bars = query_ohlcv_bars(dataset_id, limit=None, db_path=db_path)
        if not all_bars:
            return FeedResult(
                bars=[],
                source_label=f"Replay: {ds['name']}",
                feed_type=self.feed_type,
                symbol=ds["symbol"],
                timeframe=ds["timeframe"],
                is_replay=True,
                is_synthetic=True,
                delay_info="歷史資料回放（非即時行情）",
                latest_bar_time=None,
                fetched_at=now,
                status="empty",
                error="資料集沒有 K 線資料",
            )

        cursor = len(all_bars) if replay_cursor is None else max(1, min(int(replay_cursor), len(all_bars)))
        sliced = all_bars[:cursor]
        return FeedResult(
            bars=sliced,
            source_label=f"Replay: {ds['name']} (#{dataset_id})",
            feed_type=self.feed_type,
            symbol=ds["symbol"],
            timeframe=ds["timeframe"],
            is_replay=True,
            is_synthetic=True,
            delay_info="歷史資料回放（非即時行情）",
            latest_bar_time=str(sliced[-1]["timestamp"]),
            fetched_at=now,
            excluded_unclosed_bar=False,
            status="ok",
            extra={"total_bars_in_dataset": len(all_bars), "cursor": cursor},
        )


class PollingCsvFeed(MarketDataFeed):
    """Polls an OHLCV CSV file and excludes the last potentially unclosed bar."""

    feed_type = "polling_csv"

    def __init__(self, exclude_last_unclosed: bool = True) -> None:
        self.exclude_last_unclosed = exclude_last_unclosed

    def fetch_closed_bars(
        self,
        symbol: str,
        timeframe: str,
        *,
        source_ref: str = "",
        replay_cursor: int | None = None,
        db_path: str | Path | None = None,
    ) -> FeedResult:
        now = _utc_now_iso()
        path = Path(source_ref) if source_ref else None
        if not path or not path.is_file():
            return FeedResult(
                bars=[],
                source_label=f"CSV: {source_ref}",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=False,
                is_synthetic=True,
                delay_info="本地 CSV 輪詢（來源檔案不存在）",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error=f"找不到輪詢 CSV 檔案：{source_ref}",
            )

        try:
            text = path.read_text(encoding="utf-8-sig")
            parsed = parse_and_validate_ohlcv_csv(
                text, symbol=symbol, timeframe=timeframe
            )
            bars = parsed["bars"]
            excluded = False
            if self.exclude_last_unclosed and len(bars) > 0:
                bars = bars[:-1]
                excluded = True
            if not bars:
                return FeedResult(
                    bars=[],
                    source_label=f"CSV: {path.name}",
                    feed_type=self.feed_type,
                    symbol=parsed["symbol"],
                    timeframe=parsed["timeframe"],
                    is_replay=False,
                    is_synthetic=True,
                    delay_info="本地 CSV 輪詢（已排除未確認 K 線）",
                    latest_bar_time=None,
                    fetched_at=now,
                    excluded_unclosed_bar=excluded,
                    status="empty",
                    error="排除最後一根未確認 K 線後無資料",
                )
            return FeedResult(
                bars=bars,
                source_label=f"CSV: {path.name}",
                feed_type=self.feed_type,
                symbol=parsed["symbol"],
                timeframe=parsed["timeframe"],
                is_replay=False,
                is_synthetic=True,
                delay_info="本地 CSV 輪詢（已排除最後一根未確認 K 線）",
                latest_bar_time=str(bars[-1]["timestamp"]),
                fetched_at=now,
                excluded_unclosed_bar=excluded,
                status="ok",
            )
        except Exception as err:
            return FeedResult(
                bars=[],
                source_label=f"CSV: {path.name}",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=False,
                is_synthetic=True,
                delay_info="本地 CSV 輪詢",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error=str(err),
            )


YAHOO_INTERVAL_MAP: dict[str, tuple[str, str]] = {
    "1m": ("1m", "1d"),
    "5m": ("5m", "5d"),
    "15m": ("15m", "5d"),
    "30m": ("30m", "1mo"),
    "1h": ("60m", "1mo"),
    "1d": ("1d", "3mo"),
}


class YahooFinanceFeed(MarketDataFeed):
    """Public delayed market data feed using Yahoo Finance chart endpoint."""

    feed_type = "yahoo_finance"

    def __init__(self, opener: Callable[..., Any] | None = None) -> None:
        self._opener = opener

    def fetch_closed_bars(
        self,
        symbol: str,
        timeframe: str,
        *,
        source_ref: str = "",
        replay_cursor: int | None = None,
        db_path: str | Path | None = None,
    ) -> FeedResult:
        now = _utc_now_iso()
        ticker = (source_ref or symbol or "").strip()
        if timeframe not in YAHOO_INTERVAL_MAP:
            return FeedResult(
                bars=[],
                source_label=f"Yahoo Finance ({ticker})",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=False,
                is_synthetic=False,
                delay_info="外部公開延遲行情（不支援該週期）",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error=f"Yahoo Finance 公開來源不支援 {timeframe} 週期（支援 1m/5m/15m/30m/1h/1d）",
            )

        y_interval, y_range = YAHOO_INTERVAL_MAP[timeframe]
        encoded_sym = urllib.parse.quote(ticker, safe="=.-^")
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_sym}"
            f"?interval={y_interval}&range={y_range}"
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "TradeLab/0.4.0-m6"},
            method="GET",
        )

        try:
            if self._opener is not None:
                data = self._opener(req, timeout=10)
            else:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.load(resp)

            chart = (data or {}).get("chart", {})
            if chart.get("error"):
                raise ValueError(str(chart["error"]))

            results = chart.get("result") or []
            if not results:
                return FeedResult(
                    bars=[],
                    source_label=f"Yahoo Finance ({ticker})",
                    feed_type=self.feed_type,
                    symbol=symbol,
                    timeframe=timeframe,
                    is_replay=False,
                    is_synthetic=False,
                    delay_info="外部公開延遲行情（非交易所即時直連，未知/可能延遲 15 分鐘）",
                    latest_bar_time=None,
                    fetched_at=now,
                    status="empty",
                    error="Yahoo Finance 回傳空資料",
                )

            item = results[0]
            timestamps = item.get("timestamp") or []
            quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
            opens = quote.get("open") or []
            highs = quote.get("high") or []
            lows = quote.get("low") or []
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []

            bars: list[dict[str, Any]] = []
            for idx, ts_sec in enumerate(timestamps):
                o = opens[idx] if idx < len(opens) else None
                h = highs[idx] if idx < len(highs) else None
                l = lows[idx] if idx < len(lows) else None
                c = closes[idx] if idx < len(closes) else None
                v = volumes[idx] if idx < len(volumes) else 0
                if None in (o, h, l, c):
                    continue
                if not all(math.isfinite(float(x)) and float(x) > 0 for x in (o, h, l, c)):
                    continue
                dt_str = datetime.fromtimestamp(
                    int(ts_sec), tz=timezone.utc
                ).strftime("%Y-%m-%d %H:%M:%S")
                bars.append(
                    {
                        "timestamp": dt_str,
                        "open": float(o),
                        "high": float(h),
                        "low": float(l),
                        "close": float(c),
                        "volume": float(v or 0),
                    }
                )

            # Exclude the last bar conservatively since public feeds may return an unclosed bar
            excluded = False
            if len(bars) > 0:
                bars = bars[:-1]
                excluded = True

            if not bars:
                return FeedResult(
                    bars=[],
                    source_label=f"Yahoo Finance ({ticker})",
                    feed_type=self.feed_type,
                    symbol=symbol,
                    timeframe=timeframe,
                    is_replay=False,
                    is_synthetic=False,
                    delay_info="外部公開延遲行情（已排除最後一根未確認 K 線）",
                    latest_bar_time=None,
                    fetched_at=now,
                    excluded_unclosed_bar=excluded,
                    status="empty",
                    error="排除未確認 K 線後無有效資料",
                )

            return FeedResult(
                bars=bars,
                source_label=f"Yahoo Finance ({ticker})",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=False,
                is_synthetic=False,
                delay_info="外部公開延遲行情（非交易所即時直連，UTC 時間戳，已排除最後一根未確認 K 線）",
                latest_bar_time=bars[-1]["timestamp"],
                fetched_at=now,
                excluded_unclosed_bar=excluded,
                status="ok",
            )
        except urllib.error.HTTPError as err:
            err_msg = (
                "Yahoo Finance 請求過於頻繁 (HTTP 429 限流)"
                if err.code == 429
                else f"Yahoo Finance HTTP 錯誤 ({err.code})"
            )
            return FeedResult(
                bars=[],
                source_label=f"Yahoo Finance ({ticker})",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=False,
                is_synthetic=False,
                delay_info="外部公開延遲行情",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error=err_msg,
            )
        except Exception as err:
            return FeedResult(
                bars=[],
                source_label=f"Yahoo Finance ({ticker})",
                feed_type=self.feed_type,
                symbol=symbol,
                timeframe=timeframe,
                is_replay=False,
                is_synthetic=False,
                delay_info="外部公開延遲行情",
                latest_bar_time=None,
                fetched_at=now,
                status="error",
                error=f"Yahoo Finance 連線失敗：{err}",
            )


def get_feed(feed_type: str) -> MarketDataFeed:
    if feed_type == "replay":
        return ReplayFeed()
    if feed_type == "polling_csv":
        return PollingCsvFeed()
    if feed_type == "yahoo_finance":
        return YahooFinanceFeed()
    raise ValueError(f"不支援的行情來源類型：{feed_type}")
