"""Deterministic readiness-state regression tests for provider-backed tools."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tradingview_server  # noqa: E402
from tradingview_server import get_historical_data, mcp, readiness_state  # noqa: E402


@pytest.fixture(autouse=True)
def restore_readiness_state():
    previous = readiness_state.snapshot()
    yield
    tradingview_server.set_provider_readiness(
        previous.provider_available,
        reason=previous.reason,
    )


def readiness_payload() -> tuple[int, dict[str, object]]:
    with TestClient(mcp.http_app(path="/mcp")) as client:
        response = client.get("/ready")
    return response.status_code, response.json()


def test_initial_not_ready_state_is_reported_and_health_stays_live():
    tradingview_server.set_provider_readiness(
        False,
        reason="provider_dependency_unavailable",
    )

    with TestClient(mcp.http_app(path="/mcp")) as client:
        health = client.get("/health")
        ready = client.get("/ready")

    assert health.status_code == 200
    assert health.json() == {"service": "tradingview", "status": "ok"}
    assert ready.status_code == 503
    assert ready.json()["status"] == "not_ready"
    assert ready.json()["reason"] == "provider_dependency_unavailable"


@pytest.mark.asyncio
async def test_historical_provider_value_error_clears_readiness_and_recovery_restores_it(
    monkeypatch,
):
    def provider_success(*args):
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

    def provider_value_error(*args):
        raise ValueError("provider returned malformed data")

    monkeypatch.setattr(tradingview_server, "fetch_ohlcv", provider_success)
    success = await get_historical_data("BTCUSD")
    assert success["success"] is True
    assert readiness_payload()[0] == 200

    monkeypatch.setattr(tradingview_server, "fetch_ohlcv", provider_value_error)
    failure = await get_historical_data("BTCUSD")
    assert failure == {
        "success": False,
        "symbol": "BTCUSD",
        "exchange": "BINANCE",
        "error": "provider returned malformed data",
    }

    status, payload = readiness_payload()
    assert status == 503
    assert payload["status"] == "not_ready"
    assert payload["reason"] == "provider_request_failed"

    with TestClient(mcp.http_app(path="/mcp")) as client:
        health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"service": "tradingview", "status": "ok"}

    monkeypatch.setattr(tradingview_server, "fetch_ohlcv", provider_success)
    recovery = await get_historical_data("BTCUSD")
    assert recovery["success"] is True
    assert readiness_payload()[0] == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("timeframe", "max_records"),
    [("invalid", 100), ("1h", 0)],
)
async def test_historical_input_value_error_does_not_clear_readiness(
    timeframe,
    max_records,
):
    tradingview_server.set_provider_readiness(True)

    result = await get_historical_data(
        "BTCUSD",
        timeframe=timeframe,
        max_records=max_records,
    )

    assert result["success"] is False
    assert readiness_payload()[0] == 200


def test_main_defaults_network_transports_to_loopback(monkeypatch):
    monkeypatch.delenv("FASTMCP_HOST", raising=False)
    monkeypatch.delenv("FASTMCP_PORT", raising=False)
    monkeypatch.delenv("FASTMCP_PATH", raising=False)
    calls = []
    monkeypatch.setattr(tradingview_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    tradingview_server.main(["--transport", "http"])

    assert calls == [
        {
            "transport": "http",
            "host": "127.0.0.1",
            "port": 8000,
            "path": "/mcp",
        }
    ]


def test_main_allows_explicit_host_override(monkeypatch):
    calls = []
    monkeypatch.setattr(tradingview_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    tradingview_server.main(
        ["--transport", "sse", "--host", "0.0.0.0", "--port", "8100"]
    )

    assert calls == [
        {
            "transport": "sse",
            "host": "0.0.0.0",
            "port": 8100,
        }
    ]
