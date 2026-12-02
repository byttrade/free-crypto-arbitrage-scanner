"""Память ядра за сутки: структуры, которые растут с накопленными данными, ограничены."""
from arbdesk import alerts, settings


def test_alert_history_drops_spreads_gone_from_top(monkeypatch):
    """Окно скорости алертов — по связкам из топа; ушедшие из него за сутки копились тысячами ключей."""
    cfg = {**settings.get(), "minVolumeUsd": 1e18, "velocityWindowSec": 120}
    monkeypatch.setattr(settings, "get", lambda: cfg)
    monkeypatch.setattr(alerts, "_hist", {})
    monkeypatch.setattr(alerts, "_hist_gc", 0.0)
    now = [1_000_000.0]
    monkeypatch.setattr(alerts.time, "time", lambda: now[0])
    row = {"base": "X", "quote": "USDT", "kind": "perp", "buyVenue": "a", "sellVenue": "b", "spreadPct": 0.1,
           "netPct": 0, "volumeUsd": 1}
    for i in range(500):  # каждые 10 с топ — другие связки
        now[0] += 10
        alerts.check_spreads([{**row, "id": f"s{i}-{j}"} for j in range(50)])
    assert len(alerts._hist) <= 50 * 20  # только связки последних ~3 мин (окно 120 с + шаг уборки 60 с)
    assert all(f"s499-{j}" in alerts._hist for j in range(50))


def test_research_survives_cancel_from_inside(monkeypatch):
    """ccxt отменяет запрос изнутри при обрыве: расчёт пар не падает CancelledError (раньше цикл перезапускался
    через 13 с, пока прежний расчёт ещё шёл в потоке), а внешняя отмена по-прежнему проходит."""
    import asyncio

    from arbdesk import research

    monkeypatch.setattr(research, "liquid_bases", lambda _v: [{"venue": "x", "symbol": f"{i}/USDT:USDT", "base": str(i)}
                                                                for i in range(10)])
    monkeypatch.setattr(research, "_cache", {})

    async def cancelled(*_a, **_k):
        raise asyncio.CancelledError

    monkeypatch.setattr(research, "load_candles", cancelled)
    asyncio.run(research.run())
    assert research.info()["running"] is False and research.info()["status"] == "idle"

    async def slow(*_a, **_k):
        await asyncio.sleep(10)

    monkeypatch.setattr(research, "load_candles", slow)

    async def outer():
        t = asyncio.create_task(research.run())
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            return True
        return False

    assert asyncio.run(outer())


def test_scan_clients_keep_own_markets_with_shared_strings(monkeypatch):
    """Клиент сканера держит рынки только своего типа, без валют, одинаковые строки info — один объект.
    Было: спот Binance держал ещё и фьючерсы, а в info каждого рынка — свою копию списка permissionSets (85 МБ)."""
    import asyncio

    import ccxt.async_support as ccxt_async

    from arbdesk import market
    from bytx import create_exchange
    from bytx.markets import cache_key

    def rows():  # строки из JSON — каждая свой объект, как у ccxt
        def s(x):
            return "".join(list(x))
        out = []
        for i in range(3):
            for typ in ("spot", "swap"):
                sym = f"C{i}/USDT" + (":USDT" if typ == "swap" else "")
                out.append({"id": s(f"C{i}USDT"), "symbol": sym, "base": f"C{i}", "quote": "USDT", "type": typ,
                            "spot": typ == "spot", "swap": typ == "swap", "active": True,
                            "info": {"permissionSets": [[s("TRD_GRP_005"), s("TRD_GRP_006")]]}})
        return out

    async def fetch_markets(self, params={}):
        return rows()

    async def no_currencies(self, params={}):
        raise AssertionError("клиент сканера не грузит валюты")

    monkeypatch.setattr(ccxt_async.binance, "fetch_markets", fetch_markets)
    monkeypatch.setattr(ccxt_async.binance, "fetch_currencies", no_currencies)
    monkeypatch.setattr(market, "EXCHANGES", ["binance"])
    for name in ("perp", "spot", "fund_ex"):
        monkeypatch.setattr(market, name, {})

    async def run():
        market.open_clients()
        try:
            for kind, want in (("spot", "spot"), ("perp", "swap")):
                raw = market.client("binance", kind).ccxt
                await raw.load_markets()
                assert {m["type"] for m in raw.markets.values()} == {want}
                perms = [m["info"]["permissionSets"][0][0] for m in raw.markets.values()]
                assert len({id(p) for p in perms}) == 1
            # свой ключ кэша рынков: клиент ключа с теми же параметрами биржи не получит урезанные рынки сканера
            plain = create_exchange("binance", market="spot")
            assert cache_key(plain.ccxt) != cache_key(market.spot["binance"].ccxt)
            await plain.close()
        finally:
            await market.close_clients()

    asyncio.run(run())


def test_book_watch_leaves_no_orphan_streams_when_rest_fails(monkeypatch):
    """Soak 01.12: REST-снимок стакана OKX упал не BytxError — gather в _run_watch завершился, а потоки стакана
    и ленты остались жить; окно пересоздаёт поток раз в 0,4 с — за 40 мин 4153 сироты с подписками WS."""
    import asyncio
    from types import SimpleNamespace as NS

    from arbdesk import market

    async def forever(*_a, **_k):
        while True:
            await asyncio.sleep(0.01)
            yield NS(bids=[], asks=[], price=1.0, size=1.0, side="buy", timestamp=0)

    async def broken(*_a, **_k):
        raise RuntimeError("bad REST answer")

    ex = NS(stream=NS(order_book=forever, trades=forever), order_book=broken, trades=broken)
    monkeypatch.setattr(market, "watch_client", lambda spec: ex)

    async def no_step(*_a):
        return None

    monkeypatch.setattr(market, "price_step", no_step)
    monkeypatch.setattr(market, "_feed", asyncio.Queue(maxsize=400))

    async def run():
        t = asyncio.create_task(market._run_watch("okx|perp|SOL/USDT:USDT", {"venue": "okx", "symbol": "SOL/USDT:USDT"}))
        await asyncio.sleep(0.2)
        t.cancel()  # окно ушло со стакана (или пересоздаёт поток)
        await asyncio.wait({t}, timeout=1)
        await asyncio.sleep(0.05)
        return [x for x in asyncio.all_tasks() if x is not asyncio.current_task() and not x.done()]

    assert asyncio.run(run()) == []
