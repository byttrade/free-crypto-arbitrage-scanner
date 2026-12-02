"""PERF-B вариант Б: WS лучших цен только для горячего набора. Приоритет, гистерезис, лимит подписок биржи."""
import asyncio

import pytest

from arbdesk import market

REAL_RUN_LIVE = market._run_live


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(market, "_live_none", set())
    for name in ("_live", "_live_want", "_live_started", "quotes"):
        monkeypatch.setattr(market, name, {})
    monkeypatch.setattr(market, "LIVE_MAX", 4)
    started = []

    async def fake(key, venue, kind, symbol):
        started.append(key)
        await asyncio.sleep(3600)

    monkeypatch.setattr(market, "_run_live", fake)
    yield started


def _legs(*names, venue="x"):
    for n in names:
        market.quotes[market._key(venue, "perp", n)] = {}
    return [(venue, "perp", n) for n in names]


def _run(fn):
    async def go():
        out = fn()
        await asyncio.sleep(0)
        for t in market._live.values():
            t.cancel()
        return out
    return asyncio.run(go())


def test_new_hot_rows_evict_held_ones_but_hold_while_room(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(market.time, "time", lambda: t[0])

    def go():
        market.sync_live(_legs("A", "B", "C", "D"))
        first = set(market._live)
        t[0] += 10
        market.sync_live(_legs("A", "E"))  # B, C, D выпали из топа: держим двоих (есть место), E — сразу
        second = set(market._live)
        t[0] += 61
        market.sync_live(_legs("A"))  # удержание истекло
        return first, second, set(market._live)

    first, second, third = _run(go)
    k = lambda *n: {market._key("x", "perp", x) for x in n}
    assert first == k("A", "B", "C", "D")
    assert k("A", "E") <= second and len(second) == 4
    assert third == k("A")


def test_cap_and_priority_order():
    def go():
        market.sync_live(_legs("P1", "P2", "R1", "R2", "R3", "R4"))
        return set(market._live)

    assert _run(go) == {market._key("x", "perp", n) for n in ("P1", "P2", "R1", "R2")}


def test_hourly_subscription_budget_per_venue(monkeypatch):
    monkeypatch.setitem(market.LIVE_SUBS_PER_HOUR, "okx", 2)

    def go():
        market.sync_live(_legs("A", "B", "C", venue="okx"))
        return len(market._live)

    assert _run(go) == 2  # третий — на REST до следующего часа


def test_row_legs_visible_first_then_global_top():
    row = lambda s: {"buyVenue": "a", "sellVenue": "b", "kind": "perp", "buySymbol": s, "sellSymbol": s}
    legs = market.row_legs([row("G1"), row("G2")], [[row("V1")]])
    assert [x[2] for x in legs] == ["V1", "V1", "G1", "G1", "G2", "G2"]



def test_venue_without_stream_is_not_resubscribed(monkeypatch, _clean):
    from ccxt.base.errors import NotSupported

    class _Ex:
        class stream:
            @staticmethod
            def best_bid_ask(symbol):
                async def gen():
                    raise NotSupported("mexc watchBidsAsks only support spot market")
                    yield
                return gen()

    monkeypatch.setattr(market, "client", lambda v, k: _Ex())
    asyncio.run(REAL_RUN_LIVE("m|perp|A", "m", "perp", "A"))
    assert ("m", "perp") in market._live_none

    def go():
        market.sync_live(_legs("A", "B", venue="m") + _legs("C"))
        return set(market._live)

    assert _run(go) == {market._key("x", "perp", "C")}  # MEXC перп — на REST, без переподписки каждые 10 с


def test_tick_loop_hot_set_takes_client_visible_rows(monkeypatch):
    """INT: _tick_loop кладёт в горячий набор видимые строки клиента со сканером (его фильтр), а не только топ спредов."""
    from arbdesk import hub, views
    rows = [{"buyVenue": "htx", "sellVenue": "kucoin", "kind": "perp", "buySymbol": f"C{i}/USDT:USDT",
             "sellSymbol": f"C{i}/USDT:USDT", "base": f"C{i}", "quote": "USDT", "spreadPct": 5 - i / 100,
             "volumeUsd": 1e6, "netPct": 1.0} for i in range(150)]
    rows[120].update(buyVenue="okx", sellVenue="gate")  # вне общего топа, но единственная строка в фильтре клиента
    monkeypatch.setattr(hub, "build_cross", lambda: rows)
    monkeypatch.setattr(hub.depth, "refresh", lambda r: None)
    monkeypatch.setattr(hub.depth, "annotate", lambda r: None)
    monkeypatch.setattr(hub.transfers, "annotate", lambda r: None)
    monkeypatch.setattr(hub, "send_spreads", lambda r: asyncio.sleep(0))
    monkeypatch.setattr(hub, "hot_legs", lambda: [])
    monkeypatch.setattr(hub, "wanted_books", lambda: [])
    monkeypatch.setattr(hub, "coin_legs", {})  # ноги открытых карточек монет от других тестов
    live = []
    monkeypatch.setattr(hub, "sync_live", live.append)
    monkeypatch.setattr(hub.alerts, "check_spreads", lambda r: None)
    if hub.lines:  # Pro
        monkeypatch.setattr(hub.lines, "check", lambda q: None)

    async def run():
        c = hub.subscribe(lambda m: asyncio.sleep(0))
        c.scan, c.view = True, views.parse({"venues": ["okx", "gate"]})
        hidden = hub.subscribe(lambda m: asyncio.sleep(0))
        hidden.view = views.parse({"venues": ["bybit", "mexc"]})  # сканер не на экране — его вид не берём
        try:
            t = asyncio.create_task(hub._tick_loop())
            await asyncio.sleep(0.2)
            t.cancel()
        finally:
            hub.unsubscribe(c)
            hub.unsubscribe(hidden)

    asyncio.run(run())
    legs = live[0]
    assert legs[:2] == [("okx", "perp", "C120/USDT:USDT"), ("gate", "perp", "C120/USDT:USDT")]  # видимые — первыми
    assert ("htx", "perp", f"C{market.LIVE_ROWS - 1}/USDT:USDT") in legs and ("htx", "perp", f"C{market.LIVE_ROWS}/USDT:USDT") not in legs
