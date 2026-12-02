"""Условные ордера (arbdesk/cond.py): что умеет биржа — нативно, иначе на стороне ArbDesk; стоп-вход ArbDesk шлёт ордер
один раз и без повтора; исчезнувший нативный — «сработал → ордер X»; паника снимает только свои стоп-входы."""
import asyncio
from types import SimpleNamespace as NS

import pytest
from bytx import errors

from arbdesk import cond, integrity, risk, trade


class Ex:
    client_id_prefix = "ad"

    def __init__(self, native=(), triggers=("last", "mark")):
        self.native, self.triggers, self.calls = set(native), triggers, []
        self.px = [100.0]
        self.listed: list = []
        self.fail = None

    def supports(self, feature, trigger_by=None):
        return feature in self.native and (trigger_by is None or trigger_by in self.triggers)

    async def ticker(self, symbol):
        p = self.px.pop(0) if len(self.px) > 1 else self.px[0]
        return NS(last=p, mark=p)

    async def place_trigger_order(self, symbol, side, **k):
        self.calls.append(("trigger", symbol, side, k))
        return NS(id="t1", client_id="ad-1", raw={})

    async def trigger_orders(self, symbol, kinds=None):
        return [o for o in self.listed if symbol in (None, o.symbol) and (not kinds or o.kind in kinds)]  # None — все, как bytx

    async def trigger_order(self, symbol, oid):
        return NS(state="triggered", fill_order_id="f9")

    async def cancel_trigger_order(self, symbol, oid):
        self.calls.append(("cancel", symbol, oid))

    async def ws_place_order(self, symbol, side, **k):
        self.calls.append(("place", symbol, side, k))
        if self.fail:
            raise self.fail
        return NS(id="o7", symbol=symbol, side=side, raw={})

    async def place_oco(self, symbol, side, **k):
        self.calls.append(("oco", symbol, side, k))
        return NS(id="oco1", legs=[], client_id="ad-2")


def _native(oid, kind="stop_entry", cid="ad-x", symbol="X/USDT:USDT"):
    return NS(id=oid, kind=kind, symbol=symbol, side="buy", state="open", trigger_price=110.0, trigger_by="last", price=None,
              size=1.0, callback_pct=None, callback=None, activation_price=None, position_side=None, client_id=cid)


@pytest.fixture
def env(monkeypatch):
    for name in ("_runs", "_known", "_ocos", "_syms"):
        monkeypatch.setattr(cond, name, {})
    monkeypatch.setattr(cond, "_mine_gone", set())
    monkeypatch.setattr(cond, "POLL_SEC", 0)
    said = []

    async def bc(text, ok=True):
        said.append((ok, text))
    monkeypatch.setattr(cond, "_broadcast", bc)
    monkeypatch.setattr(integrity, "gate", lambda *a: asyncio.sleep(0, result=None))
    monkeypatch.setattr(integrity, "after_order", lambda *a: None)
    monkeypatch.setattr(risk, "limits", lambda *a: None)
    monkeypatch.setattr(trade, "_remember", lambda *a: None)

    async def nop(*a, **k):
        return None
    monkeypatch.setattr(trade, "push_orders", nop)
    monkeypatch.setattr(trade, "_reconcile", nop)
    return said


def _s(ex, kind="perp", positions=None):
    return NS(ex=ex, kind=kind, key_id="k", venue="bybit", positions=positions)


def test_caps_native_client_none():
    perp = cond.caps(_s(Ex(native={"stop_entry"}, triggers=("mark",))))
    assert perp["stop_entry"] == {"how": "native", "triggers": ["mark"]}
    assert perp["trailing"]["how"] == "client" and perp["oco"] == {"how": "none"}
    spot = cond.caps(_s(Ex(), kind="spot"))
    assert spot["trailing"] == {"how": "none"} and spot["oco"] == {"how": "none"}
    assert spot["stop_entry"] == {"how": "client", "triggers": ["last"]}


