"""T1: торговля как на бирже — объём в монете, reduce-only, TP/SL при входе, плечо и режим маржи, снять все свои,
история ордеров, сделки, активы (только чтение, без подтверждения live)."""
import asyncio
import time
from types import SimpleNamespace as NS

from test_guards import _close_setup

SYM = "X/USDT:USDT"


def test_place_size_reduce_only_and_tpsl(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "price": 100, "size": 0.5,
                                    "reduceOnly": True, "tp": 120, "sl": 90}))
    assert sent[-1][1] == {"size": 0.5, "price": 100.0, "type": "limit", "post_only": False, "reduce_only": True,
                           "take_profit": 120.0, "stop_loss": 90.0, "ws": False} and acks[-1][0]
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "price": 100, "size": 1, "notional": 5}))
    assert acks[-1] == (False, "укажите объём в монете или в USDT, не оба") and len(sent) == 1


def test_spot_has_no_reduce_only_or_tpsl(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    s.kind = "spot"
    monkeypatch.setitem(trade._sessions, ("k", "spot"), s)
    spot = {**base, "kind": "spot", "symbol": "X/USDT"}
    asyncio.run(trade.handle(None, {**spot, "type": "place", "side": "buy", "orderType": "market", "notional": 20,
                                    "tp": 120}))
    assert acks[-1] == (False, "TP/SL и reduce-only — только на фьючерсах") and not sent
    asyncio.run(trade.handle(None, {**spot, "type": "place", "side": "sell", "orderType": "market", "size": 2}))
    assert sent[-1][1] == {"size": 2.0, "type": "market"}


def test_leverage_and_margin_mode(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    calls = []
    ex = trade._sessions[("k", "perp")].ex

    async def set_margin_mode(symbol, mode, leverage=None):
        calls.append(("mode", symbol, mode, leverage))

    async def set_leverage(symbol, lev):
        calls.append(("lev", symbol, lev))
        return 10.0
    ex.set_margin_mode, ex.set_leverage = set_margin_mode, set_leverage
    asyncio.run(trade.handle(None, {**base, "type": "leverage", "leverage": 20, "marginMode": "isolated"}))
    assert calls == [("mode", SYM, "isolated", 20.0), ("lev", SYM, 20.0)]
    assert acks[-1] == (True, "плечо 10x (биржа ограничила до 10x) · isolated")
    asyncio.run(trade.handle(None, {**base, "type": "leverage", "leverage": 0}))
    assert acks[-1][0] is False and len(calls) == 2


def test_cancel_all_account_orders_by_symbol_or_all_on_this_market(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    mine = [NS(id="1", symbol=SYM, side="buy", price=1), NS(id="2", symbol=SYM, side="sell", price=2),
            NS(id="3", symbol="Y/USDT:USDT", side="buy", price=3), NS(id="4", symbol="Y/USDT", side="buy", price=3)]
    s.orders = NS(open_orders=mine)
    got = []

    async def cancel_all(symbol=None, order_ids=None, **k):
        assert not k  # по id видимых ордеров, без all_orders
        got.append((symbol, list(order_ids)))
        return NS(failed=[])
    s.ex.cancel_all = cancel_all
    asyncio.run(trade.handle(None, {**base, "type": "cancel_all"}))
    assert got == [(SYM, ["1", "2"])] and acks[-1] == (True, "снято ордеров: 2")
    got.clear()
    asyncio.run(trade.handle(None, {**base, "type": "cancel_all", "symbol": ""}))
    assert sorted(got) == [(SYM, ["1", "2"]), ("Y/USDT:USDT", ["3"])]


def test_account_read_before_session_is_quiet(monkeypatch):
    """FV-13: чтение счёта до сессии ключа — ответ панели с ошибкой, не order_ack (красный тост на старте)."""
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    out = []

    class Sock:
        async def send(self, m):
            out.append(m)
    asyncio.run(trade.handle(Sock(), {**base, "keyId": "nokey", "type": "account", "what": "assets"}))
    assert not acks and out == [{"type": "account", "what": "assets", "keyId": "nokey", "venue": base["venue"], "kind": "perp",
                                 "symbol": SYM, "error": "ключ ещё подключается или закрыт"}]
    asyncio.run(trade.handle(None, {**base, "keyId": "nokey", "type": "place", "side": "buy", "price": 1, "size": 1}))
    assert acks[-1] == (False, "ключ ещё подключается или закрыт")  # нажатое действие — с тостом, как было


def test_account_queries_are_read_only_and_live_ok(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    s.demo = False  # чтение — без подтверждения live
    out = []

    class Sock:
        async def send(self, m):
            out.append(m)

    async def closed_orders(symbol, since=None, limit=None):
        return [NS(id="9", symbol=symbol, side="sell", type="limit", status="closed", price=101.0, average=101.5,
                   size=1.0, filled=1.0, reduce_only=True, timestamp=5, fee=0.1, fee_currency="USDT")]

    async def my_trades(symbol, since=None, limit=None):
        return [NS(id="t", order_id="9", symbol=symbol, side="sell", price=101.5, size=1.0, fee=0.1,
                   fee_currency="USDT", maker=False, timestamp=6)]

    async def balance():
        return NS(items={"USDT": NS(currency="USDT", free=90.0, used=10.0, total=100.0),
                         "DUST": NS(currency="DUST", free=0.0, used=0.0, total=0.0)})
    s.ex.closed_orders, s.ex.my_trades, s.ex.balance = closed_orders, my_trades, balance
    sock = Sock()
    asyncio.run(trade.handle(sock, {**base, "type": "account", "what": "history"}))
    assert out[-1]["rows"][0] == {"id": "9", "symbol": SYM, "side": "sell", "type": "limit", "status": "closed",
                                  "price": 101.0, "average": 101.5, "size": 1.0, "filled": 1.0, "reduceOnly": True,
                                  "ts": 5, "fee": 0.1, "feeCur": "USDT", "reason": ""}
    assert out[-1]["what"] == "history" and out[-1]["keyId"] == "k"
    asyncio.run(trade.handle(sock, {**base, "type": "account", "what": "trades"}))
    assert out[-1]["rows"][0]["orderId"] == "9" and out[-1]["rows"][0]["maker"] is False
    asyncio.run(trade.handle(sock, {**base, "type": "account", "what": "assets"}))
    assert out[-1]["rows"] == [{"coin": "USDT", "free": 90.0, "used": 10.0, "total": 100.0}]
    asyncio.run(trade.handle(sock, {**base, "type": "account", "what": "history", "symbol": ""}))
    assert out[-1]["error"] == "выберите символ" and not sent


def test_spot_market_by_usdt_goes_as_coin_size(monkeypatch):
    """Binance spot: market buy by quote amount bytx sends with an extra parameter (-1104) — the core converts the
    amount into coins at the best opposite price; the limit and the futures are unchanged."""
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    s.kind = "spot"
    monkeypatch.setitem(trade._sessions, ("k", "spot"), s)

    async def ticker(symbol):
        return NS(bid=9.9, ask=10.0, last=9.95)
    s.ex.ticker = ticker
    spot = {**base, "kind": "spot", "symbol": "LINK/USDT"}
    asyncio.run(trade.handle(None, {**spot, "type": "place", "side": "buy", "orderType": "market", "notional": 25}))
    assert sent[-1][1] == {"size": 2.5, "type": "market"} and acks[-1][0]
    asyncio.run(trade.handle(None, {**spot, "type": "place", "side": "sell", "orderType": "market", "notional": 99}))
    assert sent[-1][1] == {"size": 10.0, "type": "market"}


def test_lever_read_failure_is_not_an_error(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    out = []

    class Sock:
        async def send(self, m):
            out.append(m)

    async def leverage(symbol):
        raise RuntimeError('gate {"label":"POSITION_NOT_FOUND"}')
    s.ex.leverage, s.ex.margin_mode_of = leverage, lambda symbol: "cross"
    asyncio.run(trade.handle(Sock(), {**base, "type": "account", "what": "lever"}))
    assert out[-1]["leverage"] is None and out[-1]["marginMode"] == "cross" and "error" not in out[-1]


def test_full_close_drops_position_tpsl(monkeypatch):
    """Binance (demo) не снимает TP/SL позиции после закрытия по рынку: оставшийся стоп закрыл бы следующую позицию."""
    import asyncio
    pos = NS(size=2.0, side="long", contracts=None)
    trade, sent, acks, base = _close_setup(monkeypatch, pos)
    monkeypatch.setattr(trade, "SETTLE_SEC", 0)
    s = trade._sessions[("k", "perp")]
    dropped = []

    async def cancel_all(symbol, order_ids=None):
        dropped.append((symbol, sorted(order_ids)))

    async def tp_sl_orders(symbol, side=None):
        assert side == "long"
        return [NS(id="mine", client_id=s.ex.client_id_prefix + "abc", state="open"),
                NS(id="done", client_id=s.ex.client_id_prefix + "def", state="triggered"),
                NS(id="foreign", client_id="otherbot123", state="open")]  # чужой стоп общего demo-счёта
    s.ex.cancel_all, s.ex.tp_sl_orders, s.ex.client_id_prefix = cancel_all, tp_sl_orders, "7e4d"

    async def run(msg, gone):
        await trade.handle(None, msg)
        pos.size = 0 if gone else pos.size
        await asyncio.sleep(0.05)

    asyncio.run(run({**base, "type": "close", "fraction": 0.5}, False))
    assert not dropped                                   # часть позиции осталась — защита нужна
    asyncio.run(run({**base, "type": "close", "fraction": 1}, False))
    assert not dropped                                   # закрытие не дошло до конца — не снимаем
    asyncio.run(run({**base, "type": "close", "fraction": 1}, True))
    assert dropped == [("X/USDT:USDT", ["mine"])]                # только свой открытый TP/SL


def test_failed_tpsl_read_is_retried_later(monkeypatch):
    """BingX под лимитом частоты: TP/SL не прочитались — повтор при следующем обновлении позиции, не раньше паузы."""
    from arbdesk import trade
    calls = []

    class Ex:
        async def tp_sl_orders(self, symbol):
            calls.append(symbol)
            if len(calls) == 1:
                raise RuntimeError("100410 frequency limit")
            return [NS(state="open", position_side="long", kind="take_profit", take_profit=10.0, id="t")]
    s = trade.Session({"id": "k", "venue": "bingx", "demo": True}, "perp", Ex(), None, None)
    monkeypatch.setattr(trade, "push_positions", lambda *a: asyncio.sleep(0))
    pos = NS(symbol=SYM, size=1.0)
    now = [100.0]
    monkeypatch.setattr(trade, "_now", lambda: now[0])

    async def tick():
        trade._on_position(s, pos)
        await asyncio.sleep(0.01)

    async def run():
        await tick()           # первое чтение — ошибка
        await tick()           # пауза не прошла — не спрашиваем
        now[0] += trade.TPSL_RETRY_SEC
        await tick()           # повтор
    monkeypatch.setattr(trade, "_soon", lambda *a: None)
    asyncio.run(run())
    assert calls == [SYM, SYM] and s.tpsl[(SYM, "long")]["tp"] == 10.0


def test_session_exchange_gets_own_client_id_tag(monkeypatch):
    """Без тега ArbDesk bytx ставит общий «bx-…»: свои TP/SL не отличить от чужих, после закрытия ничего не снимается."""
    import asyncio
    from bytx.order_params import check_client_id_prefix, owns
    from arbdesk import trade
    made = {}

    class Ex:
        async def connect(self):
            raise RuntimeError("stop")  # дальше подключения не нужно

    def fake(venue, **kw):
        made[(venue, kw["market"])] = kw.get("client_id_prefix")
        return Ex()
    monkeypatch.setattr(trade, "create_exchange", fake)
    monkeypatch.setattr(trade, "_status", {})  # статус сессий — модульный, не оставляем другим тестам
    monkeypatch.setattr(trade.vault, "auth", lambda *a: {})
    monkeypatch.setattr(trade, "proxy_for", lambda v: None)
    for venue in ("binance", "bybit", "okx", "bitget", "gate", "bingx", "hyperliquid", "htx"):
        for kind in ("perp", "spot"):
            asyncio.run(trade._start({"id": "k", "venue": venue, "demo": True}, kind))
    for (venue, market), tag in made.items():
        assert tag and check_client_id_prefix(venue, tag, market) is not None
        if venue != "htx" or market == "spot":  # HTX USDT-M: client_id целое со своим кодированием тега
            cid = ("0x" if venue == "hyperliquid" else "") + tag + "0123abcd"  # cloid HL — hex с 0x
            assert owns(cid, tag, venue) and not owns("bx-0123abcd", tag, venue)


def test_position_shows_own_tpsl_over_foreign():
    """Общий demo-счёт: у LINK long висят чужие TP/SL — у позиции показываем свои (по тегу), чужие не подменяют."""
    from arbdesk import trade

    class Ex:
        client_id_prefix = "ad"

        async def tp_sl_orders(self, symbol):
            row = lambda i, cid, tp: NS(state="open", position_side="long", kind="take_profit", take_profit=tp, id=i, client_id=cid)
            return [row("a", "bx-1", 9.7), row("m", "ad01", 9.6), row("b", "bx-2", 11.4)]
    s = trade.Session({"id": "k", "venue": "binance", "demo": True}, "perp", Ex(), None, None)
    asyncio.run(trade._load_tpsl(s, SYM))
    assert s.tpsl[(SYM, "long")] == {"tp": 9.6, "tpId": "m"}


def test_tpsl_reads_are_spaced(monkeypatch):
    """Общий demo-счёт BingX: десятки чужих позиций — чтения TP/SL по символам пачкой ловят 100410 на минуты.
    Чтения сессии идут по одному с паузой."""
    import time as _t
    from arbdesk import trade
    monkeypatch.setattr(trade, "TPSL_GAP_SEC", 0.05)
    at, busy = [], []

    class Ex:
        async def tp_sl_orders(self, symbol):
            busy.append(1)
            assert len(busy) == 1  # не параллельно
            at.append(_t.monotonic())
            await asyncio.sleep(0.01)
            busy.pop()
            return []
    s = trade.Session({"id": "k", "venue": "bingx", "demo": True}, "perp", Ex(), None, None)

    async def run():
        await asyncio.gather(*(trade._load_tpsl(s, f"S{i}/USDT:USDT") for i in range(4)))
    asyncio.run(run())
    assert len(at) == 4 and min(b - a for a, b in zip(at, at[1:])) >= 0.045


def test_too_small_entry_names_exchange_minimum(monkeypatch):
    from bytx import errors
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    ex = trade._sessions[("k", "perp")].ex

    async def small(*a, **k):
        raise errors.OrderTooSmall("below the minimum")

    async def market(symbol):
        return NS(base="X", contract_size=0.1, min_amount=10, min_cost=5)
    ex.ws_place_order, ex.market = small, market
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "price": 100, "size": 0.5}))
    assert acks[-1] == (False, "объём меньше минимума биржи: от 1 X, от 5 USDT")  # 10 контрактов × 0.1

    async def no_market(symbol):
        raise RuntimeError("down")
    ex.market = no_market
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "price": 100, "size": 0.5}))
    assert acks[-1] == (False, "объём меньше минимума биржи")


