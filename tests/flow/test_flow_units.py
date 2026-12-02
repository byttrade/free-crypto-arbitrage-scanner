"""C1/C3 по частям: дедупликация, фильтры ленты, «спидометр», кластеры, профиль, настройки, жизненный цикл подписок."""
import asyncio
import json
import os
from pathlib import Path

import flowreplay

from arbdesk import flow
from arbdesk.flow import cfg, sub
from arbdesk.flow.clusters import Clusters, Profile, value_area
from arbdesk.flow.density import auto_tier
from arbdesk.flow.tape import Dedup, Speed, TapeFilter


def tr(t, p, q, side="buy", id=None):
    return {"ts": t, "price": p, "size": q, "side": side, **({"id": id} if id else {})}


# --- лента ---
def test_dedup_ids_tuples_and_mixed():
    d = Dedup()
    assert len(d.fresh([tr(1, 10, 1), tr(1, 10, 1, id="a")])) == 1  # WS без id, затем REST с id — одна сделка
    assert len(d.fresh([tr(2, 10, 1, id="b"), tr(2, 10, 1, id="c")])) == 2  # одинаковые, но разные id — две
    assert d.fresh([tr(2, 10, 1, id="b")]) == []


def test_dedup_rejects_older_than_window(monkeypatch):
    monkeypatch.setattr(Dedup, "KEEP", 3)
    d = Dedup()
    d.fresh([tr(t, 10, 1, id=str(t)) for t in range(1, 6)])
    assert d.floor == 2 and d.fresh([tr(1, 10, 1, id="1")]) == []  # вытеснена из окна, но старше floor


def test_tape_merge_side_min_big():
    f, out = TapeFilter(min_usdt=100, side="all", merge_ms=50, big_usdt=500), []
    for t, p, q, buy in [(0, 10, 5, True), (20, 11, 10, True), (40, 12, 1, False), (200, 10, 1, False)]:
        f.push(t, p, q, buy, now=t, out=out)
    assert out == [{"t": 0, "p": 11.0, "q": 15, "usdt": 160.0, "side": "buy", "n": 2}]  # продажа 12 < minUsdt
    f.flush(now=230, out=out)
    assert len(out) == 1  # группа ещё открыта: 30 мс < mergeMs
    f.flush(now=300, out=out)
    assert len(out) == 1  # закрыта, но 10 USDT < minUsdt
    f2, out2 = TapeFilter(side="sell", big_usdt=50), []
    f2.push(0, 10, 1, True, 0, out2)
    f2.push(1, 10, 6, False, 1, out2)
    assert out2 == [{"t": 1, "p": 10.0, "q": 6, "usdt": 60.0, "side": "sell", "n": 1, "big": True}]


def test_speed():
    s = Speed()
    s.add(100, 100, True)
    s.add(9_950, 300, False)
    v = s.get(10_000)
    assert v["v1"] == 300 and v["v10"] == 40 and v["buyPct"] == 25 and v["tps"] == 0.2
    assert s.get(16 * 60_000)["v10"] == 0 and not s.b  # 15 мин прошло — корзины выброшены


# --- кластеры и профиль ---
def test_clusters_rows_cvd_and_trim():
    c = Clusters("1m", 0.5, keep=2)
    c.add(0, 97001.3, 1, True)
    c.add(10, 97001.4, 2, False)
    c.add(60_000, 97000.2, 3, True)
    m = c.msg(full=True)
    assert m["cells"] == [[0, 97001.0, 1, 2], [60_000, 97000.0, 3, 0]]
    assert [col["cvd"] for col in m["cols"]] == [-1, 2]
    assert c.msg(full=False) is None
    c.add(120_000, 97000.0, 1, False)  # третий столбец — первый уходит, cvd помнит его дельту
    m = c.msg(full=True)
    assert [col["t"] for col in m["cols"]] == [60_000, 120_000] and m["cols"][-1]["cvd"] == 1
    c.add(1, 97000, 5, True)  # старше окна — не в счёт
    assert c.msg(full=False) is None


def test_clusters_late_trade_marks_following_cols():
    c = Clusters("1m", 1, keep=10)
    c.add(0, 10, 1, True)
    c.add(60_000, 10, 1, True)
    c.msg(full=True)
    c.add(5, 10, 1, False)
    m = c.msg(full=False)
    assert [(col["t"], col["cvd"]) for col in m["cols"]] == [(0, 0), (60_000, 1)]
    assert m["cells"] == [[0, 10.0, 1, 1]]