def test_native_stop_entry_and_trigger_not_offered(env):
    ex = Ex(native={"stop_entry"}, triggers=("last",))
    s = _s(ex)
    msg = {"cond": "stop_entry", "side": "buy", "trigger": 110, "notional": 20, "triggerBy": "mark"}
    out = asyncio.run(cond.place(None, s, "X/USDT:USDT", msg))
    assert out.startswith("!триггер mark") and not ex.calls
    out = asyncio.run(cond.place(None, s, "X/USDT:USDT", {**msg, "triggerBy": "last"}))
    assert not out.startswith("!")
    assert ex.calls == [("trigger", "X/USDT:USDT", "buy", {"trigger_price": 110.0, "trigger_by": "last", "price": None, "notional": 20.0})]


def test_client_stop_entry_fires_once_on_cross(env):
    ex = Ex()
    ex.px = [100.0, 105.0, 111.0]  # постановка, ещё не дошла, пересекла вверх

    async def go():
        out = await cond.place(None, _s(ex), "X/USDT:USDT", {"cond": "stop_entry", "side": "buy", "trigger": 110, "size": 2})
        assert "на стороне ArbDesk" in out
        run = next(iter(cond._runs.values()))
        await asyncio.wait_for(run.task, 2)
        return run
    run = asyncio.run(go())
    assert run.state == "done"
    assert [c for c in ex.calls if c[0] == "place"] == [("place", "X/USDT:USDT", "buy", {"size": 2.0, "type": "market"})]
    assert env[-1] == (True, "стоп-вход buy X/USDT:USDT @ 110: сработал → ордер o7")


def test_client_stop_entry_unknown_outcome_is_not_repeated(env):
    ex = Ex()
    ex.px = [100.0, 90.0]
    ex.fail = errors.UnknownOutcome("timeout")

    async def go():
        await cond.place(None, _s(ex), "X/USDT:USDT", {"cond": "stop_entry", "side": "sell", "trigger": 95, "notional": 20})
        await asyncio.wait_for(next(iter(cond._runs.values())).task, 2)
    asyncio.run(go())
    assert len([c for c in ex.calls if c[0] == "place"]) == 1
    assert env[-1][0] is False and "не повторяйте" in env[-1][1]


def test_trailing_needs_position_and_oco_spot_only(env):
    ex = Ex(native={"trailing", "oco"})
    pos = NS(get=lambda sym, side: None)
    out = asyncio.run(cond.place(None, _s(ex, positions=pos), "X/USDT:USDT", {"cond": "trailing", "positionSide": "long", "callbackPct": 1}))
    assert out == "!трейлинг ставится на открытую позицию — позиции нет"
    out = asyncio.run(cond.place(None, _s(ex), "X/USDT:USDT", {"cond": "oco", "side": "sell", "tp": 120, "stop": 90, "size": 1}))
    assert out.startswith("!OCO — только на споте") and not ex.calls
    out = asyncio.run(cond.place(None, _s(ex, kind="spot"), "X/USDT", {"cond": "oco", "side": "sell", "tp": 120, "stop": 90, "notional": 50}))
    assert out.startswith("OCO на бирже") and ex.calls[0][3]["size"] == 0.5  # сумма → монеты по цене 100


def test_vanished_native_reports_fill_and_resyncs_positions(env, monkeypatch):
    ex = Ex(native={"stop_entry"})
    ex.listed = [_native("t1")]
    s = _s(ex)
    synced = []

    async def rec(session):
        synced.append(session)
    # WS позиций у Gate demo не приходит: позицию от сработавшего стоп-входа берём сверкой по REST
    monkeypatch.setattr(trade, "_reconcile", rec)

    async def go():
        assert [r["id"] for r in await cond.rows(s, "X/USDT:USDT")] == ["t1"]
        ex.listed = []
        assert await cond.rows(s, "X/USDT:USDT") == []
        await asyncio.sleep(0.01)
    asyncio.run(go())
    assert env == [(True, "стоп-вход X/USDT:USDT сработал → ордер f9")]
    assert synced == [s]


