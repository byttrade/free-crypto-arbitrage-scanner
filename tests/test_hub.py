"""Hub ядра: подписка, фильтр подписчика, отсев зависших, /ws поверх hub."""
import asyncio

from fastapi.testclient import TestClient

from arbdesk import hub, update


def _rows():
    base = {"kind": "perp", "quote": "USDT", "buyVenue": "binance", "sellVenue": "bybit", "netPct": 0.1,
            "volumeUsd": 1e6, "buySymbol": "X", "sellSymbol": "X"}
    return [{**base, "id": "a", "base": "BTC", "spreadPct": 0.5}, {**base, "id": "b", "base": "ETH", "spreadPct": 0.2}]


def test_each_subscriber_gets_own_view_and_dead_is_dropped(monkeypatch):
    monkeypatch.setattr(hub, "build_cross", _rows)
    monkeypatch.setattr(hub, "build_funding", lambda: [])
    got_a, got_b = [], []

    async def send_a(m):
        got_a.append(m)

    async def send_b(m):
        got_b.append(m)

    async def dead(m):
        raise ConnectionError

    async def run():
        a, b, d = hub.subscribe(send_a), hub.subscribe(send_b), hub.subscribe(dead)
        await hub.command(a, {"type": "view", "q": "eth"})
        await hub.command(b, {"type": "books", "books": [{"venue": "okx", "symbol": "X"}] * 9})
        await hub.send_spreads(_rows())
        return a, b, d

    a, b, d = asyncio.run(run())
    try:
        assert [r["id"] for r in got_a[-1]["rows"]] == ["b"]  # фильтр a
        assert [r["id"] for r in got_b[-1]["rows"]] == ["a", "b"]  # b без фильтра
        assert len(b.books) == hub.BOOKS_MAX and d not in hub.clients  # не больше BOOKS_MAX потоков; зависший отписан
    finally:
        hub.unsubscribe(a)
        hub.unsubscribe(b)


def test_trade_blocked_during_update(monkeypatch):
    monkeypatch.setattr(update, "updating", True)
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.subscribe(send)
        await hub.command(c, {"type": "place"})
        await asyncio.sleep(0.01)
        hub.unsubscribe(c)

    asyncio.run(run())
    assert got == [{"type": "order_ack", "ok": False, "text": hub.UPDATING}]


def test_ws_snapshot_then_view(monkeypatch):
    monkeypatch.setattr(hub, "build_cross", _rows)
    monkeypatch.setattr(hub, "build_funding", lambda: [])
    from arbdesk import guard, main

    c = TestClient(main.app, base_url="http://127.0.0.1", headers={guard.TOKEN_HEADER: guard.TOKEN})
    with c.websocket_connect("ws://127.0.0.1/ws", headers={"origin": "http://127.0.0.1"}) as ws:
        kinds = [ws.receive_json()["type"] for _ in range(6)]
        assert kinds == ["hello", "spreads", "pairs", "funding", "journal", "risk"]
        ws.send_json({"type": "view", "q": "BTC"})
        msg = ws.receive_json()
        assert msg["type"] == "spreads" and [r["id"] for r in msg["rows"]] == ["a"] and msg["total"] == 1
    assert not hub.clients


def test_coin_settings_health_commands(monkeypatch, tmp_path):
    from arbdesk import settings

    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(settings, "FILE", tmp_path / "settings.json")
    monkeypatch.setattr(hub, "coin_venues", lambda b, q, k: [{"venue": "okx", "symbol": f"{b}/{q}", "bid": 1, "ask": 2}])
    monkeypatch.setattr(hub, "adapter_status", lambda: [{"venue": "okx", "kind": "perp", "ageSec": 1, "count": 5}])
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.subscribe(send)
        await hub.command(c, {"type": "coin", "base": "btc", "quote": "usdt", "kind": "bad"})
        await hub.command(c, {"type": "settings", "patch": {"watch": ["eth", "", 5], "evil": 1}})
        await hub.command(c, {"type": "health"})
        hub.unsubscribe(c)

    asyncio.run(run())
    coin, saved, health = got
    assert coin["kind"] == "perp" and coin["rows"][0]["symbol"] == "BTC/USDT" and ("okx", "perp", "BTC/USDT") in hub.coin_legs
    assert saved["settings"]["watch"] == ["ETH"] and "evil" not in saved["settings"]  # save чистит ввод
    assert health["quotes"][0]["count"] == 5


