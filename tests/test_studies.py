"""M2: каждый индикатор сверен с эталоном TradingView на 1000 свечей — кодом справочника Pine v6 («the same on pine»)
и стандартными индикаторами TradingView, переписанными циклом на чистом Python (tv_ref.py); досчёт хвоста после сделок
совпадает с полным пересчётом, скорость на 100 000 свечей. TA-Lib эталоном не служит."""
import random
import time

import numpy as np

from arbdesk import studies as st
from arbdesk.series import Bars

import tv_ref as tv


def rows(n, seed=3, t0=1_700_000_000_000, step=60_000):
    rnd = random.Random(seed)
    out, p = [], 100.0
    for i in range(n):
        o = p
        p *= 1 + rnd.gauss(0, 0.004)
        out.append({"t": t0 + i * step, "o": o, "h": max(o, p) * (1 + rnd.random() * 0.002),
                    "l": min(o, p) * (1 - rnd.random() * 0.002), "c": p, "v": 1 + rnd.random() * 100})
    return out


R = rows(1000)
B = {k: np.array([r[k] for r in R], dtype=float) for k in "tohlcv"}
O, H, L, C, V = B["o"], B["h"], B["l"], B["c"], B["v"]
h, l, c, v = (list(map(float, x)) for x in (H, L, C, V))


def close(a, ref, skip=0.0):
    """Совпадение с эталоном, включая начало ряда (NaN там же); skip — только для EMA (затравка, см. test_ema_seed)."""
    ref = np.array([np.nan if x is None else x for x in ref], dtype=float)
    k = int(len(ref) * skip)
    a, ref = a[k:], ref[k:]
    m = np.isfinite(ref)
    assert m.sum() > len(ref) * 0.85
    assert np.array_equal(np.isfinite(a), m), (np.flatnonzero(np.isfinite(a) != m)[:5])
    assert np.allclose(a[m], ref[m], rtol=1e-9, atol=1e-9), np.abs(a[m] - ref[m]).max()


def run(id_, **p):
    return st.STUDIES[id_]["fn"](B, *st.params({"id": id_, "p": p}).values())


def test_tv_defaults():
    d = {k: st.params({"id": k}) for k in st.STUDIES}
    assert d["ema"] == {"n": 9} and d["sma"] == {"n": 9} and d["hma"] == {"n": 9}
    # Stochastic: в TradingView «Stoch (14, 3, 3)» — сглаживание %K 3 (снято с графика 2026-11-29)
    assert d["stoch"] == {"k": 14, "smooth": 3, "d": 3} and d["roc"] == {"n": 9} and d["adx"] == {"n": 14, "smooth": 14}
    assert d["psar"] == {"step": 0.02, "inc": 0.02, "max": 0.2} and d["ichimoku"]["disp"] == 26
    assert d["macd"] == {"fast": 12, "slow": 26, "signal": 9} and d["bb"] == {"n": 20, "k": 2}


def test_moving_averages():
    close(run("sma", n=20)["v"], tv.sma(c, 20))
    close(run("wma", n=20)["v"], tv.wma(c, 20))
    close(run("hma", n=16)["v"], tv.hma(c, 16))
    close(run("ema", n=20)["v"], tv.ema(c, 20), skip=0.3)
    close(run("dema", n=20)["v"], tv.dema(c, 20), skip=0.3)
    close(run("tema", n=20)["v"], tv.tema(c, 20), skip=0.3)


def test_ema_seed():
    """EMA: первые n−1 значений — NaN, старт — SMA первых n (как rma в справочнике). Пример справочника (pine_ema)
    стартует с первого значения: разница уходит за ~10·n свечей, в окне графика её нет."""
    e = run("ema", n=20)["v"]
    assert np.isnan(e[:19]).all() and np.isclose(e[19], C[:20].mean())


def test_trend():
    close(run("psar")["v"], tv.sar(h, l, c, 0.02, 0.02, 0.2))
    close(run("psar", step=0.01, inc=0.03, max=0.3)["v"], tv.sar(h, l, c, 0.01, 0.03, 0.3))
    a = run("adx", n=14, smooth=14)
    pdi, mdi, adx = tv.dmi(h, l, c, 14, 14)
    close(a["pdi"], pdi), close(a["mdi"], mdi), close(a["adx"], adx)
    a = run("adx", n=10, smooth=20)
    close(a["adx"], tv.dmi(h, l, c, 10, 20)[2])
    ich = run("ichimoku")
    t, k, sa, sb, ch = tv.ichimoku(h, l, c, 9, 26, 52, 26)
    close(ich["tenkan"], t), close(ich["kijun"], k), close(ich["spanA"], sa), close(ich["spanB"], sb), close(ich["chikou"], ch)
    s = run("supertrend", n=10, mult=3)
    val, dr = tv.supertrend(h, l, c, 3, 10)
    close(np.where(np.isnan(s["up"]), s["dn"], s["up"]), val)
    assert [None if np.isnan(u) and np.isnan(x) else -1 if np.isfinite(u) else 1
            for u, x in zip(s["up"], s["dn"])] == dr


