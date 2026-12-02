"""Сверка с самим TradingView на настоящих свечах: BINANCE:BTCUSDT 1M с первой свечи истории (2017-08), значения
индикаторов по умолчанию сняты с графика TradingView (tests/tv_btcusdt_1M.json). Совпадать должны и значения,
и место первого значения (затравка EMA/RSI)."""
import json
from pathlib import Path

import numpy as np
import pytest

from arbdesk import studies as st

TV = json.loads((Path(__file__).parent / "tv_btcusdt_1M.json").read_text(encoding="utf-8"))
T = [r[0] for r in TV["bars"]]
B = {k: np.array([r[i] for r in TV["bars"]], dtype=float) for i, k in enumerate("tohlcv")}


@pytest.mark.parametrize("title, sid, out", [("EMA (9, close)", "ema", "v"), ("MA (9, close)", "sma", "v"),
                                             ("RSI (14, close)", "rsi", "v")])
def test_matches_tradingview(title, sid, out):
    ref = np.full(len(T), np.nan)
    for t, v in TV[title]:
        ref[T.index(t)] = v
    got = st.STUDIES[sid]["fn"](B, *st.params({"id": sid}).values())[out]
    first = int(np.flatnonzero(np.isfinite(ref))[0])
    assert int(np.flatnonzero(np.isfinite(got))[0]) == first  # первое значение — на той же свече, что у TradingView
    m = np.isfinite(ref)
    m[-1] = False  # последняя свеча — текущий месяц: цена менялась между снятием свечей и индикатора
    assert np.array_equal(np.isfinite(got)[:-1], m[:-1])
    assert np.allclose(got[m], ref[m], rtol=1e-9), np.abs(got[m] / ref[m] - 1).max()


# ---------- I1: перенесённые из StrategyService — сверка с эталоном tv_ref (Pine построчно, без TA-Lib) ----------
import tv_ref as tv  # noqa: E402
from test_studies import B as R, close, rows  # noqa: E402  1000 свечей, те же, что у остальных сверок

h, l, c, v, o = (list(map(float, R[k])) for k in "hlcvo")


def run(id_, b=R, **p):
    return st.STUDIES[id_]["fn"](b, *st.params({"id": id_, "p": p}).values())


def test_tv_defaults_ported():
    d = {k: st.params({"id": k}) for k in st.STUDIES}
    assert d["smma"] == {"n": 7} and d["lsma"] == {"n": 25, "offset": 0} and d["vwma"] == {"n": 20}
    assert d["alma"] == {"n": 9, "offset": 0.85, "sigma": 6} and d["mcginley"] == {"n": 14}
    assert d["linreg"] == {"n": 100, "dev": 2} and d["aroon"] == {"n": 14} and d["fisher"] == {"n": 9}
    assert d["tsi"] == {"slow": 25, "fast": 13, "signal": 13} and d["ppo"] == {"fast": 10, "slow": 21, "exp": 0}
    assert d["eom"] == {"n": 14, "div": 10000} and d["volume"] == {"n": 20}


def test_ported_moving_averages():
    close(run("smma", n=7)["v"], tv.smma(c, 7))
    close(run("zlema", n=20)["v"], tv.zlema(c, 20))
    close(run("zlema", n=9)["v"], tv.zlema(c, 9))
    close(run("kama")["v"], tv.kama(c, 10, 2, 30))
    close(run("t3", n=5, vf=0.7)["v"], tv.t3(c, 5, 0.7))
    close(run("lsma", n=25)["v"], tv.linreg(c, 25, 0))
    close(run("lsma", n=20, offset=3)["v"], tv.linreg(c, 20, 3))
    close(run("vwma", n=20)["v"], tv.vwma(c, v, 20))
    close(run("trima", n=20)["v"], tv.trima(c, 20))
    close(run("trima", n=21)["v"], tv.trima(c, 21))
    close(run("alma")["v"], tv.alma(c, 9, 0.85, 6))
    close(run("alma", n=20, offset=0.5, sigma=3)["v"], tv.alma(c, 20, 0.5, 3))
    close(run("mcginley", n=14)["v"], tv.mcginley(c, 14))


