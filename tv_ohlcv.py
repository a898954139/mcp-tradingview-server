#!/usr/bin/env python3
"""Shared TradingView OHLCV helpers for the MCP server and local scripts."""

from __future__ import annotations

import json
import math
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from numbers import Real
from threading import RLock
from typing import Any, Dict, Mapping, Sequence

from tradingview_scraper.symbols.stream import Streamer

# Extended timeframe -> TradingView resolution map.
#
# The upstream tradingview_scraper Streamer hardcodes a timeframe_map inside
# ``Streamer._add_symbol_to_sessions`` and silently coerces any unknown
# timeframe to '1' (1 minute) via ``timeframe_map.get(timeframe, '1')``.
# We extend that map with '30s' and '3m' (both valid TradingView resolutions:
# '30S' seconds-based, '3' minutes-based) and REFUSE unknown timeframes with a
# ValueError instead of silently substituting 1m.
EXTENDED_TIMEFRAME_MAP: Dict[str, str] = {
    # Upstream entries (keep identical to tradingview_scraper streamer.py).
    "1m": "1",
    "5m": "5",
    "15m": "15",
    "30m": "30",
    "1h": "60",
    "2h": "120",
    "4h": "240",
    "1d": "1D",
    "1w": "1W",
    "1M": "1M",
    # Extensions.
    "30s": "30S",
    "3m": "3",
}

# The v2 structure pipeline needs a two-year H1 lookback (17,520 candles) and
# a five-year D1 lookback (1,825 candles). Keep one explicit upper bound for
# the MCP boundary so callers cannot accidentally request an unbounded stream.
MAX_RECORDS = 50_000

_TIMEFRAME_SECONDS = {
    "30s": 30,
    "1m": 60,
    "3m": 3 * 60,
    "5m": 5 * 60,
    "15m": 15 * 60,
    "30m": 30 * 60,
    "1h": 60 * 60,
    "2h": 2 * 60 * 60,
    "4h": 4 * 60 * 60,
    "1d": 24 * 60 * 60,
    "1w": 7 * 24 * 60 * 60,
}

_UPSTREAM_STREAMER = Streamer
_PATCH_LOCK = RLock()


class HistoricalInputError(ValueError):
    """A caller supplied an invalid historical-data request."""


def resolve_timeframe(timeframe: str) -> str:
    """Return the TradingView chart resolution for ``timeframe``.

    Raises ValueError for any timeframe not in EXTENDED_TIMEFRAME_MAP — never
    silently substitute a different resolution.
    """
    try:
        return EXTENDED_TIMEFRAME_MAP[timeframe]
    except KeyError:
        supported = ", ".join(sorted(EXTENDED_TIMEFRAME_MAP))
        raise HistoricalInputError(
            f"Unsupported timeframe {timeframe!r}; supported: {supported}"
        ) from None


def _parse_utc_timestamp(value: Any) -> datetime:
    """Parse a TradingView timestamp into an aware UTC datetime."""
    try:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, Real) and not isinstance(value, bool):
            seconds = float(value)
            if not math.isfinite(seconds):
                raise ValueError("timestamp is not finite")
            # TradingView emits seconds, while some test/adaptor transports
            # use milliseconds. Accept both at this provider boundary.
            if abs(seconds) >= 10_000_000_000:
                seconds /= 1_000
            parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
        elif isinstance(value, str):
            text = value.strip()
            if text.endswith("Z"):
                text = f"{text[:-1]}+00:00"
            parsed = datetime.fromisoformat(text)
        else:
            raise ValueError("unsupported timestamp type")
    except (OverflowError, TypeError, ValueError) as exc:
        raise ValueError(f"malformed candle: timestamp ({exc})") from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("malformed candle: timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"malformed candle: {field} must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"malformed candle: {field} must be finite")
    return number


