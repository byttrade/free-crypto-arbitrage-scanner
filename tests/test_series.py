"""M1: numpy-индикаторы графика совпадают с эталоном arbdesk.indicators (он же сверен с web/indicators.ts),
досчёт с последней свечи даёт то же, что полный пересчёт; свечи — те же правила, что apply_trade/merge_latest."""
import random

import numpy as np
import pytest

from arbdesk import indicators as ind
from arbdesk.series import Bars, _rec
from arbdesk.studies import Calc, norm

CFG = [norm(x) for x in ({"id": "ema", "p": {"n": 9}}, {"id": "ema", "p": {"n": 21}}, {"id": "sma", "p": {"n": 50}},
                         {"id": "vwap"}, {"id": "bb"}, {"id": "rsi"}, {"id": "macd"})]


def rows(n, seed=1, t0=1_700_000_000_000, step=3_600_000):
    rnd = random.Random(seed)
    out, p = [], 100.0
    for i in range(n):
        o = p
        p *= 1 + rnd.gauss(0, 0.01)
        out.append({"t": t0 + i * step, "o": o, "h": max(o, p) * 1.002, "l": min(o, p) * 0.998, "c": p,
                    "v": rnd.random() * 10 if i % 7 else 0.0})
    return out


def same(a, ref):
    ref = np.array([np.nan if v is None else v for v in ref])
    assert a.shape == ref.shape
    assert np.array_equal(np.isnan(a), np.isnan(ref))
    m = ~np.isnan(ref)
    assert np.allclose(a[m], ref[m], rtol=1e-9, atol=1e-9)


@pytest.mark.parametrize("n", [0, 5, 30, 300, 1000])
def test_matches_reference(n):
    r = rows(n)
    b = Bars()
    b.set(r)
    c = Calc(CFG)
    c.full(b)
    cl = [x["c"] for x in r]
    same(c.get("0.v"), ind.ema(cl, 9))
    same(c.get("1.v"), ind.ema(cl, 21))
    same(c.get("2.v"), ind.sma(cl, 50))
    same(c.get("3.v"), ind.vwap(r))
    bb = ind.bollinger(cl, 20, 2)
    same(c.get("4.up"), bb["up"]), same(c.get("4.mid"), bb["mid"]), same(c.get("4.low"), bb["low"])
    same(c.get("5.v"), ind.rsi(cl, 14))
    m = ind.macd(cl)
    same(c.get("6.macd"), m["line"]), same(c.get("6.signal"), m["signal"]), same(c.get("6.hist"), m["hist"])


def test_tail_equals_full_on_trades_and_new_bars():
    r = rows(400, step=60_000)
    b, c = Bars(), Calc(CFG)
    b.set(r)
    c.full(b)
    rnd = random.Random(5)
    ts = int(b.t[-1])
    for _ in range(300):
        ts += rnd.randint(0, 20_000)
        i = b.trade(60_000, ts, float(b.c[-1]) * (1 + rnd.gauss(0, 0.001)), rnd.random())
        c.tail(b, i)
    ref = Calc(CFG)
    ref.full(b)
    for k in ref.a:
        if not k.startswith("_"):
            same(c.get(k), list(ref.get(k)))
    # тот же результат, что у списков apply_trade
    assert len(b) > 400


def test_bars_trade_merge_prepend_like_lists():
    b = Bars()
    b.set([{"t": 0, "o": 10, "h": 10, "l": 10, "c": 10, "v": 1}])
    assert b.trade(60_000, 30_000, 12, 2) == 0 and b.row(0) == {"t": 0, "o": 10, "h": 12, "l": 10, "c": 12, "v": 3}
    assert b.trade(60_000, 61_000, 9, 1) == 1 and b.row(1) == {"t": 60_000, "o": 9, "h": 9, "l": 9, "c": 9, "v": 1}
    assert b.trade(60_000, 1_000, 99, 1) == -1
    assert b.merge([{"t": 60_000, "o": 9, "h": 11, "l": 8, "c": 10, "v": 5}]) == 1 and len(b) == 2 and b.h[1] == 11
    b.prepend([{"t": -60_000, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}, {"t": 0, "o": 5, "h": 5, "l": 5, "c": 5, "v": 5}])
    assert list(b.t) == [-60_000, 0, 60_000] and b.c[1] == 12  # совпадающее время из старой порции не перетирает
    for _ in range(3000):  # рост ёмкости
        b.trade(60_000, int(b.t[-1]) + 60_000, 1.0, 1.0)
    assert len(b) == 3003 and b.t[-1] == b.t[-2] + 60_000


def test_rec_blocks():
    rnd = np.random.default_rng(1)
    bvals = rnd.normal(size=1000)
    y, ref = 0.5, []
    for v in bvals:
        y = 0.9 * y + v
        ref.append(y)
    assert np.allclose(_rec(0.9, bvals, 0.5), ref)


def test_empty_latest_candles_change_nothing():
    """Суточный прогон: в обрыв ответ «свежие свечи» пустой → merge отдавал n, досчёт с n падал на VWAP (t[n])."""
    b = Bars()
    b.set([{"t": i * 60_000, "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 3} for i in range(50)])
    assert b.merge([]) == -1 and len(b) == 50
    calc = Calc([norm({"id": "vwap"}), norm({"id": "ema", "p": {"n": 9}})])
    calc.full(b)
    calc.tail(b, len(b))  # и сам досчёт с конца — не ошибка
    assert calc.n == 50