def test_key_commands_never_echo_secrets(monkeypatch, tmp_path):
    from arbdesk import trade, vault

    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.json")
    monkeypatch.setattr(vault, "_open", {})
    monkeypatch.setattr(vault, "_usdt", {})

    async def no_net():
        return vault.public()

    monkeypatch.setattr(vault, "refresh", no_net)
    monkeypatch.setattr(trade, "kick", lambda: None)
    vault.load()
    got = []

    async def send(m):
        got.append(m)

    async def run(*msgs):
        c = hub.subscribe(send)
        for m in msgs:
            await hub.command(c, m)
            await asyncio.sleep(0.02)
        hub.unsubscribe(c)

    add = {"type": "key_add", "venue": "bybit", "apiKey": "K-SECRET-1", "apiSecret": "S-SECRET-2", "vaultSecret": "pw", "demo": True}
    asyncio.run(run(add, {**add, "vaultSecret": "other"}))
    assert got[0]["ok"] and len(got[0]["rows"]) == 1 and not got[0]["rows"][0]["locked"]
    assert got[1]["ok"] is False and "секрет" in got[1]["error"] and len(got[1]["rows"]) == 1
    assert "SECRET" not in repr(got)  # ни ключ, ни секрет в ответах

    vault._open.clear()
    got.clear()
    kid = vault.public()[0]["id"]
    asyncio.run(run({"type": "keys_unlock", "vaultSecret": "bad"}, {"type": "keys_unlock", "vaultSecret": "pw"},
                    {"type": "key_delete", "id": kid}))
    assert [m.get("ok") for m in got] == [False, True, None]
    assert got[0]["error"] == "секрет не подошёл" and got[0]["rows"][0]["locked"]
    assert not got[1]["rows"][0]["locked"] and got[2]["rows"] == []


def test_risk_set_only_for_existing_key(monkeypatch, tmp_path):
    from arbdesk import risk, settings, vault
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path)
    monkeypatch.setattr(risk, "_cfg", {})
    monkeypatch.setattr(vault, "public", lambda: [{"id": "k1"}])
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.subscribe(send)
        await hub.command(c, {"type": "risk_set", "keyId": "nope", "limits": {"dayLoss": 10}})
        await hub.command(c, {"type": "risk_set", "keyId": "k1", "limits": {"dayLoss": "x"}})
        await hub.command(c, {"type": "risk_set", "keyId": "k1", "limits": {"dayLoss": 10}})
        await asyncio.sleep(0.01)
        hub.unsubscribe(c)

    asyncio.run(run())
    errs = [m["text"] for m in got if m["type"] == "order_ack"]
    assert "ключ не найден" in errs[0] and "нужно число" in errs[1] and list(risk._cfg) == ["k1"]
    assert got[-1]["type"] == "risk" and got[-1]["rows"][0]["limits"] == {"dayLoss": 10.0}


def test_conditional_orders_reach_trade(monkeypatch):
    """demo 30.11: cond_place / cond_cancel не было в TRADE — окно и веб слали, ядро молча выбрасывало."""
    from arbdesk import trade
    seen = []

    async def handle(client, msg):
        seen.append(msg["type"])
    monkeypatch.setattr(trade, "handle", handle)

    async def run():
        c = hub.subscribe(lambda m: asyncio.sleep(0))
        for t in ("cond_place", "cond_cancel"):
            await hub.command(c, {"type": t})
        await asyncio.sleep(0.01)
        hub.unsubscribe(c)
    asyncio.run(run())
    assert seen == ["cond_place", "cond_cancel"]


