"""Run old async CLI diagnostics as assertions instead of ignoring False."""

import asyncio
import inspect
import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    fn = pyfuncitem.obj
    if inspect.iscoroutinefunction(fn):
        assert asyncio.run(asyncio.wait_for(fn(), 40)) is True
        return True


@pytest.fixture(autouse=True)
def recorded_sources(request, monkeypatch):
    if request.node.name not in ("test_unified_adapter", "test_websocket_manager"):
        return
    from core.ingestion.adapters import unified_adapter as u
    from unittest.mock import AsyncMock
    from decimal import Decimal

    for cls in (
        u.CoinbaseDataSource,
        u.BinanceWebSocketSource,
        u.NewsSocialDataSource,
        u.SolanaRPCDataSource,
    ):
        for method in ("connect", "disconnect", "health_check"):
            monkeypatch.setattr(cls, method, AsyncMock(return_value=True))
    for method, value in [
        ("get_current_price", Decimal(65000)),
        ("get_order_book", None),
        ("get_24h_stats", None),
    ]:
        monkeypatch.setattr(u.CoinbaseDataSource, method, AsyncMock(return_value=value))
    monkeypatch.setattr(
        u.NewsSocialDataSource, "get_fear_greed_index", AsyncMock(return_value=None)
    )

    async def stream(self):
        await asyncio.sleep(2)

    monkeypatch.setattr(u.BinanceWebSocketSource, "stream_ticker", stream)