def test_panic_drops_only_own_entries(env):
    ex = Ex(native={"stop_entry"})
    ex.listed = [_native("mine"), _native("theirs", cid="other-1")]
    s = _s(ex)

    async def go():
        await cond.rows(s, "X/USDT:USDT")
        assert cond.entry_count(s) == 1
        return await cond.drop_entries(s)
    assert asyncio.run(go()) == 1
    assert [c for c in ex.calls if c[0] == "cancel"] == [("cancel", "X/USDT:USDT", "mine")]


def test_oco_buy_passes_risk_check(env, monkeypatch):
    """Ревью M4: OCO-покупка на споте — открытие: дневной стоп её не пропускает; продажа — как раньше."""
    async def check(session, symbol, side, notional, reduce_only, now=None):
        return "дневной стоп" if side == "buy" else ""
    monkeypatch.setattr(risk, "check", check)
    ex = Ex(native={"oco"})
    out = asyncio.run(cond.place(None, _s(ex, kind="spot"), "X/USDT", {"cond": "oco", "side": "buy", "tp": 120, "stop": 90, "size": 1}))
    assert out == "!дневной стоп" and not [c for c in ex.calls if c[0] == "oco"]
    asyncio.run(cond.place(None, _s(ex, kind="spot"), "X/USDT", {"cond": "oco", "side": "sell", "tp": 120, "stop": 90, "size": 1}))
    assert [c[2] for c in ex.calls if c[0] == "oco"] == ["sell"]


def test_cancel_of_triggered_client_entry_does_not_cut_the_send(env):
    """Ревью L3: снятие в момент срабатывания прерывало отправку ордера посередине — исход неизвестен."""
    s = _s(Ex())
    run = cond.Run(s, "stop_entry", "X/USDT:USDT", "buy", trigger=110.0)
    run.state = "triggered"
    cond._runs[run.id] = run
    out = asyncio.run(cond.cancel(s, "X/USDT:USDT", {"orderId": run.id}))
    assert out.startswith("!") and run.id in cond._runs and run.state == "triggered"


def test_failed_native_cancel_is_not_marked_gone(env):
    """Ревью L4: снятие не прошло — id не помечается «снят нами», позднее срабатывание будет сообщено."""
    ex = Ex(native={"stop_entry"})

    async def boom(symbol, oid):
        raise RuntimeError("busy")
    ex.cancel_trigger_order = boom
    with pytest.raises(RuntimeError):
        asyncio.run(cond.cancel(_s(ex), "X/USDT:USDT", {"orderId": "n1"}))
    assert "n1" not in cond._mine_gone


def test_two_client_stop_entries_check_risk_under_the_key_lock(env, monkeypatch):
    """Ревью F-09: два клиентских стоп-входа ключа сработали разом — проверка риска и отправка под замком ключа (как M4),
    второй видит первый; рыночный вход учитывается в пределах до обновления позиции."""
    ex = Ex()
    placed, sent = [], []
    monkeypatch.setattr(risk, "limits", lambda *a: {"maxPos": 1})

    async def check(session, symbol, side, notional, reduce_only, now=None):
        why = "предел" if placed else ""  # экспозиция прочитана до ответа биржи на цену
        await asyncio.sleep(0.05)
        return why
    monkeypatch.setattr(risk, "check", check)
    monkeypatch.setattr(risk, "sent_market", lambda s, sym, side, n: sent.append((sym, side, n)))
    monkeypatch.setattr(trade, "_order_locks", {})
    orig = ex.ws_place_order

    async def place(*a, **k):
        placed.append(a)
        return await orig(*a, **k)
    ex.ws_place_order = place
    s = _s(ex)

    async def go():
        for _ in range(2):
            await cond.place(None, s, "X/USDT:USDT", {"cond": "stop_entry", "side": "buy", "trigger": 110, "notional": 20})
        ex.px = [111.0]  # обе поставлены — цена пересекает триггер
        await asyncio.wait([r.task for r in cond._runs.values()], timeout=2)
    asyncio.run(go())
    assert len(placed) == 1 and sent == [("X/USDT:USDT", "buy", 20.0)]
    assert any("предел" in text for ok, text in env if not ok)