def test_unlock_starts_sessions_first_and_reads_balances_in_parallel(monkeypatch):
    """demo 30.11: окно ждало ответа на разблокировку 37 с — балансы 6 ключей читались по очереди (у каждого — список
    рынков, до 20 с), и только потом поднимались сессии. Сессии — сразу, балансы — параллельно."""
    from types import SimpleNamespace as NS
    from arbdesk import hub, trade, vault
    order, live = [], [0]

    class Ex:
        async def balance(self):
            live[0] += 1
            order.append(("bal", live[0]))
            await asyncio.sleep(0.05)
            live[0] -= 1
            return NS(items={"USDT": NS(free=5)})

        async def close(self):
            pass
    rows = [{"id": f"k{i}", "venue": "bybit", "demo": True} for i in range(3)]
    monkeypatch.setattr(vault, "unlock", lambda s: None)
    monkeypatch.setattr(vault, "_rows", rows)
    monkeypatch.setattr(vault, "_open", {r["id"]: {"apiKey": "a"} for r in rows})
    monkeypatch.setattr(vault, "_usdt", {})
    monkeypatch.setattr(vault, "auth", lambda *a: {})
    monkeypatch.setattr(vault, "create_exchange", lambda *a, **k: Ex())
    monkeypatch.setattr(vault, "public", lambda: [dict(r, usdt=vault._usdt.get(r["id"])) for r in rows])
    monkeypatch.setattr(trade, "kick", lambda: order.append(("kick",)))
    out = asyncio.run(hub.unlock_keys("s"))
    assert order[0] == ("kick",)
    assert max(n for *_, n in order[1:]) == 3  # все три баланса в полёте одновременно
    assert [r["usdt"] for r in out] == [5.0, 5.0, 5.0]


def test_pair_hist_command(monkeypatch):
    """V-36: окно спрашивает историю z пары командой ядра — те же точки, что /api/pairs/{id} у веба."""
    asked = []

    async def history(pid, until=None):
        asked.append((pid, until))
        return {"points": [{"ts": 1, "y": 2, "x": 3, "spread": 0.1, "z": 0.5}]} if pid == "p" else None

    monkeypatch.setattr(hub.research, "history", history)
    got = []

    async def send(m):
        got.append(m)

    async def run():
        c = hub.subscribe(send)
        try:
            await hub.command(c, {"type": "pair_hist", "id": "p"})
            await hub.command(c, {"type": "pair_hist", "id": "p", "until": "bad"})
            await hub.command(c, {"type": "pair_hist", "id": "zz", "until": 5})
            await asyncio.sleep(0.05)
        finally:
            hub.unsubscribe(c)

    asyncio.run(run())
    hist = [m for m in got if m["type"] == "pair_hist"]
    assert asked == [("p", None), ("p", None), ("zz", 5)]
    assert hist[0] == {"type": "pair_hist", "id": "p", "older": False, "points": [{"ts": 1, "z": 0.5}]}
    assert hist[2]["points"] == [] and hist[2]["older"]


def test_funding_partial_rows_go_out_before_slow_venue(monkeypatch):
    """FV-20: медленная биржа не держит таблицу фандинга пустой — уже полученные ставки уходят, пока опрос идёт."""
    from arbdesk import market

    monkeypatch.setattr(hub, "FUNDING_PART_SEC", 0.01)
    monkeypatch.setattr(market, "funding", {})
    monkeypatch.setattr(hub, "build_funding", lambda: [dict(r) for r in market.funding.values()])
    sent: list[int] = []

    async def send_funding(rows):
        sent.append(len(rows))

    async def poll():
        market.funding["fast"] = {"rate": 0.01}
        await asyncio.sleep(0.1)  # медленная биржа
        market.funding["slow"] = {"rate": 0.02}

    monkeypatch.setattr(hub, "send_funding", send_funding)
    monkeypatch.setattr(hub, "poll_funding", poll)
    asyncio.run(hub._poll_funding_partial())
    assert sent == [1]  # одна частичная отправка до конца опроса; полную шлёт цикл


def test_pong_on_closed_socket_is_one_line(capsys, caplog):
    """ccxt шлёт pong задачей без обработчика: обрыв сокета — одна строка в лог, без трассировки; прочее — как обычно."""
    async def pong():
        raise ConnectionResetError("Cannot write to closing transport")

    async def other():
        raise ValueError("boom")

    async def run():
        loop = asyncio.get_running_loop()
        for fn in (pong, other):
            t = asyncio.create_task(fn())
            await asyncio.sleep(0)
            exc = t.exception()
            hub._loop_errors(loop, {"message": "Task exception was never retrieved", "exception": exc, "future": t})

    asyncio.run(run())
    err = capsys.readouterr()
    assert err.out.strip() == "ws pong on closed socket: Cannot write to closing transport"
    logged = caplog.text  # прочее — в стандартный обработчик asyncio (лог с трассировкой)
    assert "ValueError: boom" in logged and "ConnectionResetError" not in logged
