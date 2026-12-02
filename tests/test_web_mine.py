"""Ревью H2, веб: ключ билета и «свои» на стакане — как в окне (web/src/mine.ts ↔ chart.my_orders/trading.pick_key)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ESBUILD = ROOT / "node_modules" / ".bin" / "esbuild"
T = {"venue": "binance", "symbol": "BTC/USDT:USDT", "kind": "perp"}


@pytest.mark.skipif(not ESBUILD.exists() or not shutil.which("node"), reason="нет esbuild или node")
def test_web_acts_only_on_chosen_key(tmp_path):
    js = tmp_path / "m.mjs"
    subprocess.run([str(ESBUILD), str(ROOT / "web/src/mine.ts"), "--format=esm", f"--outfile={js}"], check=True, capture_output=True)
    keys = [{"id": "l1", "venue": "binance"}, {"id": "d1", "venue": "binance"}, {"id": "x", "venue": "okx"}]
    pos = [{**T, "keyId": "l1", "side": "long", "size": 2}, {**T, "keyId": "d1", "side": "long", "size": 1},
           {**T, "keyId": "d1", "side": "short", "size": 1}]
    orders = [{**T, "keyId": "l1", "id": "o1"}, {**T, "keyId": "d1", "id": "o2"}]
    run = tmp_path / "run.mjs"
    run.write_text(f"""import {{ mine, ofKey, pickKey }} from "./m.mjs";
const keys = {json.dumps(keys)}, pos = {json.dumps(pos)}, orders = {json.dumps(orders)}, t = {json.dumps(T)};
const ids = (r) => r.map((x) => x.keyId + (x.side || x.id));
const none = pickKey(keys, "binance", ""), d1 = pickKey(keys, "binance", "d1");
const a = mine(pos, orders, none?.id, t), b = mine(pos, orders, d1.id, t), c = mine(pos.slice(0, 2), orders, d1.id, t);
console.log(JSON.stringify({{ none: none ?? null, one: pickKey(keys, "okx", "").id, a: [ids(a.pos), ids(a.orders)],
  b: [ids(b.pos), ids(b.orders), b.one ?? null], c: c.one.keyId,
  bottom: [ids(ofKey(orders, "d1", "binance")), ids(ofKey(orders, undefined, "binance"))] }}));""")
    got = json.loads(subprocess.run(["node", str(run)], check=True, capture_output=True, text=True).stdout)
    assert got["none"] is None and got["one"] == "x"  # два ключа без выбора — ни один; один ключ — он
    assert got["a"] == [[], []]  # без выбранного ключа — ничего своего
    assert got["b"] == [["d1long", "d1short"], ["d1o2"], None]  # только D1; hedge — сторона не выбрана
    assert got["c"] == "d1"
    assert got["bottom"] == [["d1o2"], []]  # ревью M10: «Снять все» и списки — только ключ билета