def test_profile_slides_and_value_area():
    p = Profile("30m", 1)
    p.add(0, 100, 10, True)
    p.add(60_000, 101, 1, False)
    p.add(30 * 60_000, 102, 2, True)
    m = p.msg(full=True, now=30 * 60_000)  # окно 30 мин: минуты 1…30
    assert sorted(m["rows"]) == [[101.0, 0, 1], [102.0, 2, 0]] and m["poc"] == 102.0
    m = p.msg(full=False, now=32 * 60_000)
    assert m["rows"] == [[101.0, 0.0, 0.0]]  # выпала из окна — нули
    assert value_area({1.0: [1, 0], 2.0: [5, 0], 3.0: [3, 0], 4.0: [1, 0]}) == {"poc": 2.0, "vah": 3.0, "val": 2.0}


def test_auto_tiers():
    assert auto_tier(2e9) == (1_000_000, 100_000) and auto_tier(5e8)[0] == 250_000
    assert auto_tier(1e7)[0] == 50_000 and auto_tier(None)[0] == 10_000


# --- настройки ---
def test_settings_keys_rules_and_file():
    assert cfg.set_({"keys": {"buyMarket": "C"}}) == {"ok": False, "err": "busy", "key": "C", "with": "cancelAll", "settings": {}}
    assert cfg.set_({"keys": {"reverse": "Meta+K"}})["err"] == "reserved"
    assert cfg.set_({"keys": {"nope": "Z"}})["err"] == "bad"
    assert cfg.set_({"keys": {"reverse": "Hyper+Z"}})["err"] == "bad"
    assert cfg.set_({"volumes": [1, 2, 3]})["err"] == "bad"
    f = Path(os.environ["DATA_DIR"]) / "scalp.json"
    assert not f.exists()
    r = cfg.set_({"keys": {"reverse": "shift+r"}, "sounds": {"densPulled": {"on": True}},
                  "coins": {"binance|perp|BTC/USDT:USDT": {"minUsdt": 1_500_000}}})
    assert r["ok"] and r["settings"]["keys"]["reverse"] == "Shift+R" and r["settings"]["sounds"]["densPulled"]["hz"] == 400
    cfg.reset()
    saved = cfg.get()
    assert saved["keys"]["reverse"] == "Shift+R" and json.loads(f.read_text())["coins"]
    assert saved["keys"]["buyLimit"] and saved["sounds"]["placed"]["on"]  # решения владельца §11


def test_settings_reply_and_broadcast():
    a, b = flowreplay.Client(), flowreplay.Client()
    asyncio.run(flow.settings(a, {"type": "scalp.settings.get"}, [a, b]))
    assert len(a.msgs) == 1 and not b.msgs
    asyncio.run(flow.settings(a, {"type": "scalp.settings.set", "patch": {"volumes": [5, 6, 7, 8, 9]}}, [a, b]))
    assert a.msgs[-1]["ok"] and b.msgs[-1]["settings"]["volumes"] == [5, 6, 7, 8, 9]


# --- подписки ---
def _sub(c, sid, **kw):
    return sub.handle(c, {**flowreplay.SPEC, "sid": sid, **kw})


def test_rule_sources(monkeypatch):
    monkeypatch.setattr(sub, "_turnover", lambda key: 3e9)
    spec = sub.parse(flowreplay.SPEC)
    assert sub.rule_for(spec) == {"minUsdt": 1_000_000, "mult": 5, "minAgeMs": 3000, "src": "auto", "_big": 100_000}
    cfg.set_({"coins": {flowreplay.KEY: {"minUsdt": 2e6, "bigUsdt": 1}}})
    assert sub.rule_for(spec)["src"] == "coin" and sub.rule_for(spec)["_big"] == 1
    spec = sub.parse({**flowreplay.SPEC, "dens": {"mult": 8}})
    assert sub.rule_for(spec)["src"] == "form" and sub.rule_for(spec)["minUsdt"] == 2e6


def test_lifecycle_limits_and_zero_work(monkeypatch):
    monkeypatch.setattr(sub, "_ensure_loop", lambda: None)

    async def hist(spec, since):
        return [], since

    monkeypatch.setattr(sub, "fetch_history", hist)
    c, other = flowreplay.Client(), flowreplay.Client()

    async def go():
        sub.on_book(flowreplay.KEY, [[1, 1]], [[2, 1]])  # нет подписок — ничего не хранится
        assert not sub._markets and not sub.wanted()
        await _sub(c, "x", depth=5)
        assert c.msgs[-1]["code"] == "bad" and "depth" in c.msgs[-1]["text"]
        for i in range(6):
            await _sub(c, f"s{i}")
        await _sub(c, "s6")
        assert c.msgs[-1]["code"] == "limit"
        await _sub(c, "s0", tfCluster="5m")  # замена параметров — не новая подписка
        assert len(sub._subs) == 6 and len(sub._markets) == 1
        assert sub.wanted() == [{"venue": "binance", "kind": "perp", "symbol": "BTC/USDT:USDT", "demo": False, "keyId": ""}]
        await _sub(other, "s0", symbol="ETH/USDT:USDT")
        sub.drop(c)
        assert len(sub._markets) == 1 and sub.wanted()[0]["symbol"] == "ETH/USDT:USDT"
        await sub.handle(other, {"type": "flow.unsub", "sid": "s0"})
        assert not sub._subs and not sub._markets and not sub.active()

    asyncio.run(go())


