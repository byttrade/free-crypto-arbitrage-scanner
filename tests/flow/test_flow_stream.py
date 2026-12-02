"""C1/C2 на записанном потоке (синтетика tests/flow/data, без сети): инвариант кластеров, протокол diff, плотности."""
from pathlib import Path

import flowgen
import pytest
import flowreplay

DATA = Path(__file__).parent / "data"
DENS = {"dens": {"minUsdt": 10000, "mult": 5, "minAgeMs": 3000}}


def _unique_size(events) -> float:
    return sum(t["size"] for e in events if e["k"] == "trades" and e.get("src") != "rest" for t in e["trades"])


def test_fixtures_match_generator():
    for kind in ("eaten", "pulled"):
        assert flowgen.read(DATA / f"synth_{kind}.jsonl.gz") == flowgen.scenario(kind)


def test_clusters_sum_equals_tape(monkeypatch):
    ev = flowgen.read(DATA / "synth_eaten.jsonl.gz")
    c = flowreplay.run(ev, monkeypatch, {"tfCluster": "15s", "rowTicks": 3, **DENS})
    total = sum(b + a for b, a in c.cells.values())
    assert abs(total - _unique_size(ev)) < 1e-6  # REST-повторы с id не посчитаны второй раз
    cols = [m for m in c.msgs if m["type"] == "flow.clusters" and m["full"]][-1]["cols"]
    assert cols[0]["cvd"] == cols[0]["d"]


def test_book_diff_protocol(monkeypatch):
    ev = flowgen.read(DATA / "synth_eaten.jsonl.gz")
    c = flowreplay.run(ev, monkeypatch, {"depth": 20, **DENS})
    last = [e for e in ev if e["k"] == "book"][-1]
    assert c.book["bids"] == {p: q for p, q in last["bids"][:20]}
    assert c.book["asks"] == {p: q for p, q in last["asks"][:20]}
    seqs = [m["seq"] for m in c.msgs]
    assert seqs == list(range(1, len(seqs) + 1))
    assert all(m["type"] != "flow.book" or m["full"] or len(m.get("bids", [])) <= 20 for m in c.msgs)


def test_density_eaten(monkeypatch):
    c = flowreplay.run(flowgen.read(DATA / "synth_eaten.jsonl.gz"), monkeypatch, DENS)
    born = [it for m in c.msgs if m["type"] == "flow.dens" for it in m["items"] if it["p"] == flowgen.WALL_P]
    assert born and born[0]["ageMs"] >= 3000 and born[0]["side"] == "bid"
    assert [e["state"] for e in c.events] == ["eaten"] and c.events[0]["ate"] >= 0.3
    assert not c.dens
    assert not any(it["p"] == 100.3 for m in c.msgs if m["type"] == "flow.dens" for it in m["items"])  # мигающая


def test_density_pulled(monkeypatch):
    c = flowreplay.run(flowgen.read(DATA / "synth_pulled.jsonl.gz"), monkeypatch, DENS)
    assert [(e["state"], e["ate"]) for e in c.events] == [("pulled", 0.0)]


def test_density_threshold_too_high(monkeypatch):
    c = flowreplay.run(flowgen.read(DATA / "synth_pulled.jsonl.gz"), monkeypatch,
                       {"dens": {"minUsdt": 1_000_000, "mult": 5, "minAgeMs": 3000}})
    assert not c.events and not c.dens


@pytest.mark.parametrize("path", sorted(p for p in DATA.glob("*.jsonl.gz") if not p.name.startswith("synth_")) or [None])
def test_recorded_clusters_sum(path, monkeypatch):
    """Записи живых бирж (live.py record, после soak): сумма кластеров = сумма ленты без повторов."""
    if path is None:
        pytest.skip("записей живых потоков ещё нет — tests/flow/live.py record")
    from arbdesk.flow.tape import Dedup
    ev = flowgen.read(path)
    c = flowreplay.run(ev, monkeypatch, {"tfCluster": "15s", "keepCols": 200}, tick=None)
    trades = Dedup().fresh([t for e in ev if e["k"] == "trades" for t in e["trades"]])
    first_col = min(ct for ct, _ in c.cells) if c.cells else 0
    want = sum(q for t, p, q, *_ in trades if t >= first_col)
    assert abs(sum(b + a for b, a in c.cells.values()) - want) <= 1e-9 * max(1.0, want)


# §11 п.1: пороги по обороту — BTC и ETH ≥ 1 млрд USDT → 1 млн, DOGE ≥ 100 млн → 250 тыс.
LIVE_TIER = {"binance_btc": 1_000_000, "bybit_eth": 1_000_000, "okx_doge": 250_000}


def test_recorded_densities(monkeypatch):
    """Живые записи (20 мин): плотность находится через minAgeMs и уходит событием eaten/pulled; «съедена» —
    только при подтверждении сделками (ate ≥ 0.3), без «съеденных» с нулём сделок."""
    states = []
    for name, min_usdt in LIVE_TIER.items():
        path = DATA / f"{name}.jsonl.gz"
        if not path.exists():
            pytest.skip("записей живых потоков нет — tests/flow/live.py record")
        monkeypatch.undo()
        c = flowreplay.run(flowgen.read(path), monkeypatch,
                           {"dens": {"minUsdt": min_usdt, "mult": 5, "minAgeMs": 3000}}, tick=None)
        born = [it for m in c.msgs if m["type"] == "flow.dens" for it in m["items"] if it["state"] == "live"]
        assert born and min(it["ageMs"] for it in born) >= 3000 and min(it["usdt"] for it in born) >= 0.8 * min_usdt, name
        assert c.events, name
        assert all(e["ate"] >= 0.3 for e in c.events if e["state"] == "eaten"), name
        states += [e["state"] for e in c.events]
    assert {"eaten", "pulled"} <= set(states)
