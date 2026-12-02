"""Эталон индикаторов — TradingView: код справочника Pine v6 («the same on pine») и исходники стандартных индикаторов
TradingView, переписанные построчно циклом на чистом Python (без numpy). na — None; na в источнике пропускается
(«calculates on the length quantity of non-na values»). Только для тестов."""
import math


def _ok(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def _div(a, b):
    """Деление Pine: на ноль или с na — na."""
    return None if not _ok(a) or not _ok(b) or b == 0 else a / b


def _lastn(x, i, n):
    """Последние n не-na значений до i включительно (или None, если их меньше n)."""
    out = []
    for j in range(i, -1, -1):
        if _ok(x[j]):
            out.append(x[j])
            if len(out) == n:
                return out
    return None


def sma(x, n):
    out = []
    for i in range(len(x)):
        w = _lastn(x, i, n) if _ok(x[i]) else None
        out.append(sum(w) / n if w else None)
    return out


def _rec(x, n, alpha, seed_sma):
    """pine_rma (seed_sma) / ta.ema: рекурсия по не-na значениям; до n-го не-na — na."""
    out, prev, cnt = [], None, 0
    for i in range(len(x)):
        if not _ok(x[i]):
            out.append(None)
            continue
        cnt += 1
        if prev is None:
            if cnt < n:
                out.append(None)
                continue
            prev = sum(_lastn(x, i, n)) / n if seed_sma else x[i]
        else:
            prev = alpha * x[i] + (1 - alpha) * prev
        out.append(prev)
    return out


def rma(x, n):
    return _rec(x, n, 1 / n, True)


def ema(x, n):
    # Справочник: EMA = alpha·src + (1−alpha)·EMA[1], alpha = 2/(n+1); pine_ema стартует с первого src.
    out, prev = [], None
    for xi in x:
        if not _ok(xi):
            out.append(None)
            continue
        prev = xi if prev is None else 2 / (n + 1) * xi + (1 - 2 / (n + 1)) * prev
        out.append(prev)
    return out


def wma(x, n):
    out = []
    for i in range(len(x)):
        w = _lastn(x, i, n) if _ok(x[i]) else None  # w[0] — текущая свеча
        out.append(sum(w[k] * (n - k) * n for k in range(n)) / sum((n - k) * n for k in range(n)) if w else None)
    return out


def _lin(a, x, b, y):
    return [None if not _ok(p) or not _ok(q) else a * p + b * q for p, q in zip(x, y)]


def hma(x, n):
    return wma(_lin(2, wma(x, n // 2), -1, wma(x, n)), int(math.floor(math.sqrt(n))))


def dema(x, n):
    e1 = ema(x, n)
    return _lin(2, e1, -1, ema(e1, n))


def tema(x, n):
    e1 = ema(x, n)
    e2 = ema(e1, n)
    e3 = ema(e2, n)
    return [None if None in (a, b, d) else 3 * a - 3 * b + d for a, b, d in zip(e1, e2, e3)]


def highest(x, n):
    return [max(x[i - n + 1:i + 1]) if i >= n - 1 else None for i in range(len(x))]


def lowest(x, n):
    return [min(x[i - n + 1:i + 1]) if i >= n - 1 else None for i in range(len(x))]


def tr(h, l, c, handle_na):
    out = []
    for i in range(len(c)):
        if i == 0:
            out.append(h[0] - l[0] if handle_na else None)
        else:
            out.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
    return out


def atr(h, l, c, n):
    return rma(tr(h, l, c, True), n)


def rsi(x, n):
    u = [None] + [max(x[i] - x[i - 1], 0) for i in range(1, len(x))]
    d = [None] + [max(x[i - 1] - x[i], 0) for i in range(1, len(x))]
    up, dn = rma(u, n), rma(d, n)
    out = []
    for a, b in zip(up, dn):  # стандартный индикатор RSI: down == 0 → 100, up == 0 → 0
        out.append(None if a is None else 100.0 if b == 0 else 0.0 if a == 0 else 100 - 100 / (1 + a / b))
    return out


def stoch(h, l, c, k, smooth, d):
    hh, ll = highest(h, k), lowest(l, k)
    raw = [None if hh[i] is None else _div(100 * (c[i] - ll[i]), hh[i] - ll[i]) for i in range(len(c))]
    kk = sma(raw, smooth)
    return kk, sma(kk, d)


def stochrsi(x, n, m, k, d):
    r = rsi(x, n)
    out = []
    for i in range(len(r)):
        w = _lastn(r, i, m) if _ok(r[i]) else None
        out.append(_div(100 * (r[i] - min(w)), max(w) - min(w)) if w else None)
    kk = sma(out, k)
    return kk, sma(kk, d)


def macd(x, fast, slow, sig):
    m = _lin(1, ema(x, fast), -1, ema(x, slow))
    s = ema(m, sig)
    return m, s, _lin(1, m, -1, s)


def cci(h, l, c, n):
    src = [(a + b + d) / 3 for a, b, d in zip(h, l, c)]
    ma = sma(src, n)
    out = []
    for i in range(len(src)):
        if ma[i] is None:
            out.append(None)
            continue
        dev = sum(abs(src[i - j] - ma[i]) for j in range(n)) / n  # ta.dev
        out.append(_div(src[i] - ma[i], 0.015 * dev))
    return out


def wpr(h, l, c, n):
    hh, ll = highest(h, n), lowest(l, n)
    return [None if hh[i] is None else _div(100 * (c[i] - hh[i]), hh[i] - ll[i]) for i in range(len(c))]


def mom(x, n):
    return [x[i] - x[i - n] if i >= n else None for i in range(len(x))]


def roc(x, n):
    return [_div(100 * (x[i] - x[i - n]), x[i - n]) if i >= n else None for i in range(len(x))]


def ao(h, l):
    hl2 = [(a + b) / 2 for a, b in zip(h, l)]
    return _lin(1, sma(hl2, 5), -1, sma(hl2, 34))


def stdev(x, n):
    ma = sma(x, n)
    return [None if ma[i] is None else math.sqrt(sum((x[i - j] - ma[i]) ** 2 for j in range(n)) / n) for i in range(len(x))]


def bb(x, n, mult):
    ma, sd = sma(x, n), stdev(x, n)
    return _lin(1, ma, mult, sd), ma, _lin(1, ma, -mult, sd)


def kc(h, l, c, n, mult, atr_n):
    # стандартный индикатор Keltner Channels: EMA, полосы — «Average True Range» с длиной ATR 10
    ma, a = ema(c, n), atr(h, l, c, atr_n)
    return ma, _lin(1, ma, mult, a), _lin(1, ma, -mult, a)


def donchian(h, l, n):
    up, low = highest(h, n), lowest(l, n)
    return up, [None if a is None else (a + b) / 2 for a, b in zip(up, low)], low


def obv(c, v):
    out, s = [], 0.0
    for i in range(len(c)):
        if i:  # ta.cum(math.sign(ta.change(close)) * volume): na на первой свече не прибавляется
            ch = c[i] - c[i - 1]
            s += (ch > 0) - (ch < 0) and math.copysign(v[i], ch) or 0.0
        out.append(s)
    return out


def mfi(h, l, c, v, n):
    src = [(a + b + d) / 3 for a, b, d in zip(h, l, c)]
    out = []
    for i in range(len(src)):
        if i < n - 1:
            out.append(None)
            continue
        up = lo = 0.0
        for j in range(i - n + 1, i + 1):
            ch = None if j == 0 else src[j] - src[j - 1]
            # (ta.change(src) <= 0 ? 0 : src): на первой свече change = na, сравнение с na ложно —
            # её поток попадает и в upper, и в lower
            up += 0.0 if (ch is not None and ch <= 0) else v[j] * src[j]
            lo += 0.0 if (ch is not None and ch >= 0) else v[j] * src[j]
        r = _div(up, lo)
        out.append(None if r is None else 100.0 - 100.0 / (1.0 + r))
    return out


def _mfv(h, l, c, v):
    return [0.0 if (c[i] == h[i] and c[i] == l[i]) or h[i] == l[i] else (2 * c[i] - l[i] - h[i]) / (h[i] - l[i]) * v[i]
            for i in range(len(c))]


def accdist(h, l, c, v):
    out, s = [], 0.0
    for x in _mfv(h, l, c, v):
        s += x
        out.append(s)
    return out


def cmf(h, l, c, v, n):
    m = _mfv(h, l, c, v)
    return [_div(sum(m[i - n + 1:i + 1]), sum(v[i - n + 1:i + 1])) if i >= n - 1 else None for i in range(len(c))]


def dmi(h, l, c, n, smooth):
    """Стандартный индикатор DMI TradingView (Directional Movement Index)."""
    N = len(c)
    pdm, mdm = [None], [None]
    for i in range(1, N):
        up, dn = h[i] - h[i - 1], -(l[i] - l[i - 1])
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
    trur = rma(tr(h, l, c, False), n)
    rp, rm = rma(pdm, n), rma(mdm, n)

    def fixnan(x):
        out, last = [], None
        for a in x:
            last = a if a is not None else last
            out.append(last)
        return out

    plus = fixnan([None if r is None else _div(100 * r, t) for r, t in zip(rp, trur)])
    minus = fixnan([None if r is None else _div(100 * r, t) for r, t in zip(rm, trur)])
    dx = [None if p is None or m is None else abs(p - m) / (1 if p + m == 0 else p + m) for p, m in zip(plus, minus)]
    adx = [None if x is None else 100 * x for x in rma(dx, smooth)]
    return plus, minus, adx


def ichimoku(h, l, c, conv, base, span_b, disp):
    """Стандартный индикатор Ichimoku Cloud: облако со сдвигом displacement − 1 вперёд, чикоу — назад."""
    N = len(c)

    def donch(n):
        hh, ll = highest(h, n), lowest(l, n)
        return [None if a is None else (a + b) / 2 for a, b in zip(hh, ll)]

    t, k, b2 = donch(conv), donch(base), donch(span_b)
    lead1 = [None if a is None or b is None else (a + b) / 2 for a, b in zip(t, k)]
    off = disp - 1
    sa = [None] * off + lead1[:N - off]
    sb = [None] * off + b2[:N - off]
    ch = c[off:] + [None] * off
    return t, k, sa, sb, ch


def sar(h, l, c, start, inc, mx):
    """pine_sar из справочника ta.sar, построчно."""
    out = []
    result = max_min = acceleration = None
    is_below = False
    for i in range(len(c)):
        first = False
        if i == 1:
            if c[1] > c[0]:
                is_below, max_min, result = True, h[1], l[0]
            else:
                is_below, max_min, result = False, l[1], h[0]
            first = True
            acceleration = start
        if result is None:
            out.append(None)
            continue
        result = result + acceleration * (max_min - result)
        if is_below:
            if result > l[i]:
                first, is_below = True, False
                result = max(h[i], max_min)
                max_min, acceleration = l[i], start
        else:
            if result < h[i]:
                first, is_below = True, True
                result = min(l[i], max_min)
                max_min, acceleration = h[i], start
        if not first:
            if is_below:
                if h[i] > max_min:
                    max_min, acceleration = h[i], min(acceleration + inc, mx)
            else:
                if l[i] < max_min:
                    max_min, acceleration = l[i], min(acceleration + inc, mx)
        if is_below:
            result = min(result, l[i - 1])
            if i > 1:
                result = min(result, l[i - 2])
        else:
            result = max(result, h[i - 1])
            if i > 1:
                result = max(result, h[i - 2])
        out.append(result)
    return out


def supertrend(h, l, c, factor, period):
    """pine_supertrend из справочника ta.supertrend: [значение, направление] (−1 — рост, 1 — падение)."""
    a = atr(h, l, c, period)
    lower_prev = upper_prev = None
    st_prev = None
    vals, dirs = [], []
    for i in range(len(c)):
        src = (h[i] + l[i]) / 2
        if a[i] is None:
            lower_prev = upper_prev = None
            st_prev = None
            vals.append(None), dirs.append(None)
            continue
        upper, lower = src + factor * a[i], src - factor * a[i]
        pl, pu = lower_prev or 0.0, upper_prev or 0.0  # nz()
        lower = lower if lower > pl or c[i - 1] < pl else pl
        upper = upper if upper < pu or c[i - 1] > pu else pu
        if i == 0 or a[i - 1] is None:
            d = 1
        elif st_prev == pu:
            d = -1 if c[i] > upper else 1
        else:
            d = 1 if c[i] < lower else -1
        st = lower if d == -1 else upper
        vals.append(st), dirs.append(d)
        lower_prev, upper_prev, st_prev = lower, upper, st
    return vals, dirs


# ---------- B3: эмулятор брокера strategy() — эталон бэктеста ----------
# Выгрузки «List of trades» TradingView у нас нет: эталон — ручной расчёт по семантике Pine (руководство «Strategies»,
# broker emulator): решение на закрытии свечи, рыночный ордер — open следующей; open ближе к high → O→H→L→C, иначе
# O→L→H→C; уровень, пройденный гэпом, — по open; strategy.entry против позиции разворачивает; pyramiding = 1.
# Отличие от TradingView по умолчанию (сознательно, LANG_v2 §3.3): комиссия всегда, проскальзывание в %.


def ema_tv(x, n):
    """ta.ema как на графике TradingView (сверено живьём, test_studies_tv.py): na до n-й свечи, старт — sma первых n."""
    out, prev = [], None
    for i in range(len(x)):
        if i < n - 1:
            out.append(None)
            continue
        prev = sum(x[:n]) / n if prev is None else 2 / (n + 1) * x[i] + (1 - 2 / (n + 1)) * prev
        out.append(prev)
    return out


def crossover(a, b, i):
    """ta.crossover: a > b и a[1] <= b[1]; na в любом из четырёх — false."""
    if i < 1 or None in (a[i], b[i], a[i - 1], b[i - 1]):
        return False
    return a[i] > b[i] and a[i - 1] <= b[i - 1]


def crossunder(a, b, i):
    if i < 1 or None in (a[i], b[i], a[i - 1], b[i - 1]):
        return False
    return a[i] < b[i] and a[i - 1] >= b[i - 1]


def strategy(t, o, h, l, c, decide, *, size, fee, slip=0.0, pessimistic=False):
    """Одна позиция (pyramiding = 1). decide(i, side) → None | ("long"|"short", стоп, тейк) | ("close",) на закрытии i;
    side — позиция после исполнений свечи i (1, −1, 0). Стоп/тейк: ("dist", d) — от цены входа, d со свечи сигнала;
    ("pct", p) — % от цены входа; None — нет. fee, slip — доли. → сделки [{side, t_in, p_in, t_out, p_out, exit, pnl}]."""
    out, pos, order = [], None, None

    def close(px, i, why):
        nonlocal pos
        s = pos["s"]
        pnl = s * pos["q"] * (px - pos["p"]) - fee * pos["q"] * (pos["p"] + px)
        out.append({"side": "long" if s > 0 else "short", "t_in": pos["t"], "p_in": pos["p"], "t_out": t[i],
                    "p_out": px, "exit": why, "pnl": pnl})
        pos = None

    def level(spec, p, s, kind):
        if spec is None or spec[1] is None:
            return None
        k = 1 if kind == "tp" else -1
        return p + k * s * spec[1] if spec[0] == "dist" else p * (1 + k * s * spec[1] / 100)

    for i in range(len(c)):
        if order is not None:
            if order[0] == "close":
                if pos:
                    close(o[i] * (1 - pos["s"] * slip), i, "rule")
            else:
                s = 1 if order[0] == "long" else -1
                if pos and pos["s"] == -s:
                    close(o[i] * (1 - pos["s"] * slip), i, "reverse")
                if not pos:
                    p = o[i] * (1 + s * slip)
                    # объём — cash / close свечи приказа (i − 1), как strategy.entry с default_qty_type=cash
                    pos = {"s": s, "p": p, "q": size / c[i - 1], "t": t[i],
                           "sl": level(order[1], p, s, "sl"), "tp": level(order[2], p, s, "tp")}
            order = None
        if pos:
            s, sl, tp = pos["s"], pos["sl"], pos["tp"]
            if pessimistic:
                path = [o[i], l[i], h[i], c[i]] if s > 0 else [o[i], h[i], l[i], c[i]]
            else:
                path = [o[i], h[i], l[i], c[i]] if h[i] - o[i] < o[i] - l[i] else [o[i], l[i], h[i], c[i]]
            if sl is not None and s * (o[i] - sl) <= 0:
                close(o[i] * (1 - s * slip), i, "sl")
            elif tp is not None and s * (o[i] - tp) >= 0:
                close(o[i], i, "tp")
            else:
                for a, b in zip(path, path[1:]):
                    if sl is not None and s * (a - sl) > 0 >= s * (b - sl):
                        close(sl * (1 - s * slip), i, "sl")
                        break
                    if tp is not None and s * (a - tp) < 0 <= s * (b - tp):
                        close(tp, i, "tp")
                        break
        order = decide(i, pos["s"] if pos else 0)
        if order and order[0] != "close" and pos and pos["s"] == (1 if order[0] == "long" else -1):
            order = None  # pyramiding = 1: повторный вход в ту же сторону игнорируется
    return out


# ---------- I1: индикаторы, перенесённые из StrategyService (встроенные TradingView и открытые скрипты Pine) ----------
# ta.ema как на графике TradingView (сверено живьём: na до n-го значения, старт — sma первых n), na в источнике пропускается.
def ema_s(x, n):
    return _rec(x, n, 2 / (n + 1), True)


def _nz(x, y=0.0):
    return x if _ok(x) else y


def change(x, k=1):
    return [x[i] - x[i - k] if i >= k and _ok(x[i]) and _ok(x[i - k]) else None for i in range(len(x))]


def smma(x, n):
    """«Smoothed Moving Average»: smma := na(smma[1]) ? ta.sma(src, len) : (smma[1]·(len − 1) + src)/len."""
    s, out = sma(x, n), []
    prev = None
    for i in range(len(x)):
        prev = s[i] if prev is None else (prev * (n - 1) + x[i]) / n
        out.append(prev)
    return out


def zlema(x, n):
    lag = (n - 1) // 2
    return ema_s([x[i] + (x[i] - x[i - lag]) if i >= lag else None for i in range(len(x))], n)


def kama(x, n, fast, slow):
    """Скрипт everget: kama := alpha·src + (1 − alpha)·nz(kama[1], src)."""
    mom = [abs(v) if _ok(v) else None for v in change(x, n)]
    d1 = [abs(v) if _ok(v) else None for v in change(x, 1)]
    out, prev = [], None
    fa, sa = 2 / (fast + 1), 2 / (slow + 1)
    for i in range(len(x)):
        w = _lastn(d1, i, n) if _ok(d1[i]) else None
        if not w or not _ok(mom[i]):
            out.append(None)
            continue
        vol = sum(w)
        er = mom[i] / vol if vol != 0 else 0
        a = (er * (fa - sa) + sa) ** 2
        prev = a * x[i] + (1 - a) * _nz(prev, x[i])
        out.append(prev)
    return out


def t3(x, n, vf):
    e1 = ema_s(x, n)
    e2 = ema_s(e1, n)
    e3 = ema_s(e2, n)
    e4 = ema_s(e3, n)
    e5 = ema_s(e4, n)
    e6 = ema_s(e5, n)
    c1, c2 = -vf ** 3, 3 * vf ** 2 + 3 * vf ** 3
    c3, c4 = -6 * vf ** 2 - 3 * vf - 3 * vf ** 3, 1 + 3 * vf + vf ** 3 + 3 * vf ** 2
    return [None if None in (a, b, d, f) else c1 * f + c2 * d + c3 * b + c4 * a for a, b, d, f in zip(e3, e4, e5, e6)]


def linreg(x, n, off):
    """Справочник Pine ta.linreg: intercept + slope·(length − 1 − offset), МНК по x = 0 … length − 1 (0 — старая)."""
    out = []
    for i in range(len(x)):
        if i < n - 1:
            out.append(None)
            continue
        ys = x[i - n + 1:i + 1]
        sx, sy = sum(range(n)), sum(ys)
        sxx, sxy = sum(k * k for k in range(n)), sum(k * y for k, y in enumerate(ys))
        den = n * sxx - sx * sx
        slope = (n * sxy - sx * sy) / den if den else 0.0
        out.append((sy - slope * sx) / n + slope * (n - 1 - off))
    return out


def linreg_channel(x, n, dev):
    """Стандартный «Linear Regression Channel» (calcSlope/calcDev): x = 1 — текущая свеча, intercept — значение линии
    на текущей свече, stdDev = sqrt(Σ(src − линия)²/(length − 1)); правый конец канала на каждой свече."""
    up, mid, low = [], [], []
    for i in range(len(x)):
        if i < n - 1:
            up.append(None), mid.append(None), low.append(None)
            continue
        sx = sy = sxx = sxy = 0.0
        for k in range(1, n + 1):
            v = x[i - (k - 1)]
            sx += k
            sy += v
            sxx += k * k
            sxy += k * v
        slope = (n * sxy - sx * sy) / (n * sxx - sx * sx)
        average = sy / n
        intercept = average - slope * sx / n + slope
        acc, val = 0.0, intercept
        for j in range(n):
            p = x[i - j] - val
            acc += p * p
            val += slope
        sd = math.sqrt(acc / max(1, n - 1))
        mid.append(intercept), up.append(intercept + dev * sd), low.append(intercept - dev * sd)
    return up, mid, low


def vwma(c, v, n):
    return [None if a is None else _div(a, b) for a, b in zip(sma([p * q for p, q in zip(c, v)], n), sma(v, n))]


def trima(x, n):
    return sma(sma(x, n // 2 + 1), (n + 1) // 2)


def alma(x, n, off, sigma):
    """Справочник Pine pine_alma (floor = false)."""
    m, s = off * (n - 1), n / sigma
    out = []
    for i in range(len(x)):
        if i < n - 1:
            out.append(None)
            continue
        norm = tot = 0.0
        for k in range(n):
            w = math.exp(-1 * (k - m) ** 2 / (2 * s ** 2))
            norm += w
            tot += x[i - (n - k - 1)] * w
        out.append(tot / norm)
    return out


def mcginley(x, n):
    e, out, prev = ema_s(x, n), [], None
    for i in range(len(x)):
        prev = e[i] if prev is None else prev + (x[i] - prev) / (n * (x[i] / prev) ** 4)
        out.append(prev)
    return out


def chandelier(h, l, c, n, mult, use_close):
    a = atr(h, l, c, n)
    hi, lo = highest(c if use_close else h, n), lowest(c if use_close else l, n)
    longs, shorts, dirs = [], [], []
    ls1 = ss1 = None
    d = 1
    for i in range(len(c)):
        ls = None if a[i] is None else hi[i] - mult * a[i]
        ss = None if a[i] is None else lo[i] + mult * a[i]
        lsp, ssp = _nz(ls1, ls), _nz(ss1, ss)
        if i and _ok(lsp) and c[i - 1] > lsp:
            ls = max(ls, lsp)
        if i and _ok(ssp) and c[i - 1] < ssp:
            ss = min(ss, ssp)
        d = 1 if _ok(ssp) and c[i] > ssp else -1 if _ok(lsp) and c[i] < lsp else d
        longs.append(ls if d == 1 else None), shorts.append(ss if d == -1 else None), dirs.append(d)
        ls1, ss1 = ls, ss
    return longs, shorts


def utbot(h, l, c, a, n):
    """UT Bot Alerts (QuantNomad): xATRTrailingStop через iff_1/iff_2, src = close."""
    xa = atr(h, l, c, n)
    out, prev = [], None
    for i in range(len(c)):
        if xa[i] is None:
            out.append(None)
            prev = None
            continue
        loss, src, p = a * xa[i], c[i], _nz(prev, 0)
        src1 = c[i - 1] if i else None
        iff_1 = src - loss if src > p else src + loss
        iff_2 = min(p, src + loss) if src < p and src1 is not None and src1 < p else iff_1
        prev = max(p, src - loss) if src > p and src1 is not None and src1 > p else iff_2
        out.append(prev)
    return out


def heikin(o, h, l, c):
    hc = [(a + b + d + e) / 4 for a, b, d, e in zip(o, h, l, c)]
    ho, prev = [], None
    for i in range(len(c)):
        prev = (o[i] + c[i]) / 2 if prev is None else (prev + hc[i - 1]) / 2
        ho.append(prev)
    return ho, hc


def pivots(t, h, l, c, day_ms=86_400_000):
    """«Pivot Points Standard», Traditional, период — сутки: уровни текущих суток по прошлым суткам."""
    days = {}
    for i in range(len(t)):
        d = t[i] // day_ms
        hi, lo, _ = days.get(d, (h[i], l[i], c[i]))
        days[d] = (max(hi, h[i]), min(lo, l[i]), c[i])
    order = sorted(days)
    prev_of = {d: order[k - 1] for k, d in enumerate(order) if k}
    out = {k: [] for k in ("p", "r1", "s1", "r2", "s2", "r3", "s3")}
    for i in range(len(t)):
        d = prev_of.get(t[i] // day_ms)
        if d is None:
            for k in out:
                out[k].append(None)
            continue
        H, L, C = days[d]
        pp = (H + L + C) / 3
        lv = {"p": pp, "r1": pp * 2 - L, "s1": pp * 2 - H, "r2": pp + (H - L), "s2": pp - (H - L),
              "r3": pp * 2 + (H - 2 * L), "s3": pp * 2 - (2 * H - L)}
        for k in out:
            out[k].append(lv[k])
    return out


def aroon(h, l, n):
    """Стандартный Aroon: 100·(ta.highestbars(high, length + 1) + length)/length."""
    up, dn = [], []
    for i in range(len(h)):
        if i < n:
            up.append(None), dn.append(None)
            continue
        hb = max(range(n + 1), key=lambda j: (h[i - j], -j))  # смещение назад; при равных — ближайшая
        lb = min(range(n + 1), key=lambda j: (l[i - j], j))
        up.append(100 * (-hb + n) / n), dn.append(100 * (-lb + n) / n)
    return up, dn


def ppo(x, short, long_, exp):
    f = ema_s if exp else sma
    s, lg = f(x, short), f(x, long_)
    return [None if a is None or b is None else _div(100 * (a - b), b) for a, b in zip(s, lg)]


def tsi(x, long_, short, sig):
    pc = change(x)
    apc = [abs(v) if _ok(v) else None for v in pc]
    a, b = ema_s(ema_s(pc, long_), short), ema_s(ema_s(apc, long_), short)
    v = [None if p is None or q is None else _div(100 * p, q) for p, q in zip(a, b)]
    return v, ema_s(v, sig)


def fisher(h, l, n):
    hl2 = [(a + b) / 2 for a, b in zip(h, l)]
    hi, lo = highest(hl2, n), lowest(hl2, n)
    out, value, fish = [], None, None
    for i in range(len(hl2)):
        r = None if hi[i] is None else _div(hl2[i] - lo[i], hi[i] - lo[i])
        v = None if r is None else 0.66 * (r - 0.5) + 0.67 * _nz(value)
        v = None if v is None else 0.999 if v > 0.99 else -0.999 if v < -0.99 else v
        value = v
        fish = None if v is None else 0.5 * math.log((1 + v) / (1 - v)) + 0.5 * _nz(fish)
        out.append(fish)
    return out, [None] + out[:-1]


def stc(x, fast, slow, cycle, factor):
    """«STC Indicator — A Better MACD [SHK]»: var-переменные CCCCC, DDD, DDDDDD, EEEEE = 0.0."""
    m = _lin(1, ema_s(x, fast), -1, ema_s(x, slow))
    lo_m, hi_m = _nlow(m, cycle), _nhigh(m, cycle)
    out, ddd = [], []
    c5 = d6 = 0.0
    d1 = e5 = None
    for i in range(len(x)):
        rng = None if lo_m[i] is None else hi_m[i] - lo_m[i]
        c5 = (m[i] - lo_m[i]) / rng * 100 if rng is not None and rng > 0 else c5
        d1 = c5 if d1 is None else d1 + factor * (c5 - d1)
        ddd.append(d1)
        w = ddd[-cycle:] if len(ddd) >= cycle else None
        dl = min(w) if w else None
        r2 = None if w is None else max(w) - dl
        d6 = (d1 - dl) / r2 * 100 if r2 is not None and r2 > 0 else d6
        e5 = d6 if e5 is None else e5 + factor * (d6 - e5)
        out.append(e5)
    return out


def _nhigh(x, n):
    return [max(x[i - n + 1:i + 1]) if i >= n - 1 and all(_ok(v) for v in x[i - n + 1:i + 1]) else None for i in range(len(x))]


def _nlow(x, n):
    return [min(x[i - n + 1:i + 1]) if i >= n - 1 and all(_ok(v) for v in x[i - n + 1:i + 1]) else None for i in range(len(x))]


def wavetrend(h, l, c, n1, n2):
    ap = [(a + b + d) / 3 for a, b, d in zip(h, l, c)]
    esa = ema_s(ap, n1)
    d = ema_s([None if e is None else abs(a - e) for a, e in zip(ap, esa)], n1)
    ci = [None if e is None or q is None else _div(a - e, 0.015 * q) for a, e, q in zip(ap, esa, d)]
    wt1 = ema_s(ci, n2)
    return wt1, sma(wt1, 4)


def zscore(x, n):
    ma, sd = sma(x, n), stdev(x, n)
    return [None if a is None else _div(v - a, s) for v, a, s in zip(x, ma, sd)]


def chaikin_vol(h, l, n, roc_n):
    e = ema_s([a - b for a, b in zip(h, l)], n)
    return [_div(100 * (e[i] - e[i - roc_n]), e[i - roc_n]) if i >= roc_n and e[i] is not None and e[i - roc_n] is not None
            else None for i in range(len(e))]


def eom(h, l, v, n, div):
    hl2 = [(a + b) / 2 for a, b in zip(h, l)]
    ch = change(hl2)
    return sma([None if d is None else _div(div * d * (a - b), q) for d, a, b, q in zip(ch, h, l, v)], n)
