"""Расчёт пар (каждые 30 мин) берёт свежие 4h-свечи: кэш живёт до закрытия текущей свечи, а не навсегда."""
import asyncio

from arbdesk import research

H4 = 4 * 60 * 60 * 1000


def test_candle_cache_refreshes_after_bar_close(monkeypatch):
    calls = []

    async def load(venue, symbol, kind, tf, limit):
        calls.append(symbol)
        return [(i * H4, 1.0) for i in range(60)]

    now = [10 * H4 + 1000]
    monkeypatch.setattr(research, "load_candles", load)
    monkeypatch.setattr(research, "_now_ms", lambda: now[0])
    monkeypatch.setattr(research, "_cache", {})
    asyncio.run(research._candles("bybit", "BTC/USDT:USDT"))
    now[0] += 30 * 60 * 1000  # та же 4h-свеча — из кэша
    asyncio.run(research._candles("bybit", "BTC/USDT:USDT"))
    assert len(calls) == 1
    now[0] += H4  # свеча закрылась — новые данные
    asyncio.run(research._candles("bybit", "BTC/USDT:USDT"))
    assert len(calls) == 2
