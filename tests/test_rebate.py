from arbdesk.rebate import saved

RATES = {
    "okx": {"rate": 0.2, "confirmed": True},
    "bybit": {"rate": 0.3, "confirmed": True},
    "gate": {"rate": 0.5, "confirmed": True},
    "kucoin": {"rate": 0.9, "confirmed": False},
}


def fill(v, fee, cur="USDT", ts=10, **kw):
    return {"venue": v, "fee": fee, "feeCur": cur, "ts": ts, **kw}


def test_three_venues_different_fees():
    r = saved([fill("okx", 1), fill("okx", 3), fill("bybit", 10), fill("gate", 2, "BTC", px=50000)], RATES)
    assert r == {"okx": 0.8, "bybit": 3.0, "gate": 50000.0}


def test_unconfirmed_or_unknown_excluded():
    assert saved([fill("kucoin", 5), fill("mexc", 5)], RATES) == {}


def test_coin_fee_without_px_skipped_and_period():
    assert saved([fill("okx", 1, "BTC"), fill("okx", 1, ts=5), fill("okx", 1, ts=20), fill("okx", 1, ts=99)], RATES, since=8, until=50) == {"okx": 0.2}


def test_cards_only_confirmed_30d_live():
    from arbdesk.rebate import DAY_MS, cards
    now = 100 * DAY_MS
    rates = {**RATES, "okx": {"rate": 0.2, "confirmed": True, "link": "https://okx.example/r"},
             "bybit": {"rate": 0.3, "confirmed": True, "link": "javascript:alert(1)"}, "_": "note"}
    trades = [
        {"venue": "okx", "fees": 10, "quote": "USDT", "openedAt": now - DAY_MS, "closedAt": now - 1000, "tags": []},
        {"venue": "okx", "fees": 10, "quote": "USDT", "openedAt": now - 40 * DAY_MS, "closedAt": now - 31 * DAY_MS},  # старше 30 дн
        {"venue": "okx", "fees": 10, "quote": "USDT", "openedAt": now - 5, "closedAt": None, "tags": ["demo"]},  # demo
        {"venue": "kucoin", "fees": 10, "quote": "USDT", "openedAt": now - 5, "closedAt": None},  # не confirmed
    ]
    assert cards(trades, rates, now) == {
        "okx": {"rate": 20.0, "link": "https://okx.example/r", "saved30": 2.0},
        "bybit": {"rate": 30.0, "link": "", "saved30": 0.0},
        "gate": {"rate": 50.0, "link": "", "saved30": 0.0},
    }


def test_repo_rates_unconfirmed():
    from arbdesk.rebate import cards, load_rates
    r = load_rates()
    assert r and cards([], r, 0) == {}  # в репо только пример без confirmed


def test_int_keys_reply_and_api_carry_rebate(monkeypatch):
    """INT: ответ keys ядра и /api/rebate отдают rebate.snapshot() — окно и веб показывают одно и то же."""
    import asyncio

    from arbdesk import hub, main, rebate

    snap = {"bybit": {"rate": 20.0, "link": "", "saved30": 1.5}}
    monkeypatch.setattr(rebate, "snapshot", lambda: snap)
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.Client(send)
        await hub._keys(c, {"type": "keys"})
        return await main.get_rebate()

    assert asyncio.run(run()) == snap
    assert got[-1]["rebate"] == snap and got[-1]["op"] == "keys"