def test_position_row_has_margin_and_roe():
    import dataclasses

    from bytx.types import Position
    from arbdesk import trade
    s = trade.Session({"id": "k", "venue": "binance", "demo": True}, "perp", NS(), None, None)
    p = Position(symbol=SYM, side="long", size=2, contracts=2, entry_price=10, mark_price=11, liquidation_price=6,
                 leverage=5, margin_mode="cross", unrealized_pnl=2, realized_pnl=0, notional=22, margin=4, timestamp=None)
    r = trade._pos_row(s, p)
    assert r["margin"] == 4 and r["roe"] == 50 and r["marginMode"] == "cross"
    # demo 30.11: Bitget без ликвидации отдаёт -312.28, Gate — 0; в строке — «нет цены», не цифра
    for bad in (-312.28, 0):
        assert trade._pos_row(s, dataclasses.replace(p, liquidation_price=bad))["liq"] is None


def test_lever_answer_carries_market_spec(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    out = []

    class Sock:
        async def send(self, m):
            out.append(m)

    async def leverage(symbol):
        return 10

    async def market(symbol):
        return NS(base="X", contract_size=0.1, min_amount=10, min_cost=5, amount_step=1, price_step=0.01,
                  max_leverage=50, taker_fee=0.0005, maker_fee=0.0002)

    async def mmr(symbol, **k):
        return 0.005

    async def hedge(symbol=None, **k):
        return False
    s.ex.leverage, s.ex.margin_mode_of, s.ex.market = leverage, (lambda symbol: "isolated"), market
    s.ex.maintenance_margin_rate, s.ex.is_hedge_mode = mmr, hedge

    async def server_time():
        return time.time() * 1000 + 50  # часы биржи на 50 мс впереди
    s.ex.server_time, s.ex.latency_ms = server_time, 42.4
    asyncio.run(trade.handle(Sock(), {**base, "type": "account", "what": "lever"}))
    m = out[-1]
    clock = {k: m["spec"].pop(k) for k in ("ping", "clockMs")}  # шапка стакана (этап 3)
    assert clock["ping"] == 42 and abs(clock["clockMs"] - 50) <= 5
    assert m["leverage"] == 10 and m["spec"] == {"taker": 0.0005, "maker": 0.0002, "maxLeverage": 50, "mmr": 0.005,
                                                  "minCoin": 1.0, "minCost": 5, "sizeStep": 0.1, "priceStep": 0.01,
                                                  "hedge": False, "trigger": "mark",
                                                  "cond": {"stop_entry": {"how": "client", "triggers": ["last", "mark"]},
                                                           "trailing": {"how": "client", "triggers": ["last", "mark"]},
                                                           "oco": {"how": "none"}}}

    async def down(*a, **k):
        raise RuntimeError("no")
    s.ex.market = s.ex.maintenance_margin_rate = s.ex.is_hedge_mode = s.ex.server_time = down
    asyncio.run(trade.handle(Sock(), {**base, "type": "account", "what": "lever"}))
    sp = out[-1]["spec"]
    assert sp["taker"] > 0 and sp["mmr"] is None and sp["hedge"] is None and "error" not in out[-1]  # чего нет — None
    assert sp["clockMs"] is None and sp["ping"] == 42


def test_place_time_in_force(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "price": 100, "size": 1, "tif": "IOC"}))
    assert sent[-1][1]["time_in_force"] == "IOC"
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "price": 100, "size": 1, "tif": "XYZ"}))
    assert acks[-1] == (False, "срок ордера: GTC, IOC или FOK") and len(sent) == 1
    asyncio.run(trade.handle(None, {**base, "type": "place", "side": "buy", "orderType": "market", "size": 1, "tif": "FOK"}))
    assert "time_in_force" not in sent[-1][1]  # рынок исполняется сразу — срок не нужен


