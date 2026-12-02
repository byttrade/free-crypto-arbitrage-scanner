"""INT: «Скальпинг» подключён в hub — команды flow.* и scalp.settings.* доходят до arbdesk.flow,
подписка держит поток рынка (wanted_books), закрытый сокет снимает подписки. Сеть не нужна: предыстория — мок."""
import asyncio

import pytest

from arbdesk import flow, hub
from arbdesk.flow import sub


def test_flow_commands_routed(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    async def no_history(spec, since):
        return [], since

    monkeypatch.setattr(sub, "fetch_history", no_history)
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.subscribe(send)
        try:
            await hub.command(c, {"type": "flow.sub", "sid": ""})
            assert got[-1]["type"] == "flow.err" and got[-1]["code"] == "bad"
            await hub.command(c, {"type": "flow.sub", "sid": "s1", "venue": "binance", "kind": "perp", "symbol": "BTC/USDT:USDT"})
            assert {"venue": "binance", "kind": "perp", "symbol": "BTC/USDT:USDT"}.items() <= hub.wanted_books()[-1].items()
            await hub.command(c, {"type": "scalp.settings.get"})
            assert got[-1]["type"] == "scalp.settings" and got[-1]["ok"]
        finally:
            hub.unsubscribe(c)
        assert not [k for k in sub._subs if k[0] == id(c)]

    asyncio.run(run())


def test_screen_commands_routed_and_dropped(monkeypatch):
    """INT скринер плотностей: screen.sub/unsub доходят до arbdesk.flow.screener; закрытый сокет снимает подписку."""
    screener = pytest.importorskip("arbdesk.flow.screener")  # Pro: в публичной сборке скринера нет
    monkeypatch.setattr(screener, "_sync", lambda: None)  # без сети: опрос стаканов не запускаем
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.subscribe(send)
        try:
            await hub.command(c, {"type": "screen.sub", "top": 0})
            assert got[-1]["type"] == "screen.err" and got[-1]["text"] == "top"
            await hub.command(c, {"type": "screen.sub", "venues": ["binance"], "top": 5})
            assert id(c) in screener._socks
            await hub.command(c, {"type": "screen.unsub"})
            assert id(c) not in screener._socks
            await hub.command(c, {"type": "screen.sub", "venues": ["binance"], "top": 5})
        finally:
            hub.unsubscribe(c)
        assert id(c) not in screener._socks

    asyncio.run(run())
