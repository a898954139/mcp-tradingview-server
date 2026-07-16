#!/usr/bin/env python3
"""CLI helper for dumping TradingView OHLCV data as JSON."""

from __future__ import annotations

import argparse
import io
import json
import logging
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tv_ohlcv import fetch_ohlcv


def main() -> int:
    logging.getLogger().setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(description="Dump TradingView OHLCV data to stdout or file")
    parser.add_argument("symbol")
    parser.add_argument("--exchange", default="BINANCE")
    parser.add_argument("--timeframe", default="1m")
    parser.add_argument("--max-records", type=int, default=120)
    parser.add_argument("--output")
    args = parser.parse_args()

    captured_stdout = io.StringIO()
    with redirect_stdout(captured_stdout):
        result = fetch_ohlcv(
            symbol=args.symbol,
            exchange=args.exchange,
            timeframe=args.timeframe,
            max_records=args.max_records,
        )

    text = json.dumps(result, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
