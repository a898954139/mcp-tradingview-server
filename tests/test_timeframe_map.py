"""Unit tests for the extended timeframe map in tv_ohlcv (no network)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tv_ohlcv import (  # noqa: E402
    EXTENDED_TIMEFRAME_MAP,
    _add_symbol_to_sessions_extended,
    patched_timeframe_map,
    resolve_timeframe,
)
from tradingview_scraper.symbols.stream import Streamer  # noqa: E402


UPSTREAM_ENTRIES = {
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
}


def test_extended_map_keeps_all_upstream_entries():
    for tf, resolution in UPSTREAM_ENTRIES.items():
        assert EXTENDED_TIMEFRAME_MAP[tf] == resolution


def test_extended_map_adds_30s_and_3m():
    assert resolve_timeframe("30s") == "30S"
    assert resolve_timeframe("3m") == "3"


@pytest.mark.parametrize("bad", ["45s", "2m", "", "M5", "1", "10m"])
def test_resolve_timeframe_rejects_unknown(bad):
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        resolve_timeframe(bad)


class _RecordingStreamObj:
    def __init__(self):
        self.messages = []

    def send_message(self, func, args):
        self.messages.append((func, args))


class _FakeStreamer:
    def __init__(self):
        self.stream_obj = _RecordingStreamObj()


def test_patched_session_setup_message_framing_matches_upstream():
    fake = _FakeStreamer()
    _add_symbol_to_sessions_extended(fake, "qs_1", "cs_1", "OANDA:XAUUSD", "30s", 25)
    funcs = [name for name, _ in fake.stream_obj.messages]
    assert funcs == [
        "quote_add_symbols",
        "resolve_symbol",
        "create_series",
        "quote_fast_symbols",
    ]
    create_series = fake.stream_obj.messages[2][1]
    assert create_series == ["cs_1", "sds_1", "s1", "sds_sym_1", "30S", 25, ""]


def test_patched_session_setup_raises_on_unknown_timeframe():
    fake = _FakeStreamer()
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        _add_symbol_to_sessions_extended(fake, "qs_1", "cs_1", "OANDA:XAUUSD", "2m", 25)
    assert fake.stream_obj.messages == []  # no partial session setup


def test_patched_timeframe_map_restores_original():
    original = Streamer._add_symbol_to_sessions
    with patched_timeframe_map():
        assert Streamer._add_symbol_to_sessions is _add_symbol_to_sessions_extended
    assert Streamer._add_symbol_to_sessions is original
