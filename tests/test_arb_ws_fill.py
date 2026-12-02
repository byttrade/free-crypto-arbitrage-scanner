"""P4: исход IOC-ноги — из приватного WS (трекер сессии); REST — только при тишине WS дольше порога."""
import asyncio
from types import SimpleNamespace as NS

from arbdesk import arb_exec


def _order(status="open", filled=None, fee_currency=None):
    return NS(id="o1", status=status, filled=filled, average=1.0, price=1.0, partial_info=False, fee=0.1,
              fee_currency=fee_currency)


class _Tracker:
    live = True

    def __init__(self, result=None):
        self.result, self.waits = result, []

    async def wait(self, order_id, timeout=None):
        self.waits.append((order_id, timeout))
        if self.result is None:
            await asyncio.sleep(timeout)
            raise asyncio.TimeoutError
        return self.result


class _Ex:
    def __init__(self):
        self.reads = 0

    async def order(self, symbol, order_id=None, client_id=None):
        self.reads += 1
        return _order("closed", 2.0, "X")


def _run(kind, tracker, monkeypatch):
    monkeypatch.setattr(arb_exec, "WS_QUIET_SEC", 0.05)
    monkeypatch.setattr(arb_exec.asyncio, "sleep", _fast_sleep)
    ex = _Ex()
    got = asyncio.run(arb_exec._final(NS(ex=ex, orders=tracker, kind=kind), "X/USDT", _order()))
    return got, ex.reads


_real_sleep = asyncio.sleep


async def _fast_sleep(sec, result=None):
    return await _real_sleep(min(sec, 0.05), result)


def test_ws_event_ends_wait_without_rest(monkeypatch):
    tr = _Tracker(_order("closed", 1.5))
    got, reads = _run("perp", tr, monkeypatch)
    assert got.filled == 1.5 and reads == 0 and tr.waits == [("o1", 0.05)]


def test_ws_silence_falls_back_to_rest(monkeypatch):
    got, reads = _run("perp", _Tracker(None), monkeypatch)
    assert got.filled == 2.0 and reads == 1


def test_spot_event_without_fee_currency_reads_rest(monkeypatch):
    got, reads = _run("spot", _Tracker(_order("closed", 1.5)), monkeypatch)   # Bybit spot WS: валюты комиссии нет
    assert got.filled == 2.0 and reads == 1
    got, reads = _run("spot", _Tracker(_order("closed", 1.5, "X")), monkeypatch)
    assert got.filled == 1.5 and reads == 0


def test_tracker_not_live_keeps_rest(monkeypatch):
    tr = _Tracker(_order("closed", 1.5))
    tr.live = False   # поток переподключается — событиям не верим
    got, reads = _run("perp", tr, monkeypatch)
    assert reads == 1 and tr.waits == []


def test_keep_warm_repeats_while_needed_and_survives_errors(monkeypatch):
    """P3: прогрев WS-ордеров держится, пока нужен (True); ошибка сети — повтор позже; False — больше не нужен."""
    from arbdesk import trade
    answers = [True, RuntimeError("net"), True, False]
    calls = []

    class Ex:
        async def warm_orders(self):
            calls.append(1)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
    monkeypatch.setattr(trade, "WARM_SEC", 0)
    asyncio.run(asyncio.wait_for(trade._keep_warm(Ex()), 1))
    assert len(calls) == 4 and not answers
