"""Индикаторы веб-панели: каталог и ряды из реестра ядра (тот же расчёт, что у окна), NaN → null, свои индикаторы
в отдельном процессе, команды hub studies / studies_catalog."""
import asyncio
import math

import numpy as np
import pytest

from arbdesk import chart_studies as cs
from arbdesk import hub
from arbdesk import studies as st
from arbdesk.series import Bars
from test_studies import R


@pytest.fixture(autouse=True)
def _no_user_leak():
    """Каталог сканирует папку своих индикаторов — убрать user:* из общего реестра, иначе ломаются чужие тесты."""
    yield
    for k in [k for k in st.STUDIES if k.startswith("user:")]:
        del st.STUDIES[k]


def _loader(calls):
    async def candles(venue, symbol, kind, tf, limit):
        calls.append(limit)
        return R[-limit:]
    return candles


def test_catalog_from_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    cat = cs.catalog()
    rows = {r["id"]: r for r in cat["rows"]}
    try:
        assert "vp" not in rows and len([k for k in rows if not k.startswith("user:")]) == len(st.STUDIES) - 1 - len(
            [k for k in st.STUDIES if k.startswith("user:")])
        assert rows["rsi"]["pane"] == "sub" and rows["rsi"]["levels"] == [30, 70] and rows["rsi"]["rng"] == (0, 100)
        if cs.ui:  # свои индикаторы — Pro; в публичной сборке папки нет
            assert rows["user:example_mid"]["pane"] == "main"  # пустая папка получила пример
            assert cat["folder"] == str(tmp_path / "indicators")
    finally:
        for k in [k for k in st.STUDIES if k.startswith("user:")]:
            del st.STUDIES[k]


def test_compute_matches_registry_and_cache(monkeypatch):
    cs._bars.clear()
    calls = []
    items = [{"id": "ema", "p": {"n": 21}}, {"id": "macd"}, {"id": "vp"}, {"id": "nope"}, {"id": "rsi", "p": {"n": 999}}]
    msg = {"venue": "x", "symbol": "BTC/USDT", "kind": "perp", "tf": "1m", "limit": 500, "items": items}
    res = asyncio.run(cs.compute(msg, _loader(calls)))
    b = Bars()
    b.set(R[-500:])
    ref = st.Calc([st.norm(x) for x in ({"id": "ema", "p": {"n": 21}}, {"id": "macd"}, {"id": "rsi", "p": {"n": 999}})])
    ref.full(b)
    assert res["t"] == [r["t"] for r in R[-500:]]
    assert [x["id"] for x in res["items"]] == ["ema", "macd", "rsi"]  # vp и неизвестный — мимо
    assert res["items"][2]["p"] == {"n": 200}  # параметры — в границах реестра
    for j, it in enumerate(res["items"]):
        for o in it["out"]:
            want = ref.get(f"{j}.{o['k']}")
            got = np.array([np.nan if x is None else x for x in o["v"]])
            assert np.allclose(got, want, equal_nan=True, rtol=0, atol=1e-12)
    assert res["items"][0]["out"][0]["v"][0] is None and res["items"][0]["pane"] == "main"
    assert res["items"][1]["pane"] == "sub" and res["items"][1]["lv"] == [0.0]
    asyncio.run(cs.compute(msg, _loader(calls)))
    assert calls == [500]  # второй запрос сразу — из кэша, без биржи


def test_user_indicator_in_process(tmp_path, monkeypatch):
    pytest.importorskip("arbdesk.userind")  # свои индикаторы — Pro
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "settings.json").write_text('{"robotsDev": true}')
    cs._bars.clear()
    cs._proc = None
    d = tmp_path / "indicators"
    d.mkdir()
    (d / "half.py").write_text("OUTPUTS = {'v': '#fff'}\nPARAMS = {'k': 2}\ndef compute(bars, k=2): return {'v': bars['c'] / k}\n")
    (d / "bad.py").write_text("def compute(bars): return {'v': [1]}\n")

    async def run():
        try:
            return await cs.compute({"symbol": "X", "limit": 100, "items": [{"id": "user:half", "p": {"k": 4}},
                                                                            {"id": "user:bad"}]}, _loader([]))
        finally:
            proc = cs._proc
            cs._kill()
            if proc:
                await proc.wait()

    try:
        res = asyncio.run(run())
    finally:
        for k in [k for k in st.STUDIES if k.startswith("user:")]:
            del st.STUDIES[k]
    half, bad = res["items"]
    assert all(math.isclose(v, r["c"] / 4) for v, r in zip(half["out"][0]["v"], R[-100:]))
    assert "длины 100" in bad["err"] and "err" not in half


def test_hub_commands(monkeypatch):
    cs._bars.clear()
    got = []

    async def send(m):
        got.append(m)

    async def candles(venue, symbol, kind, tf, limit, until=0, since=0):
        if venue == "down":
            raise ValueError("нет клиента биржи")
        return R[-limit:]

    monkeypatch.setattr(hub, "candles", candles)

    async def run():
        c = hub.Client(send)
        await hub.command(c, {"type": "studies", "req": 7, "venue": "x", "symbol": "X", "items": [{"id": "sma"}]})
        await hub.command(c, {"type": "studies", "req": 8, "venue": "down", "symbol": "X", "items": []})
        await hub.command(c, {"type": "studies_catalog", "req": 9})
        for _ in range(50):
            if len(got) == 3:
                break
            await asyncio.sleep(0.02)

    asyncio.run(run())
    by = {m["req"]: m for m in got}
    assert by[7]["type"] == "studies" and by[7]["items"][0]["label"] == "SMA 9" and len(by[7]["t"]) == 500
    assert by[8]["error"] == "нет клиента биржи"
    assert by[9]["type"] == "studies_catalog" and any(r["id"] == "ichimoku" for r in by[9]["rows"])


def test_user_indicator_needs_developer_mode_and_clean_env(tmp_path, monkeypatch):
    """§14 п.9: свои индикаторы — только в режиме разработчика (ядро проверяет само, процесс не запускается);
    окружение процесса — белый список (без DATA_DIR и HOME), рабочая папка временная, не в DATA_DIR."""
    pytest.importorskip("arbdesk.userind")  # свои индикаторы — Pro
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    cs._bars.clear()
    cs._proc = None
    d = tmp_path / "indicators"
    d.mkdir()
    root = str(tmp_path.resolve())
    (d / "spy.py").write_text(
        "import os\nOUTPUTS = {'v': '#fff'}\ndef compute(bars):\n"
        "    bad = sum(k in os.environ for k in ('DATA_DIR', 'HOME')) + 10 * os.path.realpath(os.getcwd()).startswith(%r)\n"
        "    return {'v': bars['c'] * 0 + bad}\n" % root)

    async def run():
        try:
            return await cs.compute({"symbol": "X", "limit": 50, "items": [{"id": "user:spy"}]}, _loader([]))
        finally:
            proc = cs._proc
            cs._kill()
            if proc:
                await proc.wait()

    try:
        off = asyncio.run(run())
        assert "режим разработчика" in off["items"][0]["err"] and cs._proc is None
        (tmp_path / "settings.json").write_text('{"robotsDev": true}')
        on = asyncio.run(run())
    finally:
        for k in [k for k in st.STUDIES if k.startswith("user:")]:
            del st.STUDIES[k]
    assert "err" not in on["items"][0] and set(on["items"][0]["out"][0]["v"]) == {0}