def test_ported_trend():
    up, mid, low = tv.linreg_channel(c, 100, 2)
    r = run("linreg")
    close(r["up"], up), close(r["mid"], mid), close(r["low"], low)
    close(r["mid"], tv.linreg(c, 100, 0))  # середина канала = ta.linreg
    for uc in (1, 0):
        lo, sh = tv.chandelier(h, l, c, 22, 3, uc)
        r = run("chandelier", use_close=uc)
        close(np.where(np.isnan(r["long_stop"]), r["short_stop"], r["long_stop"]), [a if a is not None else b for a, b in zip(lo, sh)])
        assert np.array_equal(np.isfinite(r["long_stop"]), [x is not None for x in lo])  # сторона линии — та же
    close(run("utbot")["v"], tv.utbot(h, l, c, 1, 10))
    close(run("utbot", mult=2.5, n=5)["v"], tv.utbot(h, l, c, 2.5, 5))
    ho, hc = tv.heikin(o, h, l, c)
    r = run("heikin")
    close(r["ha_open"], ho), close(r["ha_close"], hc)
    up, dn = tv.aroon(h, l, 14)
    r = run("aroon")
    close(r["up"], up), close(r["down"], dn)


def test_pivots_daily():
    b2 = {k: np.array([x[k] for x in rows(1000, seed=4, t0=1_700_006_400_000, step=900_000)], dtype=float) for k in "tohlcv"}
    ref = tv.pivots([int(x) for x in b2["t"]], *(b2[k].tolist() for k in "hlc"))
    r = run("pivots", b=b2)
    for k in ref:
        close(r[k], ref[k])


def test_ported_oscillators():
    for exp in (0, 1):
        close(run("ppo", exp=exp)["v"], tv.ppo(c, 10, 21, exp))
    t, s = tv.tsi(c, 25, 13, 13)
    r = run("tsi")
    close(r["tsi"], t), close(r["signal"], s)
    f, tr_ = tv.fisher(h, l, 9)
    r = run("fisher")
    close(r["fisher"], f), close(r["trigger"], tr_)
    a = run("stc")["v"]
    ref = np.array(tv.stc(c, 23, 50, 10, 0.5), dtype=float)
    assert np.isfinite(a).all() and np.allclose(a, ref, rtol=1e-9, atol=1e-9)  # var с первой свечи: значения везде
    w1, w2 = tv.wavetrend(h, l, c, 10, 21)
    r = run("wavetrend")
    close(r["wt1"], w1), close(r["wt2"], w2)
    close(run("zscore", n=20)["v"], tv.zscore(c, 20))


def test_ported_volatility_volume():
    close(run("chaikinvol")["v"], tv.chaikin_vol(h, l, 10, 10))
    r = run("volume")
    assert np.array_equal(r["v"], R["v"])
    close(r["ma"], tv.sma(v, 20))
    close(run("eom")["v"], tv.eom(h, l, v, 14, 10000))


def test_ported_edge_cases():
    """Короткая серия, ровная цена, нулевой объём: без исключений, длина та же, бесконечностей нет."""
    flat = {k: np.full(40, 10.0) for k in "ohlc"}
    flat["v"], flat["t"] = np.zeros(40), np.arange(40.0) * 60_000
    short = {k: x[:3] for k, x in R.items()}
    for b in (flat, short, {k: x[:0] for k, x in R.items()}):
        for id_ in ("smma", "zlema", "kama", "t3", "lsma", "linreg", "vwma", "trima", "alma", "mcginley", "chandelier",
                    "utbot", "heikin", "pivots", "aroon", "ppo", "tsi", "fisher", "stc", "wavetrend", "zscore", "chaikinvol",
                    "volume", "eom"):
            with np.errstate(all="raise"):
                out = run(id_, b=b)
            for x in out.values():
                assert len(x) == len(b["c"]) and not np.isinf(x).any(), id_
