"""Индикаторы графика (M2): реестр, параметры, расчёт numpy.

Расчёт — функция полных колонок свечей (o, h, l, c, v, t) → выходы. Сделка меняет последнюю свечу: хвост
пересчитывается с запасом warm свечей до неё — оконные индикаторы совпадают точно, рекурсивные сглаживания (EMA,
Уайлдер) сходятся за запас, накопительные (OBV, A/D) сдвигаются к прежнему значению.
Эталон — встроенные индикаторы TradingView (Pine v6, ta.* и стандартные индикаторы): формулы, затравка, параметры по
умолчанию. Тесты сверяют с реализацией справочника Pine циклом на чистом Python.
"""
from __future__ import annotations

import math

import numpy as np

from .series import DAY_MS, Bars, _rec, ema_into, vwap_into

NAN = np.nan
CHUNK = 4096  # окна для std/CCI — порциями, чтобы память не росла как N × n


# --- примитивы: вход может начинаться с NaN (индикатор от индикатора) ---
def _first(x: np.ndarray) -> int:
    f = np.flatnonzero(np.isfinite(x))
    return int(f[0]) if len(f) else len(x)


def _lead(fn):
    """fn(x, n) по конечному хвосту x; до него — NaN."""
    def w(x, n, *a):
        out = np.full(len(x), NAN)
        f = _first(x)
        if len(x) - f >= n:
            out[f:] = fn(x[f:], n, *a)
        return out
    return w


@_lead
def sma(x, n):
    out = np.full(len(x), NAN)
    cs = np.concatenate([[0.0], np.cumsum(x)])
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


@_lead
def ema(x, n):
    out = np.empty(len(x))
    ema_into(x, n, out)
    return out


@_lead
def rma(x, n):
    """Сглаживание Уайлдера: старт — среднее первых n, дальше y = y·(n−1)/n + x/n."""
    out = np.full(len(x), NAN)
    out[n - 1] = x[:n].mean()
    out[n:] = _rec((n - 1) / n, x[n:] / n, out[n - 1])
    return out


@_lead
def wma(x, n):
    out = np.full(len(x), NAN)
    w = np.arange(n, 0, -1, dtype=float)  # свёртка переворачивает ядро: вес n — у последней свечи окна
    out[n - 1:] = np.convolve(x, w, "valid") / w.sum()
    return out


def _roll(x, n, f):
    """Скользящий максимум/минимум за O(N) (ван Херк — Гиль — Верман): префиксы и суффиксы блоков по n."""
    N = len(x)
    out = np.full(N, NAN)
    if N < n:
        return out
    m = -(-N // n) * n
    pad = np.full(m, x[-1])
    pad[:N] = x
    b = pad.reshape(-1, n)
    pre = f.accumulate(b, axis=1).ravel()
    suf = f.accumulate(b[:, ::-1], axis=1)[:, ::-1].ravel()
    out[n - 1:] = f(suf[:N - n + 1], pre[n - 1:N])
    return out


hh = _lead(lambda x, n: _roll(x, n, np.maximum))
ll = _lead(lambda x, n: _roll(x, n, np.minimum))


def _windows(x, n, fn):
    """fn(окна[k, n], k-й конец окна) по порциям; результат с индекса n−1."""
    out = np.full(len(x), NAN)
    for s in range(n - 1, len(x), CHUNK):
        e = min(len(x), s + CHUNK)
        out[s:e] = fn(np.lib.stride_tricks.sliding_window_view(x[s - n + 1:e], n), s, e)
    return out


@_lead
def stdev(x, n):
    return _windows(x, n, lambda w, s, e: w.std(axis=1))


def _shift(x, k):
    """Сдвиг вперёд на k (k < 0 — назад); освободившееся — NaN."""
    out = np.full(len(x), NAN)
    if k >= 0:
        out[k:] = x[:len(x) - k]
    else:
        out[:k] = x[-k:]
    return out


def _tr(h, l, c, handle_na=True):
    """ta.tr(handle_na): у первой свечи нет прошлого закрытия — high − low (ta.atr так и считает) или NaN (ta.tr)."""
    tr = h - l
    tr[1:] = np.maximum(tr[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))
    if not handle_na and len(tr):
        tr[0] = NAN
    return tr


def _fixnan(x):
    """fixnan() Pine: NaN — прошлое конечное значение."""
    ok = np.isfinite(x)
    idx = np.where(ok, np.arange(len(x)), 0)
    np.maximum.accumulate(idx, out=idx)
    out = x[idx]
    out[~np.isfinite(out)] = NAN
    return out


def _ratio(a, b, k=100.0, zero=0.0):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b == 0, zero, k * a / np.where(b == 0, 1, b))


def _stoch(c, h, l, n):
    hi, lo = hh(h, n), ll(l, n)
    return _ratio(c - lo, hi - lo)  # NaN в окне даёт NaN: b == 0 ложно


# --- индикаторы: b — колонки свечей, дальше параметры ---
def _ma(kind):
    f = {"sma": sma, "ema": ema, "wma": wma}[kind]
    return lambda b, n: {"v": f(b["c"], n)}


def dema(b, n):
    e1 = ema(b["c"], n)
    return {"v": 2 * e1 - ema(e1, n)}


def tema(b, n):
    e1 = ema(b["c"], n)
    e2 = ema(e1, n)
    return {"v": 3 * e1 - 3 * e2 + ema(e2, n)}


