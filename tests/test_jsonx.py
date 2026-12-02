"""PERF P1: пакеты ядра через orjson дают тот же JSON, что json (окно и браузер разбирают одинаково)."""
import json
import math
from decimal import Decimal

import numpy as np

from arbdesk import jsonx


def test_same_as_json():
    msg = {"type": "spreads", "rows": [{"id": "perp:BTC/USDT:binance->okx", "spreadPct": 0.123456789012345,
                                        "n": np.float64(1.5), "k": np.int64(3), "d": Decimal("0.1"), "t": (1, 2),
                                        "ru": "Связка", "none": None, "ok": True}], 7: "int key", "big": 2 ** 70}
    want = json.loads(json.dumps(msg, default=float, ensure_ascii=False))
    assert json.loads(jsonx.dumps(msg)) == want
    assert jsonx.loads(jsonx.dumps_line(msg)) == want
    assert jsonx.dumps_line(msg).endswith(b"\n") and b"\n" not in jsonx.dumps_line(msg)[:-1]


def test_nan_is_valid_json():
    # json писал NaN — JSON.parse браузера такой пакет отбрасывал целиком; orjson пишет null
    text = jsonx.dumps({"x": math.nan, "y": 1.0})
    if jsonx.orjson:
        assert json.loads(text) == {"x": None, "y": 1.0}
    assert jsonx.loads('{"x": NaN}')["x"] != jsonx.loads('{"x": NaN}')["x"]  # старое ядро: json разберёт NaN


def test_ccxt_keeps_exact_strings():
    # PERF P1: orjson стоит, а ccxt разбирает ответы бирж точными строками (quoteJsonNumbers), не float
    import ccxt.async_support as ccxt

    from arbdesk import market  # noqa: F401 — отключает orjson у ccxt

    ex = ccxt.binance()
    assert ex.on_json_response('{"p":0.1000000000000000055}') == {"p": "0.1000000000000000055"}