def test_oscillators():
    close(run("rsi", n=14)["v"], tv.rsi(c, 14))
    s = run("stoch", k=14, smooth=1, d=3)
    k, d = tv.stoch(h, l, c, 14, 1, 3)
    close(s["k"], k), close(s["d"], d)
    s = run("stoch", k=14, smooth=3, d=3)
    k, d = tv.stoch(h, l, c, 14, 3, 3)
    close(s["k"], k), close(s["d"], d)
    s = run("stochrsi", n=14, m=14, k=3, d=3)
    k, d = tv.stochrsi(c, 14, 14, 3, 3)
    close(s["k"], k), close(s["d"], d)
    r = run("macd")
    m, sg, hs = tv.macd(c, 12, 26, 9)
    close(r["macd"], m, skip=0.3), close(r["signal"], sg, skip=0.3), close(r["hist"], hs, skip=0.3)
    close(run("cci", n=20)["v"], tv.cci(h, l, c, 20))
    close(run("willr", n=14)["v"], tv.wpr(h, l, c, 14))
    close(run("mom", n=10)["v"], tv.mom(c, 10))
    close(run("roc", n=9)["v"], tv.roc(c, 9))
    close(run("ao")["v"], tv.ao(h, l))


def test_volatility_volume():
    up, mid, low = tv.bb(c, 20, 2)
    b = run("bb", n=20, k=2)
    close(b["up"], up), close(b["mid"], mid), close(b["low"], low)
    k = run("keltner", n=20, mult=2, atr=10)
    mid, up, low = tv.kc(h, l, c, 20, 2, 10)
    close(k["mid"], mid, skip=0.3), close(k["up"], up, skip=0.3), close(k["low"], low, skip=0.3)
    d = run("donchian", n=20)
    up, mid, low = tv.donchian(h, l, 20)
    close(d["up"], up), close(d["mid"], mid), close(d["low"], low)
    close(run("atr", n=14)["v"], tv.atr(h, l, c, 14))
    close(run("std", n=20)["v"], tv.stdev(c, 20))
    close(run("obv")["v"], tv.obv(c, v))
    close(run("mfi", n=14)["v"], tv.mfi(h, l, c, v, 14))
    close(run("ad")["v"], tv.accdist(h, l, c, v))
    close(run("cmf", n=20)["v"], tv.cmf(h, l, c, v, 20))


def test_edge_cases_like_pine():
    flat = {k: np.full(60, 10.0) for k in "ohlc"}
    flat["v"], flat["t"] = np.ones(60), np.arange(60.0)
    m = st.mfi(flat, 14)["v"]
    assert m[13] == 50 and np.isnan(m[14:]).all()  # первая свеча — в обе суммы; дальше нет «падения»: na
    a = st.adx(flat, 14, 14)
    assert np.isnan(a["pdi"]).all() and np.isnan(a["adx"]).all()  # tr = 0: деление даёт na, fixnan нечем заполнить
    assert np.isfinite(st.atr(flat, 14)["v"][13:]).all() and np.isnan(st.atr(flat, 14)["v"][12])


def test_registry_has_30_and_all_compute():
    assert len(st.STUDIES) >= 30
    for id_, s in st.STUDIES.items():
        out = s["fn"](B, *st.params({"id": id_}).values())
        assert set(out) <= {o["k"] for o in s["o"]}
        assert all(len(v) == len(C) for v in out.values())


def test_tail_equals_full_for_every_study():
    """Сделки и новые свечи: досчёт хвоста = полный пересчёт (окна — точно, сглаживания — сошлись)."""
    items = [st.norm({"id": k}) for k in st.STUDIES]
    b = Bars()
    b.set(rows(3000, seed=7))
    c = st.Calc(items)
    c.full(b)
    rnd = random.Random(5)
    ts = int(b.t[-1])
    for _ in range(200):
        ts += rnd.randint(0, 20_000)
        i = b.trade(60_000, ts, float(b.c[-1]) * (1 + rnd.gauss(0, 0.001)), rnd.random() * 5)
        c.tail(b, i)
    ref = st.Calc(items)
    ref.full(b)
    for key in ref.a:
        a, r = c.get(key), ref.get(key)
        m = np.isfinite(r)
        assert np.array_equal(np.isfinite(a), m), key
        assert np.allclose(a[m], r[m], rtol=1e-8, atol=1e-8), key


def test_speed_100k():
    items = [st.norm({"id": k}) for k in st.STUDIES]
    b = Bars()
    b.set(rows(100_000, seed=9))
    c = st.Calc(items)
    t0 = time.perf_counter()
    c.full(b)
    full = (time.perf_counter() - t0) * 1000
    ts = int(b.t[-1])
    t0 = time.perf_counter()
    for k in range(50):
        c.tail(b, b.trade(60_000, ts + k * 1000, float(b.c[-1]) * 1.0001, 1.0))
    per = (time.perf_counter() - t0) / 50 * 1000
    print(f"all {len(items)} studies: full 100k {full:.0f} ms, trade {per:.2f} ms")
    assert per < 8 and full < 1500


def test_norm_and_legacy():
    assert st.norm({"id": "nope"}) is None
    it = st.norm({"id": "rsi", "p": {"n": "9999"}, "c": [5]})
    assert it["p"]["n"] == 200 and it["c"] == ["#a78bfa"] and it["lv"] == [30, 70]
    assert st.label(st.norm({"id": "bb"})) == "Bollinger 20, 2"
    old = st.legacy({"ema": [9, 21], "smaOn": True, "sma": 50, "vwap": True, "bb": False, "rsi": True, "macd": True})
    assert [x["id"] for x in old] == ["ema", "ema", "sma", "vwap", "rsi", "macd"] and old[1]["p"]["n"] == 21
