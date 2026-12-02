"""INT FLOW-LIVE: первый REST-снимок (до WS) тоже кормит FLOW — стакан с src="rest" и история ленты."""
import asyncio

from arbdesk import flow, market


def test_push_rest_feeds_flow(monkeypatch):
    calls = []

    async def book(*a):
        return {"venue": "binance", "symbol": "BTC/USDT:USDT", "bids": [[100, 1]], "asks": [[101, 2]]}

    async def tape(*a):
        return [{"ts": 1, "price": 100.0, "size": 1.0, "side": "buy"}]

    async def put(item):
        pass
    monkeypatch.setattr(market, "load_book", book)
    monkeypatch.setattr(market, "load_tape", tape)
    monkeypatch.setattr(market, "_put", put)
    monkeypatch.setattr(flow, "on_book", lambda *a, **k: calls.append(("book", a, k)))
    monkeypatch.setattr(flow, "on_trades", lambda *a, **k: calls.append(("tape", a, k)))
    asyncio.run(market._push_rest("binance", "BTC/USDT:USDT", "perp"))
    assert calls == []  # без ключа FLOW — как раньше
    asyncio.run(market._push_rest("binance", "BTC/USDT:USDT", "perp", flow_key="k", tick=0.1))
    assert [c[0] for c in calls] == ["book", "tape"]
    assert calls[0][1][0] == "k" and calls[0][1][4] == 0.1 and calls[0][2] == {"src": "rest"}
    assert calls[1][1][0] == "k"
