#!/usr/bin/env python3
"""Live probe: fetch N bars for a timeframe and print spacing statistics.

Manual validation tool for extended timeframes (30s, 3m): confirms the
TradingView stream actually returns bars at the requested resolution instead
of silently substituting another one.

Usage:
    uv run python scripts/probe_timeframe_spacing.py XAUUSD \
        --exchange OANDA --timeframe 30s --max-records 50
"""

from __future__ import annotations

import argparse
import io
import logging
import statistics
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tv_ohlcv import EXTENDED_TIMEFRAME_MAP, fetch_ohlcv, resolve_timeframe

EXPECTED_INTERVAL_SECONDS = {
    "30s": 30,
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "1d": 86400,
}


def main() -> int:
    logging.getLogger().setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(
        description="Fetch N bars and print consecutive-timestamp spacing stats"
    )
    parser.add_argument("symbol")
    parser.add_argument("--exchange", default="BINANCE")
    parser.add_argument("--timeframe", default="30s", choices=sorted(EXTENDED_TIMEFRAME_MAP))
    parser.add_argument("--max-records", type=int, default=50)
    args = parser.parse_args()

    resolution = resolve_timeframe(args.timeframe)
    expected = EXPECTED_INTERVAL_SECONDS.get(args.timeframe)

    print(
        f"Fetching {args.max_records} x {args.timeframe} bars "
        f"(TV resolution {resolution!r}) for {args.exchange}:{args.symbol} ...",
        flush=True,
    )
    captured = io.StringIO()
    started = time.time()
    with redirect_stdout(captured):
        result = fetch_ohlcv(
            symbol=args.symbol,
            exchange=args.exchange,
            timeframe=args.timeframe,
            max_records=args.max_records,
        )
    elapsed = time.time() - started

    records = result.get("data") or []
    print(f"records_collected={len(records)} fetch_seconds={elapsed:.1f}")
    if len(records) < 2:
        print("Not enough records to compute spacing.", file=sys.stderr)
        return 1

    timestamps = [float(rec["timestamp"]) for rec in records]
    deltas = [round(b - a, 3) for a, b in zip(timestamps, timestamps[1:])]

    now = time.time()
    print(f"first_bar_open_utc_epoch={timestamps[0]:.0f}")
    print(f"last_bar_open_utc_epoch={timestamps[-1]:.0f} (age {now - timestamps[-1]:.1f}s)")
    print(f"deltas: n={len(deltas)} min={min(deltas)} max={max(deltas)} "
          f"median={statistics.median(deltas)} mode={statistics.mode(deltas)}")

    if expected is None:
        print(f"No expected interval known for {args.timeframe}; raw deltas: {deltas}")
        return 0

    mismatches = [(i, d) for i, d in enumerate(deltas) if d != expected]
    print(f"expected_interval={expected}s matching={len(deltas) - len(mismatches)}/{len(deltas)}")
    if mismatches:
        print(f"MISMATCHES (index, delta): {mismatches[:20]}")
        print("RESULT: FAIL — spacing does not match requested timeframe", file=sys.stderr)
        return 1

    forming = timestamps[-1] + expected > now
    print(f"last_bar_forming={forming}")
    print("RESULT: OK — all consecutive deltas match the requested timeframe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