def test_trade_session_status_is_broadcast(monkeypatch):
    """Статус торговой сессии по ключу и рынку: подключается → ошибка (с причиной) / работает / переподключается."""
    from arbdesk import hub, trade
    got = []

    async def bc(m):
        got.append(m)
    monkeypatch.setattr(hub, "broadcast", bc)
    monkeypatch.setattr(trade, "_status", {})

    class Ex:
        async def connect(self):
            raise RuntimeError("invalid api key")
    monkeypatch.setattr(trade, "create_exchange", lambda venue, **kw: Ex())
    monkeypatch.setattr(trade.vault, "auth", lambda *a: {})
    monkeypatch.setattr(trade, "proxy_for", lambda v: None)
    asyncio.run(trade._start({"id": "k", "venue": "binance", "demo": True}, "perp"))
    states = [r["state"] for m in got if m["type"] == "trade_status" for r in m["rows"]]
    assert states == ["connecting", "error"] and "invalid api key" in got[-1]["rows"][0]["text"]
    assert got[-1]["rows"][0] | {"text": ""} == {"keyId": "k", "venue": "binance", "kind": "perp", "demo": True,
                                                  "state": "error", "text": ""}
    assert any(m["type"] == "trade_status" for m in trade.snapshot())  # новой вкладке — сразу
    trade._on_stream_state(("k", "perp"), NS(kind="orders", state="reconnecting", error=None))
    trade._on_stream_state(("k", "perp"), NS(kind="ticker", state="reconnecting", error=None))  # не торговый поток
    assert trade._status[("k", "perp")]["state"] == "reconnecting"
    trade._on_stream_state(("k", "perp"), NS(kind="positions", state="connected", error=None))
    assert trade._status[("k", "perp")]["state"] == "ok"
    trade._drop_status(("k", "perp"))
    assert ("k", "perp") not in trade._status


