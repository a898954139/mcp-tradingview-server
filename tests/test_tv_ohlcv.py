"""Contract tests for normalized TradingView OHLCV responses."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tradingview_server  # noqa: E402
from tradingview_server import mcp, readiness_state, set_provider_readiness  # noqa: E402
from tv_ohlcv import (  # noqa: E402
    MAX_RECORDS,
    fetch_ohlcv,
    normalize_candles,
)


AS_OF = datetime(2026, 7, 16, 12, 30, tzinfo=timezone.utc)


def candle(timestamp: str, value: float = 100.0) -> dict[str, object]:
    return {
        "timestamp": timestamp,
        "open": value,
        "high": value + 2,
        "low": value - 2,
        "close": value + 1,
        "volume": 10,
    }


def test_normalize_candles_returns_utc_closed_candles_and_drops_open_final_bar():
    rows = [
        candle("2026-07-16T18:00:00+08:00"),
        candle("2026-07-16T12:00:00Z", 101),
    ]

    normalized = normalize_candles(rows, "1h", as_of=AS_OF)

    assert normalized == [
        {
            "timestamp": "2026-07-16T10:00:00Z",
            "open": 100.0,
            "high": 102.0,
            "low": 98.0,
            "close": 101.0,
            "volume": 10.0,
            "is_closed": True,
        }
    ]


@pytest.mark.parametrize(
    "invalid",
    [
        {"timestamp": "2026-07-16T10:00:00Z"},
        {**candle("2026-07-16T10:00:00Z"), "close": "not-a-number"},
        {**candle("2026-07-16T10:00:00Z"), "volume": float("nan")},
        {**candle("2026-07-16T10:00:00Z"), "high": 99},
    ],
)
def test_normalize_candles_rejects_malformed_records(invalid):
    with pytest.raises(ValueError, match="malformed candle"):
        normalize_candles([invalid], "1h", as_of=AS_OF)


def test_normalize_candles_rejects_duplicate_timestamps():
    rows = [candle("2026-07-16T10:00:00Z"), candle("2026-07-16T10:00:00+00:00")]

    with pytest.raises(ValueError, match="duplicate candle timestamp"):
        normalize_candles(rows, "1h", as_of=AS_OF)


def test_normalize_candles_rejects_out_of_order_timestamps():
    rows = [candle("2026-07-16T11:00:00Z"), candle("2026-07-16T10:00:00Z")]

    with pytest.raises(ValueError, match="out-of-order"):
        normalize_candles(rows, "1h", as_of=AS_OF)


def test_fetch_ohlcv_has_deterministic_provider_metadata(monkeypatch):
    raw_rows = [
        candle("2026-07-16T10:00:00Z"),
        candle("2026-07-16T11:00:00Z", 101),
        candle("2026-07-16T12:00:00Z", 102),
    ]
    calls: list[dict[str, object]] = []

    class FakeStreamer:
        def __init__(self, **kwargs):
            calls.append({"init": kwargs})

        def stream(self, **kwargs):
            calls.append({"stream": kwargs})
            return {"ohlc": raw_rows}

    monkeypatch.setattr("tv_ohlcv.Streamer", FakeStreamer)

    result = fetch_ohlcv(
        "XAUUSD",
        exchange="OANDA",
        timeframe="1h",
        max_records=200,
        as_of=AS_OF,
    )

    assert result == {
        "symbol": "XAUUSD",
        "exchange": "OANDA",
        "provider": "tradingview",
        "provider_symbol": "OANDA:XAUUSD",
        "timeframe": "1h",
        "records_collected": 2,
        "last_candle_at": "2026-07-16T11:00:00Z",
        "data": [
            {
                "timestamp": "2026-07-16T10:00:00Z",
                "open": 100.0,
                "high": 102.0,
                "low": 98.0,
                "close": 101.0,
                "volume": 10.0,
                "is_closed": True,
            },
            {
                "timestamp": "2026-07-16T11:00:00Z",
                "open": 101.0,
                "high": 103.0,
                "low": 99.0,
                "close": 102.0,
                "volume": 10.0,
                "is_closed": True,
            },
        ],
    }
    assert calls == [
        {"init": {"export_result": True, "export_type": "json"}},
        {
            "stream": {
                "exchange": "OANDA",
                "symbol": "XAUUSD",
                "timeframe": "1h",
                "numb_price_candles": 200,
            }
        },
    ]


def test_fetch_ohlcv_rejects_invalid_max_records_before_network(monkeypatch):
    class UnexpectedStreamer:
        def __init__(self, **kwargs):
            raise AssertionError("network transport should not be initialized")

    monkeypatch.setattr("tv_ohlcv.Streamer", UnexpectedStreamer)

    with pytest.raises(ValueError, match="max_records"):
        fetch_ohlcv("BTCUSD", max_records=MAX_RECORDS + 1)


def test_long_lookback_limit_covers_h1_two_year_and_d1_five_year_requests():
    assert MAX_RECORDS >= 17_520
    assert MAX_RECORDS >= 1_825


def test_http_health_and_readiness_routes_are_available_without_browser():
    previous = readiness_state.snapshot()
    set_provider_readiness(True)
    try:
        with TestClient(mcp.http_app(path="/mcp")) as client:
            health = client.get("/health")
            ready = client.get("/ready")
    finally:
        set_provider_readiness(previous.provider_available, reason=previous.reason)

    assert health.status_code == 200
    assert health.json() == {"service": "tradingview", "status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {
        "service": "tradingview",
        "status": "ready",
        "transport": "headless",
        "provider": "tradingview",
        "provider_status": "available",
    }


def test_readiness_route_reports_provider_unavailable():
    previous = readiness_state.snapshot()
    set_provider_readiness(False, reason="provider_request_failed")
    try:
        with TestClient(mcp.http_app(path="/mcp")) as client:
            health = client.get("/health")
            response = client.get("/ready")
    finally:
        set_provider_readiness(previous.provider_available, reason=previous.reason)

    assert response.status_code == 503
    assert health.status_code == 200
    assert health.json() == {"service": "tradingview", "status": "ok"}
    assert response.json() == {
        "service": "tradingview",
        "status": "not_ready",
        "transport": "headless",
        "provider": "tradingview",
        "provider_status": "unavailable",
        "reason": "provider_request_failed",
    }


def test_main_defaults_network_transports_to_loopback(monkeypatch):
    monkeypatch.delenv("FASTMCP_HOST", raising=False)
    monkeypatch.delenv("FASTMCP_PORT", raising=False)
    monkeypatch.delenv("FASTMCP_PATH", raising=False)
    calls = []
    monkeypatch.setattr(tradingview_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    tradingview_server.main(["--transport", "http"])

    assert calls == [{
        "transport": "http",
        "host": "127.0.0.1",
        "port": 8000,
        "path": "/mcp",
    }]


def test_main_allows_explicit_public_host_configuration(monkeypatch):
    calls = []
    monkeypatch.setattr(tradingview_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    tradingview_server.main([
        "--transport", "sse", "--host", "0.0.0.0", "--port", "8100"
    ])

    assert calls == [{
        "transport": "sse",
        "host": "0.0.0.0",
        "port": 8100,
    }]


def test_main_honors_explicit_fastmcp_host_environment(monkeypatch):
    monkeypatch.setenv("FASTMCP_HOST", "192.0.2.10")
    calls = []
    monkeypatch.setattr(tradingview_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    tradingview_server.main(["--transport", "http"])

    assert calls == [{
        "transport": "http",
        "host": "192.0.2.10",
        "port": 8000,
        "path": "/mcp",
    }]


def test_main_keeps_stdio_transport_host_independent(monkeypatch):
    monkeypatch.setenv("FASTMCP_HOST", "0.0.0.0")
    calls = []
    monkeypatch.setattr(tradingview_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    tradingview_server.main(["--transport", "stdio"])

    assert calls == [{}]


@pytest.mark.asyncio
async def test_mcp_historical_tool_offloads_blocking_fetch(monkeypatch):
    calls: list[tuple[object, tuple[object, ...], dict[str, object]]] = []

    def fake_fetch(*args, **kwargs):
        return {
            "symbol": args[0],
            "exchange": args[1],
            "provider": "tradingview",
            "provider_symbol": f"{args[1]}:{args[0]}",
            "timeframe": args[2],
            "records_collected": 0,
            "last_candle_at": None,
            "data": [],
        }

    async def fake_to_thread(func, *args, **kwargs):
        calls.append((func, args, kwargs))
        return func(*args, **kwargs)

    monkeypatch.setattr(tradingview_server, "fetch_ohlcv", fake_fetch)
    monkeypatch.setattr(tradingview_server.asyncio, "to_thread", fake_to_thread)

    result = await tradingview_server.get_historical_data(
        "BTCUSD", exchange="BINANCE", timeframe="1h", max_records=25
    )

    assert result["success"] is True
    assert result["provider_symbol"] == "BINANCE:BTCUSD"
    assert calls == [(fake_fetch, ("BTCUSD", "BINANCE", "1h", 25), {})]
