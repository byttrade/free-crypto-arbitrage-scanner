"""Веб-форма «Скальпинг» (web/src/scalp): самопроверка node и сверка состояния веба с ядром на записанном потоке."""
import json
import shutil
import subprocess
from pathlib import Path

import flowgen
import flowreplay
import pytest

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(__file__).parent / "data"
DENS = {"dens": {"minUsdt": 10000, "mult": 5, "minAgeMs": 3000}}
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="нет node")


def _node(*args: str) -> str:
    out = subprocess.run(["node", "--no-warnings", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_scalp_check():
    assert "scalp.check ok" in _node("tests/scalp.check.ts")


@pytest.mark.parametrize("kind", ["eaten", "pulled"])
def test_web_state_matches_core(kind, monkeypatch, tmp_path):
    ev = flowgen.read(DATA / f"synth_{kind}.jsonl.gz")
    c = flowreplay.run(ev, monkeypatch, {"tfCluster": "15s", "rowTicks": 3, "keepCols": 200, "tape": {"bigUsdt": 1000}, **DENS})
    f = tmp_path / "msgs.json"
    f.write_text(json.dumps(c.msgs))
    web = json.loads(_node("tests/scalp_apply.check.ts", str(f)))
    assert web["gaps"] == 0
    assert web["bids"] == sorted(([p, q] for p, q in c.book["bids"].items()), key=lambda x: -x[0])
    assert web["asks"] == sorted([p, q] for p, q in c.book["asks"].items())
    assert abs(web["cells"] - sum(b + a for b, a in c.cells.values())) < 1e-9
    assert web["dens"] == sorted(c.dens)
    want = [{"eaten": "densEaten", "pulled": "densPulled"}[e["state"]] for e in c.events]
    assert [e for e in web["events"] if e != "bigTrade"] == want and want, "звук плотности — по событию ядра"
    assert web["tape"] == min(300, len(c.tape))