def test_history_no_double_count_and_partial(monkeypatch):
    t0 = 1_764_590_400_000
    hist = [tr(t0 - 120_000 + i * 1000, 100, 1, id=f"h{i}") for i in range(100)]  # до t0 - 20 с
    tail = hist[-30:]  # первый REST-снимок ленты повторит хвост архива
    ev = [{"k": "trades", "t": t0, "src": "rest", "trades": tail + [tr(t0 + 5, 100, 2, id="n1")]},
          {"k": "book", "t": t0 + 10, "bids": [[99.9, 1], [99.8, 1]], "asks": [[100, 1], [100.1, 1]]},
          {"k": "trades", "t": t0 + 50, "trades": [tr(t0 + 40, 100, 3, "sell")]}]
    c = flowreplay.run(ev, monkeypatch, {"tfCluster": "1m"}, history=hist)
    assert abs(sum(b + a for b, a in c.cells.values()) - (100 + 2 + 3)) < 1e-9
    cols = [m for m in c.msgs if m["type"] == "flow.clusters" and m["full"]][-1]["cols"]
    assert not any(col.get("partial") for col in cols)  # архив полный с начала окна
    c = flowreplay.run(ev, monkeypatch, {"tfCluster": "1m"}, history=hist, hist_from=t0 - 90_000)
    cols = [m for m in c.msgs if m["type"] == "flow.clusters" and m["full"]][-1]["cols"]
    assert cols[0].get("partial") and not cols[-1].get("partial")  # архив короче окна (REST-запас) — partial


def test_stale_err(monkeypatch):
    clock = [1_000_000]
    monkeypatch.setattr(sub, "_now", lambda: clock[0])
    monkeypatch.setattr(sub, "_ensure_loop", lambda: None)

    async def hist(spec, since):
        return [], since

    monkeypatch.setattr(sub, "fetch_history", hist)
    c = flowreplay.Client()

    async def go():
        await _sub(c, "a")
        sub.on_book(flowreplay.KEY, [[99, 1]], [[100, 1]], clock[0], tick=1)
        for dt in (11_000, 11_100):
            sub.tick(clock[0] + dt)
            await asyncio.sleep(0)
        assert [m["code"] for m in c.msgs if m["type"] == "flow.err"] == ["stale"]  # один раз

    asyncio.run(go())


def test_density_threshold_rise_is_not_eaten():
    """Живая запись OKX DOGE: уровень не изменился, медиана ×5 выросла — плотность ушла под порог без сделок.
    Δq ≤ 0 — подтверждать сделками нечего: не «съедена» (раньше ate=1.0 → eaten). Решение владельца 02.12 (вариант «а»):
    тихо убирать — состояние gone, без события и звука."""
    from arbdesk.flow.density import Density
    d = Density({"minUsdt": 0, "mult": 5, "minAgeMs": 0}, 50)
    small = [(100.0 - i, 1.0) for i in range(1, 10)]
    asks = [(101.0 + i, 1.0) for i in range(10)]
    d.book([(100.0, 10.0)] + small, asks, 0)
    assert d.live
    d.book([(100.0, 10.0)] + [(p, 3.0) for p, _ in small], [(p, 3.0) for p, _ in asks], 100)  # порог 15 > 0.8 × 10
    d.poll(10_000)
    ev = [c for c in d.changes.values() if c["state"] != "live"]
    assert [(e["state"], e["ate"]) for e in ev] == [("gone", 0.0)]


def test_no_stale_while_stream_starts(monkeypatch):
    """Живой BTC через ядро headless: первый стакан FLOW приходит через 10–24 с после flow.sub (WS-стакан ccxt
    со снимком, общий клиент сканера). Пока данных не было — stale не раньше NO_KEY_MS, а не через 10 с."""
    clock = [1_000_000]
    monkeypatch.setattr(sub, "_now", lambda: clock[0])
    monkeypatch.setattr(sub, "_ensure_loop", lambda: None)

    async def hist(spec, since):
        return [], since

    monkeypatch.setattr(sub, "fetch_history", hist)
    c = flowreplay.Client()

    async def go():
        await _sub(c, "a")
        sub.tick(clock[0] + 15_000)
        await asyncio.sleep(0)
        assert not [m for m in c.msgs if m["type"] == "flow.err"]
        sub.tick(clock[0] + sub.NO_KEY_MS + 100)
        await asyncio.sleep(0)
        assert [m["code"] for m in c.msgs if m["type"] == "flow.err"] == ["stale"]

    asyncio.run(go())