def hma(b, n):
    return {"v": wma(2 * wma(b["c"], max(1, n // 2)) - wma(b["c"], n), max(1, int(math.sqrt(n))))}


def ichimoku(b, tenkan, kijun, senkou, disp):
    """Ichimoku TradingView: облако вперёд и чикоу назад на displacement − 1 свечей."""
    mid = lambda n: (hh(b["h"], n) + ll(b["l"], n)) / 2  # noqa: E731
    t, k = mid(tenkan), mid(kijun)
    off = disp - 1
    return {"tenkan": t, "kijun": k, "spanA": _shift((t + k) / 2, off), "spanB": _shift(mid(senkou), off),
            "chikou": _shift(b["c"], -off)}


def psar(b, start, inc, mx):
    """ta.sar(start, inc, max) по коду справочника Pine: направление старта — close[1] > close[0]."""
    h, l, c = b["h"].tolist(), b["l"].tolist(), b["c"].tolist()
    N = len(h)
    out = np.full(N, NAN)
    if N < 2:
        return {"v": out}
    below = c[1] > c[0]
    mm, res = (h[1], l[0]) if below else (l[1], h[0])
    acc = start
    for i in range(1, N):
        first = i == 1
        res = res + acc * (mm - res)
        if below:
            if res > l[i]:
                first, below, res, mm, acc = True, False, max(h[i], mm), l[i], start
        elif res < h[i]:
            first, below, res, mm, acc = True, True, min(l[i], mm), h[i], start
        if not first:
            if below and h[i] > mm:
                mm, acc = h[i], min(acc + inc, mx)
            elif not below and l[i] < mm:
                mm, acc = l[i], min(acc + inc, mx)
        if below:
            res = min(res, l[i - 1], l[i - 2]) if i > 1 else min(res, l[i - 1])
        else:
            res = max(res, h[i - 1], h[i - 2]) if i > 1 else max(res, h[i - 1])
        out[i] = res
    return {"v": out}


def supertrend(b, n, mult):
    """ta.supertrend(factor, atrPeriod) по коду справочника Pine; up — линия при росте, dn — при падении."""
    h, l, c = b["h"], b["l"], b["c"]
    atr_ = rma(_tr(h, l, c), n)
    hl2 = (h + l) / 2
    up_b, lo_b, a = (hl2 + mult * atr_).tolist(), (hl2 - mult * atr_).tolist(), atr_.tolist()
    cs = c.tolist()
    N = len(c)
    up, dn = np.full(N, NAN), np.full(N, NAN)
    pu = pl = 0.0  # nz(band[1])
    pst = NAN
    for i in range(N):
        u, d = up_b[i], lo_b[i]
        if u != u:
            pu = pl = 0.0
            continue
        d = d if d > pl or cs[i - 1] < pl else pl
        u = u if u < pu or cs[i - 1] > pu else pu
        if i == 0 or a[i - 1] != a[i - 1]:
            dr = 1
        elif pst == pu:
            dr = -1 if cs[i] > u else 1
        else:
            dr = 1 if cs[i] < d else -1
        pst = d if dr == -1 else u
        (up if dr == -1 else dn)[i] = pst
        pu, pl = u, d
    return {"up": up, "dn": dn}


def vwap(b):
    bars = Bars()
    bars.n = len(b["c"])
    bars._a = {k: b[k] for k in "tohlcv"}
    out = np.full(bars.n, NAN)
    if bars.n:
        vwap_into(bars, out)
    return {"v": out}


def bbands(b, n, k):
    mid, sd = sma(b["c"], n), stdev(b["c"], n)
    return {"up": mid + k * sd, "mid": mid, "low": mid - k * sd}


def keltner(b, n, mult, atr_n):
    mid = ema(b["c"], n)
    atr = rma(_tr(b["h"], b["l"], b["c"]), atr_n)
    return {"up": mid + mult * atr, "mid": mid, "low": mid - mult * atr}


def donchian(b, n):
    up, low = hh(b["h"], n), ll(b["l"], n)
    return {"up": up, "mid": (up + low) / 2, "low": low}


def adx(b, n, smooth):
    """Индикатор DMI TradingView: +DI/−DI = 100·rma(±DM)/rma(ta.tr) с fixnan, ADX = 100·rma(|+DI−−DI|/сумма)."""
    h, l, c = b["h"], b["l"], b["c"]
    N = len(c)
    up, dw = np.full(N, NAN), np.full(N, NAN)
    up[1:], dw[1:] = np.diff(h), -np.diff(l)
    with np.errstate(invalid="ignore"):
        pdm = np.where(np.isnan(up), NAN, np.where((up > dw) & (up > 0), up, 0.0))
        mdm = np.where(np.isnan(dw), NAN, np.where((dw > up) & (dw > 0), dw, 0.0))
    tr = rma(_tr(h, l, c, handle_na=False), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = _fixnan(np.where(tr == 0, NAN, 100 * rma(pdm, n) / tr))
        mdi = _fixnan(np.where(tr == 0, NAN, 100 * rma(mdm, n) / tr))
        sm = pdi + mdi
        dx = np.abs(pdi - mdi) / np.where(sm == 0, 1, sm)
    return {"adx": 100 * rma(dx, smooth), "pdi": pdi, "mdi": mdi}


def rsi(b, n):
    from .series import rsi_into

    N = len(b["c"])
    out, up, dn = np.empty(N), np.empty(N), np.empty(N)
    rsi_into(b["c"], n, out, up, dn)
    return {"v": out}


def stoch(b, k, smooth, d):
    sk = sma(_stoch(b["c"], b["h"], b["l"], k), smooth)
    return {"k": sk, "d": sma(sk, d)}


def stochrsi(b, n, m, k, d):
    r = rsi(b, n)["v"]
    hi, lo = hh(r, m), ll(r, m)
    fk = _ratio(r - lo, hi - lo)
    sk = sma(fk, k)
    return {"k": sk, "d": sma(sk, d)}


def macd(b, fast, slow, sig):
    line = ema(b["c"], fast) - ema(b["c"], slow)
    s = ema(line, sig)
    return {"macd": line, "signal": s, "hist": line - s}


def cci(b, n):
    tp = (b["h"] + b["l"] + b["c"]) / 3
    m = sma(tp, n)
    md = _windows(tp, n, lambda w, s, e: np.abs(w - m[s:e, None]).mean(axis=1))
    return {"v": _ratio(tp - m, 0.015 * md, 1.0)}


def willr(b, n):
    hi, lo = hh(b["h"], n), ll(b["l"], n)
    return {"v": _ratio(hi - b["c"], hi - lo, -100.0)}


def mom(b, n):
    return {"v": b["c"] - _shift(b["c"], n)}


def roc(b, n):
    p = _shift(b["c"], n)
    return {"v": _ratio(b["c"] - p, p)}


def ao(b, fast, slow):
    hl2 = (b["h"] + b["l"]) / 2
    return {"v": sma(hl2, fast) - sma(hl2, slow)}


def atr(b, n):
    return {"v": rma(_tr(b["h"], b["l"], b["c"]), n)}


def std(b, n):
    return {"v": stdev(b["c"], n)}


def obv(b):
    """ta.obv = ta.cum(sign(change(close))·volume): с первой свечи 0."""
    c, v = b["c"], b["v"]
    step = np.sign(np.diff(c)) * v[1:]
    return {"v": np.concatenate([[0.0], np.cumsum(step)]) if len(c) else np.empty(0)}


def mfi(b, n):
    """ta.mfi(hlc3, n) по коду справочника Pine: у первой свечи change = na, сравнения с na ложны — её поток
    входит и в upper, и в lower; нет «падения» в окне — upper/lower не определено (NaN), как в Pine."""
    tp = (b["h"] + b["l"] + b["c"]) / 3
    mf = tp * b["v"]
    d = np.concatenate([[NAN], np.diff(tp)])
    with np.errstate(invalid="ignore"):
        pos = np.where(d <= 0, 0.0, mf)
        neg = np.where(d >= 0, 0.0, mf)
    ps, ns = sma(pos, n) * n, sma(neg, n) * n
    with np.errstate(divide="ignore", invalid="ignore"):
        return {"v": np.where(ns == 0, NAN, 100.0 - 100.0 / (1.0 + ps / np.where(ns == 0, 1, ns)))}


def _mfv(b):
    h, l, c = b["h"], b["l"], b["c"]
    return _ratio((c - l) - (h - c), h - l, 1.0) * b["v"]


def cmf(b, n):
    return {"v": _ratio(sma(_mfv(b), n), sma(b["v"], n), 1.0)}


def ad(b):
    return {"v": np.cumsum(_mfv(b))}


def vp(b, rows):
    return {}  # профиль объёма видимого диапазона считает вид (зависит от того, что на экране)


# --- I1: стандартные индикаторы StrategyService, по формулам TradingView (встроенные или открытые скрипты Pine) ---
def _div(a, b):
    """Деление Pine: на ноль — na."""
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(b == 0, NAN, a / np.where(b == 0, 1, b))


def smma(b, n):
    """Smoothed MA TradingView: старт — SMA, дальше (smma[1]·(n−1) + src)/n — то же, что ta.rma."""
    return {"v": rma(b["c"], n)}


def zlema(b, n):
    """ZLEMA (Ehlers): ta.ema(src + (src − src[lag]), n), lag = floor((n − 1)/2)."""
    c = b["c"]
    return {"v": ema(2 * c - _shift(c, (n - 1) // 2), n)}


def kama(b, n, fast, slow):
    """KAMA (Kaufman, скрипт Pine everget): er = |change(src, n)| / sum(|change(src)|, n),
    alpha = (er·(2/(fast+1) − 2/(slow+1)) + 2/(slow+1))², kama = alpha·src + (1 − alpha)·nz(kama[1], src)."""
    c = b["c"]
    N = len(c)
    out = np.full(N, NAN)
    if N <= n:
        return {"v": out}
    vol = sma(np.abs(np.diff(c, prepend=NAN)), n) * n
    with np.errstate(divide="ignore", invalid="ignore"):
        er = np.where(vol == 0, 0.0, np.abs(c - _shift(c, n)) / np.where(vol == 0, 1, vol))
    fs, ss = 2 / (fast + 1), 2 / (slow + 1)
    al = ((er * (fs - ss) + ss) ** 2).tolist()
    cs = c.tolist()
    y = cs[n]
    out[n] = y
    for i in range(n + 1, N):
        y = al[i] * cs[i] + (1 - al[i]) * y
        out[i] = y
    return {"v": out}


def t3(b, n, vf):
    """T3 Тиллсона: шесть ta.ema подряд, c1·e6 + c2·e5 + c3·e4 + c4·e3."""
    e = [b["c"]]
    for _ in range(6):
        e.append(ema(e[-1], n))
    a2, a3 = vf * vf, vf ** 3
    return {"v": -a3 * e[6] + (3 * a2 + 3 * a3) * e[5] + (-6 * a2 - 3 * vf - 3 * a3) * e[4]
            + (1 + 3 * vf + a3 + 3 * a2) * e[3]}


def _fit(x, n):
    """Прямая МНК по окну n: (значение на конце окна, наклон, σ остатков с делителем n − 1)."""
    k = np.arange(n, dtype=float) - (n - 1) / 2
    kk = max((k * k).sum(), 1e-300)

    def f(w, s, e):
        m = w.mean(axis=1)
        sl = (w - m[:, None]) @ k / kk
        res = w - m[:, None] - sl[:, None] * k
        return np.stack([m + sl * (n - 1) / 2, sl, np.sqrt((res * res).sum(axis=1) / max(1, n - 1))], axis=1)

    out = np.full((len(x), 3), NAN)
    for s in range(n - 1, len(x), CHUNK):
        e = min(len(x), s + CHUNK)
        out[s:e] = f(np.lib.stride_tricks.sliding_window_view(x[s - n + 1:e], n), s, e)
    return out.T


def lsma(b, n, off):
    """Least Squares MA = ta.linreg(src, n, offset): intercept + slope·(n − 1 − offset)."""
    end, sl, _ = _fit(b["c"], n)
    return {"v": end - sl * off}


def linreg(b, n, dev):
    """Linear Regression Channel TradingView: середина — ta.linreg на текущей свече, ширина — dev·σ остатков
    (делитель n − 1). TradingView рисует канал только по последним n свечам; здесь — его правый конец на каждой свече."""
    mid, _, sd = _fit(b["c"], n)
    return {"up": mid + dev * sd, "mid": mid, "low": mid - dev * sd}


def vwma(b, n):
    return {"v": _div(sma(b["c"] * b["v"], n), sma(b["v"], n))}


def trima(b, n):
    """Треугольная MA: SMA от SMA, окна n//2 + 1 и (n + 1)//2 — вместе ровно n свечей."""
    return {"v": sma(sma(b["c"], n // 2 + 1), (n + 1) // 2)}


def alma(b, n, off, sigma):
    """ta.alma(src, n, offset, sigma): вес exp(−(i − m)²/2s²), m = offset·(n − 1), s = n/sigma, i = 0 — старая свеча."""
    m, s = off * (n - 1), n / sigma
    w = np.exp(-((np.arange(n) - m) ** 2) / (2 * s * s))
    c = b["c"]
    out = np.full(len(c), NAN)
    if len(c) >= n:
        out[n - 1:] = np.convolve(c, w[::-1], "valid") / w.sum()
    return {"v": out}


def mcginley(b, n):
    """McGinley Dynamic TradingView: старт — ta.ema, дальше mg[1] + (src − mg[1]) / (n·(src/mg[1])⁴)."""
    c = b["c"]
    out = ema(c, n)
    f = _first(out)
    cs = c.tolist()
    if f < len(c):
        y = out[f]
        for i in range(f + 1, len(c)):
            y = y + (cs[i] - y) / (n * (cs[i] / y) ** 4)
            out[i] = y
    return {"v": out}


def chandelier(b, n, mult, use_close):
    """Chandelier Exit (скрипт Pine everget): стопы от ta.highest/ta.lowest(close или high/low, n) ∓ mult·ta.atr(n),
    подтягиваются, пока close[1] за стопом; long — линия при dir = 1, short — при dir = −1."""
    h, l, c = b["h"], b["l"], b["c"]
    a = mult * rma(_tr(h, l, c), n)
    ls = ((hh(c, n) if use_close else hh(h, n)) - a).tolist()
    ss = ((ll(c, n) if use_close else ll(l, n)) + a).tolist()
    cs = c.tolist()
    N = len(c)
    lo, sh = np.full(N, NAN), np.full(N, NAN)
    pl = ps = NAN
    d = 1
    for i in range(N):
        lp = ls[i] if pl != pl else pl  # nz(longStop[1], longStop)
        sp = ss[i] if ps != ps else ps
        x, y = ls[i], ss[i]
        if i and cs[i - 1] > lp:
            x = max(x, lp)
        if i and cs[i - 1] < sp:
            y = min(y, sp)
        d = 1 if cs[i] > sp else -1 if cs[i] < lp else d
        if d == 1:
            lo[i] = x
        else:
            sh[i] = y
        pl, ps = x, y
    return {"long_stop": lo, "short_stop": sh}


def utbot(b, mult, n):
    """UT Bot Alerts (скрипт Pine QuantNomad), источник close: стоп от ATR, разворот при пересечении."""
    c = b["c"]
    loss = (mult * rma(_tr(b["h"], b["l"], c), n)).tolist()
    cs = c.tolist()
    out = np.full(len(c), NAN)
    p = 0.0  # nz(stop[1], 0)
    for i in range(len(c)):
        x, nl = cs[i], loss[i]
        if nl != nl:
            p = 0.0
            continue
        x1 = cs[i - 1] if i else NAN
        if x > p and x1 > p:
            p = max(p, x - nl)
        elif x < p and x1 < p:
            p = min(p, x + nl)
        else:
            p = x - nl if x > p else x + nl
        out[i] = p
    return {"v": out}


def heikin(b):
    """Heikin Ashi: close = ohlc4, open = (open[1] + close[1])/2, старт — (open + close)/2."""
    hc = (b["o"] + b["h"] + b["l"] + b["c"]) / 4
    ho = np.full(len(hc), NAN)
    if len(hc):
        ho[0] = (b["o"][0] + b["c"][0]) / 2
        ho[1:] = _rec(0.5, 0.5 * hc[:-1], ho[0])
    return {"ha_open": ho, "ha_close": hc}


def pivots(b):
    """Pivot Points Standard TradingView, Traditional, период — сутки UTC: уровни по high/low/close прошлых суток.
    Первые сутки ряда — без уровней.
    shortcut: если история начата не с 00:00, вторые сутки считаются от неполных первых (TradingView берёт дневную свечу
    целиком); досчёт хвоста всегда начинается с 00:00 прошлых суток, поэтому на свежих свечах уровни точные."""
    t = b["t"]
    N = len(t)
    keys = ("p", "r1", "s1", "r2", "s2", "r3", "s3")
    out = {k: np.full(N, NAN) for k in keys}
    if not N:
        return out
    day = (t // DAY_MS).astype(np.int64)
    st = np.flatnonzero(np.diff(day, prepend=day[0] - 1))
    H, L = np.maximum.reduceat(b["h"], st), np.minimum.reduceat(b["l"], st)
    C = b["c"][np.append(st[1:], N) - 1]
    P = (H + L + C) / 3
    lv = {"p": P, "r1": 2 * P - L, "s1": 2 * P - H, "r2": P + (H - L), "s2": P - (H - L),
          "r3": H + 2 * (P - L), "s3": L - 2 * (H - P)}
    for k in range(1, len(st)):
        e = st[k + 1] if k + 1 < len(st) else N
        for key in keys:
            out[key][st[k]:e] = lv[key][k - 1]
    return out


def aroon(b, n):
    """Aroon TradingView: 100·(ta.highestbars(high, n + 1) + n)/n; при равных экстремумах — ближайшая свеча."""
    def pos(x, f):
        return 100 * _windows(x, n + 1, lambda w, s, e: n - f(w[:, ::-1], axis=1)) / n
    return {"up": pos(b["h"], np.argmax), "down": pos(b["l"], np.argmin)}


def ppo(b, short, long_, exp):
    """Price Oscillator (PPO) TradingView: (ma(short) − ma(long))/ma(long)·100, ma — SMA или EMA (exp = 1)."""
    f = ema if exp else sma
    lo = f(b["c"], long_)
    return {"v": _div(f(b["c"], short) - lo, lo) * 100}


def tsi(b, long_, short, sig):
    """True Strength Index TradingView: 100·ema(ema(pc, long), short)/ema(ema(|pc|, long), short), сигнал — ema."""
    pc = np.diff(b["c"], prepend=NAN)
    v = 100 * _div(ema(ema(pc, long_), short), ema(ema(np.abs(pc), long_), short))
    return {"tsi": v, "signal": ema(v, sig)}


def fisher(b, n):
    """Fisher Transform TradingView по hl2; trigger = fisher[1]."""
    hl = (b["h"] + b["l"]) / 2
    hi, lo = hh(hl, n), ll(hl, n)
    raw = _div(hl - lo, hi - lo).tolist()
    N = len(hl)
    out = np.full(N, NAN)
    v = f = NAN
    for i in range(N):
        x = raw[i]
        x = NAN if x != x else 0.66 * (x - 0.5) + 0.67 * (0.0 if v != v else v)
        v = 0.999 if x > 0.99 else -0.999 if x < -0.99 else x
        f = NAN if v != v else 0.5 * math.log((1 + v) / (1 - v)) + 0.5 * (0.0 if f != f else f)
        out[i] = f
    return {"fisher": out, "trigger": _shift(out, 1)}


def stc(b, fast, slow, cycle, factor):
    """Schaff Trend Cycle (скрипт Pine «STC Indicator — A Better MACD [SHK]»): два стохастика от MACD со
    сглаживанием factor; переменные var — с первой свечи (до прогрева MACD — нули, как на графике TradingView)."""
    m = ema(b["c"], fast) - ema(b["c"], slow)
    lo = ll(m, cycle)
    rg = (hh(m, cycle) - lo).tolist()
    m, lo = m.tolist(), lo.tolist()
    N = len(m)
    out = np.full(N, NAN)
    c5 = d1 = d6 = e5 = 0.0
    dq: list[float] = []
    for i in range(N):
        c5 = (m[i] - lo[i]) / rg[i] * 100 if rg[i] > 0 else c5
        d1 = c5 if i == 0 else d1 + factor * (c5 - d1)
        dq.append(d1)
        if len(dq) > cycle:
            dq.pop(0)
        if len(dq) == cycle:
            dl = min(dq)
            dr = max(dq) - dl
            d6 = (d1 - dl) / dr * 100 if dr > 0 else d6
        e5 = d6 if i == 0 else e5 + factor * (d6 - e5)
        out[i] = e5
    return {"v": out}


def wavetrend(b, n1, n2):
    """WaveTrend (скрипт Pine LazyBear): ci = (hlc3 − esa)/(0.015·ema(|hlc3 − esa|)), wt1 = ema(ci, n2), wt2 = sma(wt1, 4)."""
    ap = (b["h"] + b["l"] + b["c"]) / 3
    esa = ema(ap, n1)
    w1 = ema(_div(ap - esa, 0.015 * ema(np.abs(ap - esa), n1)), n2)
    return {"wt1": w1, "wt2": sma(w1, 4)}


def zscore(b, n):
    """Z-оценка цены: (close − ta.sma)/ta.stdev (отклонение по совокупности, как ta.stdev)."""
    return {"v": _div(b["c"] - sma(b["c"], n), stdev(b["c"], n))}


def chaikin_vol(b, n, roc_n):
    """Chaikin Volatility: ta.roc(ta.ema(high − low, n), roc_n)."""
    e = ema(b["h"] - b["l"], n)
    p = _shift(e, roc_n)
    return {"v": 100 * _div(e - p, p)}


def volume(b, n):
    return {"v": b["v"].copy(), "ma": sma(b["v"], n)}


def eom(b, n, div):
    """Ease of Movement TradingView: ta.sma(div·ta.change(hl2)·(high − low)/volume, n).
    shortcut: нулевой объём даёт na и выпадает из окна SMA целиком (Pine пропустил бы только эту свечу) — редкость на биржах."""
    hl = (b["h"] + b["l"]) / 2
    return {"v": sma(_div(div * np.diff(hl, prepend=NAN) * (b["h"] - b["l"]), b["v"]), n)}


# --- реестр ---
# p: ключ → (подпись, по умолчанию, мин, макс); o: выход → (цвет, стиль: line | dash | dots | hist)
LIME, ORANGE, BLUE, PINK, CYAN, VIOLET, GREY = "#c8f542", "#f5a524", "#1e90ff", "#e879f9", "#22d3ee", "#a78bfa", "#94a3b8"
UPC, DNC = "#17c964", "#f31260"
N = ("n", 20, 2, 500)
N9 = ("n", 9, 2, 500)  # скользящие средние TradingView по умолчанию — 9


def _S(name, group, pane, fn, p=(), o=(("v", LIME, "line"),), levels=(), rng=None, back=0, cum=False, day=False):
    return {"name": name, "group": group, "pane": pane, "fn": fn, "p": [dict(zip(("k", "d", "min", "max"), x)) for x in p],
            "o": [dict(zip(("k", "c", "s"), x)) for x in o], "levels": list(levels), "rng": rng, "back": back, "cum": cum, "day": day}


STUDIES = {
    "sma": _S("SMA", "trend", "main", _ma("sma"), [N9], [("v", GREY, "line")]),
    "ema": _S("EMA", "trend", "main", _ma("ema"), [N9]),
    "wma": _S("WMA", "trend", "main", _ma("wma"), [N9], [("v", ORANGE, "line")]),
    "dema": _S("DEMA", "trend", "main", dema, [N9], [("v", BLUE, "line")]),
    "tema": _S("TEMA", "trend", "main", tema, [N9], [("v", PINK, "line")]),
    "hma": _S("HMA", "trend", "main", hma, [N9], [("v", CYAN, "line")]),
    "ichimoku": _S("Ichimoku", "trend", "main", ichimoku, [("tenkan", 9, 2, 200), ("kijun", 26, 2, 200), ("senkou", 52, 2, 400),
                                                     ("disp", 26, 1, 200)],
                   [("tenkan", BLUE, "line"), ("kijun", "#ef4444", "line"), ("spanA", UPC, "dash"), ("spanB", DNC, "dash"),
                    ("chikou", GREY, "line")], back="disp"),
    "psar": _S("Parabolic SAR", "trend", "main", psar, [("step", 0.02, 0.001, 0.5), ("inc", 0.02, 0.001, 0.5),
                                                                  ("max", 0.2, 0.01, 1)],
               [("v", ORANGE, "dots")]),
    "supertrend": _S("SuperTrend", "trend", "main", supertrend, [("n", 10, 2, 200), ("mult", 3.0, 0.5, 10)],
                     [("up", UPC, "line"), ("dn", DNC, "line")]),
    "vwap": _S("VWAP", "volume", "main", vwap, [], [("v", CYAN, "line")], day=True),
    "bb": _S("Bollinger", "volatility", "main", bbands, [N, ("k", 2.0, 0.5, 5)],
             [("up", "#64748b", "dash"), ("mid", "#64748b", "line"), ("low", "#64748b", "dash")]),
    "keltner": _S("Keltner", "volatility", "main", keltner, [N, ("mult", 2.0, 0.5, 5), ("atr", 10, 2, 200)],
                  [("up", VIOLET, "dash"), ("mid", VIOLET, "line"), ("low", VIOLET, "dash")]),
    "donchian": _S("Donchian", "volatility", "main", donchian, [N],
                   [("up", BLUE, "line"), ("mid", BLUE, "dash"), ("low", BLUE, "line")]),
    "vp": _S("Volume Profile", "volume", "main", vp, [("rows", 24, 8, 100)], [("v", "#64748b", "hist")]),
    "rsi": _S("RSI", "osc", "sub", rsi, [("n", 14, 2, 200)], [("v", VIOLET, "line")], (30, 70), (0, 100)),
    "stoch": _S("Stochastic", "osc", "sub", stoch, [("k", 14, 2, 200), ("smooth", 3, 1, 50), ("d", 3, 1, 50)],
                [("k", BLUE, "line"), ("d", ORANGE, "line")], (20, 80), (0, 100)),
    "stochrsi": _S("Stoch RSI", "osc", "sub", stochrsi, [("n", 14, 2, 200), ("m", 14, 2, 200), ("k", 3, 1, 50), ("d", 3, 1, 50)],
                   [("k", BLUE, "line"), ("d", ORANGE, "line")], (20, 80), (0, 100)),
    "macd": _S("MACD", "osc", "sub", macd, [("fast", 12, 2, 200), ("slow", 26, 2, 400), ("signal", 9, 2, 100)],
               [("hist", GREY, "hist"), ("macd", BLUE, "line"), ("signal", ORANGE, "line")], (0,)),
    "cci": _S("CCI", "osc", "sub", cci, [N], [("v", CYAN, "line")], (-100, 100)),
    "willr": _S("Williams %R", "osc", "sub", willr, [("n", 14, 2, 200)], [("v", PINK, "line")], (-80, -20), (-100, 0)),
    "mom": _S("Momentum", "osc", "sub", mom, [("n", 10, 1, 200)], [("v", LIME, "line")], (0,)),
    "roc": _S("ROC", "osc", "sub", roc, [("n", 9, 1, 200)], [("v", ORANGE, "line")], (0,)),
    "ao": _S("Awesome", "osc", "sub", ao, [("fast", 5, 2, 100), ("slow", 34, 3, 200)], [("v", GREY, "hist")], (0,)),
    "adx": _S("ADX / DMI", "trend", "sub", adx, [("n", 14, 2, 200), ("smooth", 14, 1, 200)],
              [("adx", "#e2e8f0", "line"), ("pdi", UPC, "line"), ("mdi", DNC, "line")], (25,)),
    "atr": _S("ATR", "volatility", "sub", atr, [("n", 14, 2, 200)], [("v", ORANGE, "line")]),
    "std": _S("StdDev", "volatility", "sub", std, [N], [("v", BLUE, "line")]),
    "obv": _S("OBV", "volume", "sub", obv, [], [("v", CYAN, "line")], cum=True),
    "mfi": _S("MFI", "volume", "sub", mfi, [("n", 14, 2, 200)], [("v", LIME, "line")], (20, 80), (0, 100)),
    "cmf": _S("CMF", "volume", "sub", cmf, [N], [("v", UPC, "line")], (0,)),
    "ad": _S("A/D", "volume", "sub", ad, [], [("v", PINK, "line")], cum=True),
    # I1: перенесены из StrategyService, параметры по умолчанию — как у TradingView (у открытых скриптов — как в скрипте)
    "smma": _S("SMMA", "trend", "main", smma, [("n", 7, 2, 500)], [("v", VIOLET, "line")]),
    "zlema": _S("ZLEMA", "trend", "main", zlema, [N], [("v", CYAN, "line")]),
    "kama": _S("KAMA", "trend", "main", kama, [("n", 10, 2, 500), ("fast", 2, 1, 100), ("slow", 30, 2, 500)],
               [("v", ORANGE, "line")]),
    "t3": _S("T3", "trend", "main", t3, [("n", 5, 2, 200), ("vf", 0.7, 0, 1)], [("v", PINK, "line")]),
    "lsma": _S("LSMA", "trend", "main", lsma, [("n", 25, 2, 500), ("offset", 0, 0, 100)], [("v", BLUE, "line")]),
    "vwma": _S("VWMA", "trend", "main", vwma, [N], [("v", CYAN, "line")]),
    "trima": _S("TRIMA", "trend", "main", trima, [N], [("v", GREY, "line")]),
    "alma": _S("ALMA", "trend", "main", alma, [N9, ("offset", 0.85, 0, 1), ("sigma", 6.0, 0.5, 50)], [("v", LIME, "line")]),
    "mcginley": _S("McGinley Dynamic", "trend", "main", mcginley, [("n", 14, 2, 500)], [("v", ORANGE, "line")]),
    "linreg": _S("Linear Regression Channel", "trend", "main", linreg, [("n", 100, 2, 1000), ("dev", 2.0, 0.1, 10)],
                 [("up", BLUE, "dash"), ("mid", "#ef4444", "line"), ("low", BLUE, "dash")]),
    "chandelier": _S("Chandelier Exit", "trend", "main", chandelier, [("n", 22, 2, 200), ("mult", 3.0, 0.5, 10),
                                                                      ("use_close", 1, 0, 1)],
                     [("long_stop", UPC, "line"), ("short_stop", DNC, "line")]),
    "utbot": _S("UT Bot", "trend", "main", utbot, [("mult", 1.0, 0.1, 20), ("n", 10, 1, 200)], [("v", ORANGE, "line")]),
    "heikin": _S("Heikin Ashi", "trend", "main", heikin, [], [("ha_open", ORANGE, "line"), ("ha_close", CYAN, "line")]),
    "pivots": _S("Pivot Points", "trend", "main", pivots, [],
                 [("p", ORANGE, "dots"), ("r1", DNC, "dots"), ("s1", UPC, "dots"), ("r2", DNC, "dots"), ("s2", UPC, "dots"),
                  ("r3", DNC, "dots"), ("s3", UPC, "dots")], day=2),
    "aroon": _S("Aroon", "trend", "sub", aroon, [("n", 14, 2, 200)], [("up", ORANGE, "line"), ("down", BLUE, "line")],
                rng=(0, 100)),
    "ppo": _S("Price Oscillator", "osc", "sub", ppo, [("fast", 10, 2, 200), ("slow", 21, 2, 400), ("exp", 0, 0, 1)],
              [("v", CYAN, "line")], (0,)),
    "tsi": _S("TSI", "osc", "sub", tsi, [("slow", 25, 2, 200), ("fast", 13, 2, 200), ("signal", 13, 1, 100)],
              [("tsi", BLUE, "line"), ("signal", "#ef4444", "line")], (0,)),
    "fisher": _S("Fisher Transform", "osc", "sub", fisher, [N9], [("fisher", BLUE, "line"), ("trigger", ORANGE, "line")],
                 (-1.5, -0.75, 0.75, 1.5)),
    "stc": _S("Schaff Trend Cycle", "osc", "sub", stc, [("fast", 23, 2, 200), ("slow", 50, 2, 400), ("cycle", 10, 2, 200),
                                                       ("factor", 0.5, 0.01, 1)],
              [("v", LIME, "line")], (25, 75), (0, 100)),
    "wavetrend": _S("WaveTrend", "osc", "sub", wavetrend, [("n1", 10, 2, 200), ("n2", 21, 2, 200)],
                    [("wt1", UPC, "line"), ("wt2", DNC, "dash")], (-60, -53, 53, 60)),
    "zscore": _S("Z-Score", "osc", "sub", zscore, [N], [("v", VIOLET, "line")], (-2, 0, 2)),
    "chaikinvol": _S("Chaikin Volatility", "volatility", "sub", chaikin_vol, [("n", 10, 2, 200), ("roc_n", 10, 1, 200)],
                     [("v", ORANGE, "line")], (0,)),
    "volume": _S("Volume", "volume", "sub", volume, [N], [("v", GREY, "hist"), ("ma", BLUE, "line")]),
    "eom": _S("Ease of Movement", "volume", "sub", eom, [("n", 14, 1, 200), ("div", 10000.0, 1, 1e12)], [("v", LIME, "line")],
              (0,)),
}
GROUPS = ("trend", "osc", "volatility", "volume")
MAX_ITEMS = 16


def params(item: dict) -> dict:
    """Параметры элемента в границах реестра (кривые значения из настроек — к умолчанию)."""
    s = STUDIES[item["id"]]
    out = {}
    for p in s["p"]:
        v = (item.get("p") or {}).get(p["k"], p["d"])
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = p["d"]
        v = min(p["max"], max(p["min"], v))
        out[p["k"]] = int(round(v)) if isinstance(p["d"], int) else v
    return out


def norm(item: dict) -> dict | None:
    """Элемент настроек: id, параметры, цвета выходов, уровни. Неизвестный id — None."""
    s = STUDIES.get(item.get("id"))
    if not s:
        return None
    cols = list(item.get("c") or [])
    cols = [cols[i] if i < len(cols) and isinstance(cols[i], str) else o["c"] for i, o in enumerate(s["o"])]
    lv = item.get("lv", s["levels"])
    try:
        lv = [float(x) for x in lv][:4]
    except (TypeError, ValueError):
        lv = list(s["levels"])
    return {"id": item["id"], "p": params(item), "c": cols, "lv": lv}


def label(item: dict) -> str:
    s = STUDIES[item["id"]]
    ps = [f"{v:g}" for v in item["p"].values()]
    return s["name"] + (" " + ", ".join(ps) if ps else "")


def warm(item: dict) -> int:
    """Свечей до изменённой для точного/сошедшегося хвоста: окна — точно, EMA и Уайлдер сходятся за запас."""
    ints = [v for v in item["p"].values() if isinstance(v, int)]
    return max(300, 30 * max(ints, default=0))  # Уайлдер: (1 − 1/n)^(30n) ≈ e^−30


class Calc:
    """Ряды выбранных индикаторов: ключи «номер.выход» (0.v, 2.macd …)."""

    def __init__(self, items: list[dict]) -> None:
        self.items = items
        self.a: dict[str, np.ndarray] = {}
        self.n = 0

    def full(self, bars: Bars) -> None:
        self.a, self.n = {}, 0
        self.tail(bars, 0)

    def tail(self, bars: Bars, start: int) -> None:
        """Пересчёт с индекса start (до него значения верны). start < 0 — ничего не изменилось."""
        if start < 0:
            return
        n = len(bars)
        start = max(0, min(start, self.n, n))
        if n and start >= n:  # с конца — пересчитывать нечего (пустые свечи — буферы всё равно создаются)
            self.n = n
            return
        cols = {k: getattr(bars, k) for k in "tohlcv"}
        for j, it in enumerate(self.items):
            s = STUDIES[it["id"]]
            if s["fn"] is None:  # свой индикатор: считает отдельный процесс (put), здесь — только место под новые свечи
                for o in s["o"]:
                    self._buf(f"{j}.{o['k']}", n)
                continue
            back = it["p"][s["back"]] if isinstance(s["back"], str) else s["back"]
            i = max(0, start - back)  # Ichimoku: изменение свечи сдвигает чикоу назад
            s0 = 0 if i == 0 else max(0, i - back - warm(it))
            if s["day"] and i:  # VWAP копится с 00:00 UTC — хвост с начала дня; day = 2 (пивоты) — с начала прошлого
                s0 = int(np.searchsorted(cols["t"], (cols["t"][i] // DAY_MS - (s["day"] - 1)) * DAY_MS))
            res = s["fn"]({k: v[s0:n] for k, v in cols.items()}, *it["p"].values())  # порядок — как в реестре
            for k, v in res.items():
                buf = self._buf(f"{j}.{k}", n)
                seg = v[i - s0:]
                if s["cum"] and i > 0:  # накопительный: хвост от другого начала — сдвиг к прежнему значению
                    seg = seg + (buf[i - 1] - v[i - 1 - s0])
                buf[i:n] = seg
        self.n = n

    def _buf(self, key: str, n: int) -> np.ndarray:
        buf = self.a.get(key)
        if buf is None or len(buf) < n:
            nb = np.full(max(n, 1024, 2 * len(buf) if buf is not None else 0), NAN)
            if buf is not None:
                nb[:self.n] = buf[:self.n]
            self.a[key] = buf = nb
        return buf

    def put(self, j: int, outs: dict, off: int) -> None:
        """Ответ процесса своих индикаторов: значения с индекса свечи off (свечи могли прибавиться — обрезаем)."""
        for k, v in outs.items():
            buf = self._buf(f"{j}.{k}", self.n)
            m = max(0, min(len(v), self.n - off))
            buf[off:off + m] = v[:m]

    def get(self, key: str) -> np.ndarray | None:
        a = self.a.get(key)
        return None if a is None else a[:self.n]


def legacy(old: dict) -> list[dict]:
    """Настройки до M2 (ema/sma/vwap/bb/rsi/macd) → элементы реестра, с прежними цветами EMA."""
    ema_c = (LIME, ORANGE, BLUE, PINK)
    items = [{"id": "ema", "p": {"n": n}, "c": [ema_c[k % 4]]} for k, n in enumerate(old.get("ema") or [])]
    if old.get("smaOn"):
        items.append({"id": "sma", "p": {"n": old.get("sma", 50)}})
    for k in ("vwap", "bb", "rsi", "macd"):
        if old.get(k):
            items.append({"id": k})
    return [x for x in map(norm, items) if x]


DEFAULT = legacy({"ema": [9, 21], "vwap": True, "rsi": True})
__all__ = ["STUDIES", "GROUPS", "Calc", "norm", "label", "legacy", "DEFAULT", "MAX_ITEMS", "DAY_MS"]
