"""Индикаторы графика монеты — перенос web/src/indicators.ts (одни и те же тесты, tests/test_indicators.py).

Чистые функции: значения по тем же индексам, None — пока данных мало. Свеча — dict t/o/h/l/c/v (t в мс).
"""
from __future__ import annotations

import math

DAY_MS = 86_400_000


def sma(xs: list[float], n: int) -> list[float | None]:
    out, s = [], 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def ema(xs: list[float], n: int) -> list[float | None]:
    """Старт — SMA первых n значений, как в TradingView."""
    out: list[float | None] = []
    k = 2 / (n + 1)
    prev, s = None, 0.0
    for i, x in enumerate(xs):
        if prev is None:
            s += x
            if i == n - 1:
                prev = s / n
            out.append(prev)
            continue
        prev = x * k + prev * (1 - k)
        out.append(prev)
    return out


def bollinger(xs: list[float], n: int = 20, mult: float = 2) -> dict:
    mid = sma(xs, n)
    up: list[float | None] = []
    low: list[float | None] = []
    for i, m in enumerate(mid):
        if m is None:
            up.append(None)
            low.append(None)
            continue
        sd = math.sqrt(sum((xs[j] - m) ** 2 for j in range(i - n + 1, i + 1)) / n)
        up.append(m + mult * sd)
        low.append(m - mult * sd)
    return {"mid": mid, "up": up, "low": low}


def vwap(bars: list[dict]) -> list[float | None]:
    """VWAP с обнулением в 00:00 UTC (дневная сессия крипты). Без объёма — None."""
    day, pv, vol, out = -1, 0.0, 0.0, []
    for b in bars:
        d = b["t"] // DAY_MS
        if d != day:
            day, pv, vol = d, 0.0, 0.0
        v = b.get("v") or 0
        pv += (b["h"] + b["l"] + b["c"]) / 3 * v
        vol += v
        out.append(pv / vol if vol > 0 else None)
    return out


def rsi(xs: list[float], n: int = 14) -> list[float | None]:
    """RSI по Уайлдеру."""
    if not xs:
        return []
    out: list[float | None] = [None]
    up = down = 0.0
    for i in range(1, len(xs)):
        ch = xs[i] - xs[i - 1]
        g, lo = max(ch, 0), max(-ch, 0)
        if i <= n:
            up += g / n
            down += lo / n
            out.append((100 if down == 0 else 100 - 100 / (1 + up / down)) if i == n else None)
            continue
        up = (up * (n - 1) + g) / n
        down = (down * (n - 1) + lo) / n
        out.append(100 if down == 0 else 100 - 100 / (1 + up / down))
    return out


def macd(xs: list[float], fast: int = 12, slow: int = 26, signal: int = 9) -> dict:
    f, s = ema(xs, fast), ema(xs, slow)
    line = [None if a is None or b is None else a - b for a, b in zip(f, s)]
    sig: list[float | None] = [None] * len(line)
    start = next((i for i, x in enumerate(line) if x is not None), -1)
    if start >= 0:
        for j, x in enumerate(ema(line[start:], signal)):
            sig[start + j] = x
    hist = [None if a is None or b is None else a - b for a, b in zip(line, sig)]
    return {"line": line, "signal": sig, "hist": hist}


def apply_trade(bars: list[dict], tf_ms: int, ts: int, price: float, size: float) -> list[dict]:
    """Живая свеча: сделка из ленты обновляет последнюю свечу или открывает новую."""
    start = ts // tf_ms * tf_ms
    last = bars[-1] if bars else None
    if not last or start < last["t"]:
        return bars  # старая сделка — история уже учла
    if start == last["t"]:
        nxt = {**last, "h": max(last["h"], price), "l": min(last["l"], price), "c": price, "v": (last.get("v") or 0) + size}
        return [*bars[:-1], nxt]
    return [*bars, {"t": start, "o": price, "h": price, "l": price, "c": price, "v": size}]


def merge_latest(bars: list[dict], fresh: list[dict]) -> list[dict]:
    """Свежие свечи с биржи поверх истории: совпадающие времена заменяем, новые добавляем."""
    if not fresh:
        return bars
    return [*(b for b in bars if b["t"] < fresh[0]["t"]), *fresh]