def _candle_end(timestamp: datetime, timeframe: str) -> datetime:
    if timeframe == "1M":
        if timestamp.month == 12:
            return timestamp.replace(
                year=timestamp.year + 1,
                month=1,
                day=1,
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
        return timestamp.replace(
            month=timestamp.month + 1,
            day=1,
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        )
    return timestamp + timedelta(seconds=_TIMEFRAME_SECONDS[timeframe])


def _utc_isoformat(timestamp: datetime) -> str:
    return timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_candles(
    rows: Sequence[Mapping[str, Any]],
    timeframe: str,
    *,
    as_of: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return ordered, valid, closed candles with canonical UTC timestamps.

    The scraper can include the currently forming candle. It is intentionally
    omitted here so downstream structure calculations only consume closed
    bars. Any malformed, duplicate, or out-of-order source record is rejected
    instead of being silently repaired.
    """
    resolve_timeframe(timeframe)
    if timeframe not in _TIMEFRAME_SECONDS and timeframe != "1M":
        raise ValueError(f"Unsupported timeframe {timeframe!r}")

    reference_time = as_of or datetime.now(timezone.utc)
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    reference_time = reference_time.astimezone(timezone.utc)

    normalized: list[dict[str, Any]] = []
    previous_timestamp: datetime | None = None
    seen: set[datetime] = set()
    required_fields = ("timestamp", "open", "high", "low", "close", "volume")

    for row in rows:
        if not isinstance(row, Mapping) or any(field not in row for field in required_fields):
            raise ValueError("malformed candle: missing required OHLCV field")

        timestamp = _parse_utc_timestamp(row["timestamp"])
        if timestamp in seen:
            raise ValueError(f"duplicate candle timestamp: {_utc_isoformat(timestamp)}")
        if previous_timestamp is not None and timestamp < previous_timestamp:
            raise ValueError("out-of-order candle timestamp")
        seen.add(timestamp)
        previous_timestamp = timestamp

        open_value = _finite_number(row["open"], "open")
        high_value = _finite_number(row["high"], "high")
        low_value = _finite_number(row["low"], "low")
        close_value = _finite_number(row["close"], "close")
        volume_value = _finite_number(row["volume"], "volume")
        if volume_value < 0:
            raise ValueError("malformed candle: volume must be non-negative")
        if high_value < max(open_value, close_value) or low_value > min(open_value, close_value):
            raise ValueError("malformed candle: high/low does not contain open/close")

        if _candle_end(timestamp, timeframe) > reference_time:
            continue

        normalized.append(
            {
                "timestamp": _utc_isoformat(timestamp),
                "open": open_value,
                "high": high_value,
                "low": low_value,
                "close": close_value,
                "volume": volume_value,
                "is_closed": True,
            }
        )

    return normalized


def _validate_max_records(max_records: int) -> None:
    if isinstance(max_records, bool) or not isinstance(max_records, int):
        raise HistoricalInputError("max_records must be an integer")
    if max_records < 1 or max_records > MAX_RECORDS:
        raise HistoricalInputError(f"max_records must be between 1 and {MAX_RECORDS}")


def _add_symbol_to_sessions_extended(
    self,
    quote_session: str,
    chart_session: str,
    exchange_symbol: str,
    timeframe: str = "1m",
    numb_candles: int = 10,
):
    """Copy of ``Streamer._add_symbol_to_sessions`` with the extended map.

    Message framing is kept byte-identical to the upstream implementation; the
    only change is the resolution lookup (extended map + ValueError on miss,
    replacing the silent ``.get(timeframe, '1')`` default).
    """
    resolution = resolve_timeframe(timeframe)
    resolve_symbol = json.dumps({"adjustment": "splits", "symbol": exchange_symbol})
    self.stream_obj.send_message("quote_add_symbols", [quote_session, f"={resolve_symbol}"])
    self.stream_obj.send_message("resolve_symbol", [chart_session,
                                                    "sds_sym_1", f"={resolve_symbol}"])
    self.stream_obj.send_message("create_series", [chart_session,
                                                   "sds_1", "s1", "sds_sym_1", resolution,
                                                   numb_candles, ""])
    self.stream_obj.send_message("quote_fast_symbols", [quote_session, exchange_symbol])


class _ExtendedStreamer(_UPSTREAM_STREAMER):
    """Streamer variant with fail-closed native timeframe resolution."""

    _add_symbol_to_sessions = _add_symbol_to_sessions_extended


@contextmanager
def patched_timeframe_map():
    """Temporarily patch the upstream class for legacy unit-test callers.

    Production fetches use ``_ExtendedStreamer`` and do not mutate this
    process-global class. The lock keeps this compatibility helper safe when
    an older caller still uses it directly.
    """
    with _PATCH_LOCK:
        original = getattr(Streamer, "_add_symbol_to_sessions", None)
        if original is None:
            yield
            return
        Streamer._add_symbol_to_sessions = _add_symbol_to_sessions_extended
        try:
            yield
        finally:
            Streamer._add_symbol_to_sessions = original


def fetch_ohlcv(
    symbol: str,
    exchange: str = "BINANCE",
    timeframe: str = "1h",
    max_records: int = 100,
    *,
    as_of: datetime | None = None,
) -> Dict[str, Any]:
    """Fetch OHLCV candles from TradingView with native timeframe resolution.

    Raises ValueError before any network activity when ``timeframe`` is not in
    EXTENDED_TIMEFRAME_MAP.
    """
    resolve_timeframe(timeframe)  # validate at the boundary; fail fast
    _validate_max_records(max_records)
    streamer_type = (
        Streamer if Streamer is not _UPSTREAM_STREAMER else _ExtendedStreamer
    )
    streamer = streamer_type(export_result=True, export_type="json")
    raw_result = streamer.stream(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        numb_price_candles=max_records,
    )

    data = normalize_candles(raw_result.get("ohlc", []), timeframe, as_of=as_of)
    return {
        "symbol": symbol,
        "exchange": exchange,
        "provider": "tradingview",
        "provider_symbol": f"{exchange}:{symbol}",
        "timeframe": timeframe,
        "records_collected": len(data),
        "last_candle_at": data[-1]["timestamp"] if data else None,
        "data": data,
    }
