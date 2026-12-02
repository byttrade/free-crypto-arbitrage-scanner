"""OKX 54092 («Action required…»): пользователю — что сделать в интерфейсе OKX, а не сырой ответ биржи."""
import asyncio

import pytest

from arbdesk import cond, trade

RAW = 'okx {"code":"1","data":[{"sCode":"54092","sMsg":"Action required: Please go to the TradFi Perpetuals or Spot trading page"}]}'


def test_hint_replaces_raw_54092():
    t = trade.exchange_hint(RAW)
    assert "OKX" in t and "54092" in t and "Action required" not in t and "{" not in t
    assert trade.exchange_hint("okx: недостаточно средств") == "okx: недостаточно средств"


def test_ack_paths_use_hint(monkeypatch):
    got = []

    class S:
        async def send(self, m):
            got.append(m)

    async def bc(m):
        got.append(m)
    import arbdesk.hub as hub
    monkeypatch.setattr(hub, "broadcast", bc)
    asyncio.run(trade._ack(S(), False, RAW))
    asyncio.run(cond._broadcast(RAW, False))
    assert all("Action required" not in m["text"] for m in got) and len(got) == 2


def test_e2e_okx_54092_is_skip(capsys):
    import importlib.util, pathlib
    path = pathlib.Path(__file__).parent / "e2e_demo" / "run.py"
    if not path.exists():
        pytest.skip("e2e-стенд demo — не в публичной сборке")
    spec = importlib.util.spec_from_file_location("e2e_run", path)
    run = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run)
    r = run.Run.__new__(run.Run)
    r.log = []
    assert r.okx_54092("okx", trade.OKX_54092) and r.log[-1][2] is True
    assert "SKIP [okx] OCO — OKX demo: требуется действие владельца в интерфейсе (54092)" in capsys.readouterr().out
    assert not r.okx_54092("bybit", "54092") and not r.okx_54092("okx", "другая ошибка")