def test_position_mode_switch(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    calls = []

    async def setpm(hedge, symbol=None):
        calls.append((hedge, symbol))
    s.ex.set_position_mode = setpm
    asyncio.run(trade.handle(None, {**base, "type": "position_mode", "hedge": True}))
    assert calls == [(True, SYM)] and acks[-1] == (True, "режим позиции: hedge")
    asyncio.run(trade.handle(None, {**base, "type": "position_mode", "hedge": "yes"}))
    assert acks[-1] == (False, "режим позиции: hedge или one-way") and len(calls) == 1
    s.kind = "spot"
    asyncio.run(trade.handle(None, {**base, "type": "position_mode", "hedge": False}))
    assert acks[-1] == (False, "режим позиции — только на фьючерсах")


def test_account_funding(monkeypatch):
    trade, sent, acks, base = _close_setup(monkeypatch, NS(size=0, side=None, contracts=None))
    s = trade._sessions[("k", "perp")]
    out, asked = [], []

    class Sock:
        async def send(self, m):
            out.append(m)

    async def funding_paid(symbol, since, until=None):
        asked.append((symbol, since))
        it = lambda ts, a: NS(ts=ts, amount=a, currency="USDT", side="long")  # noqa: E731
        return NS(items=[it(1, -0.5), it(2, 0.2)], total=-0.3, complete=False, issues=["нет страницы 2"])
    s.ex.funding_paid = funding_paid
    monkeypatch.setattr(trade.time, "time", lambda: 40 * 86400)
    asyncio.run(trade.handle(Sock(), {**base, "type": "account", "what": "funding"}))
    m = out[-1]
    assert asked == [(SYM, 10 * 86400 * 1000)]  # 30 дней по умолчанию
    assert [r["ts"] for r in m["rows"]] == [2, 1] and m["total"] == -0.3 and m["complete"] is False and m["issues"]
    s.kind = "spot"
    asyncio.run(trade.handle(Sock(), {**base, "type": "account", "what": "funding"}))
    assert out[-1]["error"] == "фандинг — только на фьючерсах"


def test_history_cancel_reason_from_exchange_fields():
    from types import SimpleNamespace as NS

    from arbdesk.trade import _hist_row

    def o(status, info):
        return NS(id="1", symbol="X/USDT:USDT", side="buy", type="limit", status=status, price=1.0, average=None, size=1.0,
                  filled=0.0, reduce_only=False, timestamp=1, fee=None, fee_currency=None, raw={"info": info})
    assert _hist_row(o("canceled", {"cancelType": "CancelByReduceOnly", "rejectReason": "EC_NoError"}))["reason"] == "CancelByReduceOnly"
    assert _hist_row(o("canceled", {"cancelSourceReason": "Order canceled by user"}))["reason"] == "Order canceled by user"
    assert _hist_row(o("canceled", {"finish_as": "reduce_only"}))["reason"] == "reduce_only"
    assert _hist_row(o("canceled", {"cancelType": "UNKNOWN", "status": "CANCELED"}))["reason"] == ""  # Binance-подобное — пусто
    assert _hist_row(o("closed", {"finish_as": "filled"}))["reason"] == ""


def test_incomplete_reply_does_not_hide_own_order():
    """Суточный прогон, Bybit demo: ответ на правку — без цены, стороны и статуса. Если событие WS с новой ценой пришло
    раньше ответа, ответ затирал полную запись трекера → строка без цены скрывалась из списка, ордер нельзя было снять."""
    from bytx.trackers import OrderTracker
    from bytx.types import Order

    from arbdesk import trade

    def order(**kw):
        base = dict(id="9b", client_id="ad1", symbol=SYM, side="buy", type="limit", status="open", price=0.04611,
                    average=None, size=429.0, filled=0.0, remaining=429.0, reduce_only=False, post_only=False,
                    time_in_force="GTC", trigger_price=None, fee=None, fee_currency=None, timestamp=1)
        return Order(**(base | kw))

    tracker = OrderTracker(NS(name="bybit"), None)
    s = NS(orders=tracker, kind="perp", key_id="k", venue="bybit", demo=True)
    tracker.track(order())  # событие WS: правка уже применена
    trade._remember(s, order(symbol="", side=None, type="", status=None, price=None, size=None, filled=None,
                             remaining=None, client_id=None, timestamp=None))  # ответ правки через REST (в переподключение)
    rows = trade._orders_msg(s)["rows"]
    assert [(r["id"], r["price"], r["side"], r["status"]) for r in rows] == [("9b", 0.04611, "buy", "open")]
    trade._remember(s, order(status="canceled", side=None, price=None))  # снятие: терминальный статус проходит
    assert trade._orders_msg(s)["rows"] == []


def test_session_reconnects_after_network_failure_at_start(monkeypatch):
    """demo 30.11: спот Binance demo не ответил на exchangeInfo при запуске — сессия оставалась «ошибкой» до
    переоткрытия ключей. Сетевой сбой — повтор с паузой; «биржа не умеет» (BingX demo spot) — без повтора."""
    import ccxt
    from bytx import errors
    from arbdesk import trade
    calls = []

    class Ex:
        def __init__(self, exc):
            self.exc = exc

        async def connect(self):
            raise self.exc

    plan = {"binance": [ccxt.RequestTimeout("binance GET exchangeInfo"), RuntimeError("stop")],
            "bingx": [errors.NotSupported("demo/testnet is not available for bingx spot")]}

    def fake(venue, **kw):
        calls.append((venue, kw["market"]))
        return Ex(plan[venue].pop(0) if len(plan[venue]) > 1 else plan[venue][0])
    rows = [{"id": "kb", "venue": "binance", "demo": True}, {"id": "kx", "venue": "bingx", "demo": True}]
    monkeypatch.setattr(trade, "create_exchange", fake)
    monkeypatch.setattr(trade, "_status", {})
    monkeypatch.setattr(trade, "_fails", {})
    monkeypatch.setattr(trade, "RETRY_SEC", (0.01,))
    monkeypatch.setattr(trade.vault, "auth", lambda *a: {})
    monkeypatch.setattr(trade.vault, "opened", lambda: rows)
    monkeypatch.setattr(trade, "proxy_for", lambda v: None)
    monkeypatch.setattr(trade, "_sessions", {})

    async def run():
        for r in rows:
            await trade._start(r, "spot")
        await asyncio.sleep(0.2)
    asyncio.run(run())
    # binance spot: таймаут → повтор через паузу только своей сессии; bingx: повтора не просит
    assert calls.count(("binance", "spot")) == 2
    assert set(trade._fails) == {("kb", "spot")}


def test_network_outage_keeps_one_retry_chain_per_session(monkeypatch):
    """Ревью H1: каждая неудача звала sync() по всем сессиям — цепочки повторов удваивались каждый раунд
    (62 → 392 → 1456 попыток). Сеть лежит: на (ключ, рынок) — одна попытка за раунд; shutdown гасит повторы."""
    import ccxt
    from arbdesk import trade
    calls = []

    class Ex:
        async def connect(self):
            raise ccxt.NetworkError("down")

    def fake(venue, **kw):
        calls.append(kw["market"])
        return Ex()
    rows = [{"id": "kb", "venue": "binance", "demo": True}]
    monkeypatch.setattr(trade, "create_exchange", fake)
    monkeypatch.setattr(trade, "_status", {})
    monkeypatch.setattr(trade, "_fails", {})
    monkeypatch.setattr(trade, "_retry", {})
    monkeypatch.setattr(trade, "RETRY_SEC", (0.02,))
    monkeypatch.setattr(trade.vault, "auth", lambda *a: {})
    monkeypatch.setattr(trade.vault, "opened", lambda: rows)
    monkeypatch.setattr(trade, "proxy_for", lambda v: None)
    monkeypatch.setattr(trade, "_sessions", {})

    async def run():
        await trade.sync()
        await asyncio.sleep(0.25)  # ~12 раундов
        n = len(calls)
        await trade.shutdown()
        await asyncio.sleep(0.1)
        return n
    n = asyncio.run(run())
    assert 4 <= n <= 30, n  # линейно: ≈2 сессии × раунды, без удвоения
    assert len(calls) == n  # после shutdown повторов нет



def test_slow_venue_does_not_hold_up_other_keys(monkeypatch):
    """demo 30.11: спот Binance demo висел на exchangeInfo (таймаут 20 с) — ключи подключались по очереди, и окно
    полминуты отвечало «ключ ещё подключается» по всем биржам. Сессии поднимаются параллельно."""
    from arbdesk import trade
    started, release = [], asyncio.Event()

    async def fake_start(row, kind):
        if row["venue"] == "binance":
            await release.wait()
        started.append((row["venue"], kind))
    rows = [{"id": "kb", "venue": "binance", "demo": True}, {"id": "ky", "venue": "bybit", "demo": True}]
    monkeypatch.setattr(trade, "_start", fake_start)
    monkeypatch.setattr(trade, "_sessions", {})
    monkeypatch.setattr(trade, "_status", {})
    monkeypatch.setattr(trade.vault, "opened", lambda: rows)

    async def go():
        task = asyncio.create_task(trade.sync())
        await asyncio.sleep(0.05)
        early = list(started)
        release.set()
        await task
        return early
    assert sorted(asyncio.run(go())) == [("bybit", "perp"), ("bybit", "spot")]
    assert len(started) == 4


def test_session_start_does_not_wait_for_tpsl_reads(monkeypatch):
    """Ревью M8: TP/SL ~100 позиций читались по одному с паузой под общим локом — ключ «подключался» минуты."""
    from arbdesk import hub, trade
    read, done = [], asyncio.Event()

    async def bc(m):
        pass
    monkeypatch.setattr(hub, "broadcast", bc)
    monkeypatch.setattr(trade, "_status", {})
    monkeypatch.setattr(trade, "_sessions", {})
    monkeypatch.setattr(trade, "TPSL_GAP_SEC", 0.05)

    class Tr:
        def __init__(self, rows=()):
            self.positions, self.open_orders = list(rows), []

        def on_update(self, cb):
            pass

        async def start(self):
            pass

    class Ex:
        stream = NS(on_state=lambda cb: None)
        client_id_prefix = "ad"

        async def connect(self):
            pass

        def order_tracker(self):
            return Tr()

        def position_tracker(self):
            return Tr([NS(symbol=f"S{i}/USDT:USDT", size=1.0, side="long") for i in range(20)])

        async def tp_sl_orders(self, symbol):
            read.append(symbol)
            if len(read) == 20:
                done.set()
            return []
    monkeypatch.setattr(trade, "create_exchange", lambda venue, **kw: Ex())
    monkeypatch.setattr(trade.vault, "auth", lambda *a: {})
    monkeypatch.setattr(trade, "proxy_for", lambda v: None)

    async def nop(*a):
        return None
    monkeypatch.setattr(trade, "push_orders", nop)
    monkeypatch.setattr(trade, "push_positions", nop)

    async def run():
        t0 = time.monotonic()
        await trade._start({"id": "k", "venue": "binance", "demo": True}, "perp")
        started = time.monotonic() - t0
        await asyncio.wait_for(done.wait(), 5)
        return started
    assert asyncio.run(run()) < 0.3 and trade._status[("k", "perp")]["state"] == "ok"
    assert len(read) == 20 == len(set(read))  # все прочитаны, по разу
