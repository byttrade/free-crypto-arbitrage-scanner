"""Д-1: отмена общей загрузки рынков ccxt (markets_loading) у чужой задачи не превращается в 500 на /api/candles,
а собственная отмена запроса по-прежнему всплывает."""
import asyncio

import pytest

from arbdesk import market


class _Ex:
    def __init__(self, fut):
        self.fut = fut

    async def candles(self, *a, **k):
        return await self.fut  # как ccxt: ждём общую загрузку рынков


def test_foreign_cancel_gives_no_candles():
    async def run():
        fut = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(market.load_ohlc("binance", "BTC/USDT:USDT", "perp", "5m", 10, ex=_Ex(fut)))
        await asyncio.sleep(0)
        fut.cancel()  # загрузку рынков отменил её владелец
        return await task

    assert asyncio.run(run()) == []


def test_own_cancel_propagates():
    async def run():
        fut = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(market.load_ohlc("binance", "BTC/USDT:USDT", "perp", "5m", 10, ex=_Ex(fut)))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
