"""Свечи графика в numpy и индикаторы, которые досчитываются с изменённой свечи (M1).

Bars — колонки t/o/h/l/c/v с запасом ёмкости: сделка меняет последнюю свечу или добавляет новую за O(1).
*_into — EMA, SMA, BB, VWAP, RSI с досчётом с индекса start; реестр индикаторов и Calc — в studies.py.
"""
from __future__ import annotations

import numpy as np

DAY_MS = 86_400_000
TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
         "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000, "12h": 43_200_000, "1d": 86_400_000, "1w": 604_800_000}
COLS = "tohlcv"


class Bars:
    def __init__(self) -> None:
        self.n = 0
        self._a = {k: np.empty(0) for k in COLS}

    def __len__(self) -> int:
        return self.n

    def __getattr__(self, k: str) -> np.ndarray:
        if k in COLS:
            return self._a[k][:self.n]
        raise AttributeError(k)

    def _room(self, n: int) -> None:
        cap = len(self._a["t"])
        if n > cap:
            cap = max(n, cap * 2, 1024)
            for k in COLS:
                a = np.empty(cap)
                a[:self.n] = self._a[k][:self.n]
                self._a[k] = a

    def set(self, rows: list[dict]) -> None:
        self.n = 0
        self._room(len(rows))
        for k in COLS:
            self._a[k][:len(rows)] = [r.get(k) or 0.0 for r in rows] if k == "v" else [r[k] for r in rows]
        self.n = len(rows)

    def __getitem__(self, i: int) -> dict:
        return self.row(i + self.n if i < 0 else i)

    def row(self, i: int) -> dict:
        return {k: (int(self._a[k][i]) if k == "t" else float(self._a[k][i])) for k in COLS}

    def rows(self) -> list[dict]:
        return [self.row(i) for i in range(self.n)]

    def trade(self, tf_ms: int, ts: int, price: float, size: float) -> int:
        """Сделка из ленты: индекс изменённой свечи или -1 (старая сделка — история уже учла)."""
        if not self.n:
            return -1
        start = ts // tf_ms * tf_ms
        i = self.n - 1
        a = self._a
        if start < a["t"][i]:
            return -1
        if start == a["t"][i]:
            a["h"][i] = max(a["h"][i], price)
            a["l"][i] = min(a["l"][i], price)
            a["c"][i] = price
            a["v"][i] += size
            return i
        self._room(self.n + 1)
        for k, v in zip(COLS, (start, price, price, price, price, size)):
            a[k][self.n] = v
        self.n += 1
        return self.n - 1

    def merge(self, fresh: list[dict]) -> int:
        """Свежие свечи поверх истории (совпадающие времена — замена, новые — в конец). Индекс первой изменённой;
        пустой ответ (обрыв связи) — -1, ничего не изменилось."""
        if not fresh:
            return -1
        i = int(np.searchsorted(self.t, fresh[0]["t"]))
        self._room(i + len(fresh))
        for k in COLS:
            self._a[k][i:i + len(fresh)] = [r.get(k) or 0.0 for r in fresh] if k == "v" else [r[k] for r in fresh]
        self.n = i + len(fresh)
        return i

    def prepend(self, older: list[dict]) -> None:
        older = [r for r in older if not self.n or r["t"] < self.t[0]]
        if older:
            keep = {k: self._a[k][:self.n].copy() for k in COLS}
            m = self.n
            self.set(older)
            self._room(self.n + m)
            for k in COLS:
                self._a[k][self.n:self.n + m] = keep[k]
            self.n += m


# --- линейная рекурсия y[i] = a·y[i−1] + b[i] блоками (EMA, сглаживание Уайлдера) без цикла Python по свечам ---
_B = 64


def _rec(a: float, b: np.ndarray, y0: float) -> np.ndarray:
    m = len(b)
    if m <= _B:
        out = np.empty(m)
        y = y0
        for i in range(m):
            y = a * y + b[i]
            out[i] = y
        return out
    nb = -(-m // _B)
    bb = np.zeros(nb * _B)
    bb[:m] = b
    k = np.arange(_B)
    M = np.tril(a ** np.clip(k[:, None] - k[None, :], 0, None))  # M[k, j] = a^(k−j), j ≤ k
    Y = bb.reshape(nb, _B) @ M.T
    pw = a ** (k + 1)
    carry = y0
    for blk in range(nb):
        Y[blk] += pw * carry
        carry = Y[blk, -1]
    return Y.ravel()[:m]


def ema_into(x: np.ndarray, n: int, out: np.ndarray, start: int = 0) -> None:
    """EMA со стартом от SMA первых n (как arbdesk.indicators.ema); out[:n−1] = NaN."""
    N = len(x)
    k = 2 / (n + 1)
    if start <= n - 1:
        out[:N] = np.nan
        if N < n:
            return
        out[n - 1] = x[:n].sum() / n
        start = n
    if start < N:
        out[start:N] = _rec(1 - k, k * x[start:N], out[start - 1])


def sma_into(x: np.ndarray, n: int, out: np.ndarray, start: int = 0) -> None:
    N = len(x)
    s = max(start, n - 1)
    out[start:min(s, N)] = np.nan
    if s < N:
        cs = np.cumsum(x[s - n + 1:N])
        cs[n:] = cs[n:] - cs[:-n]
        out[s:N] = cs[n - 1:] / n


def bb_into(x: np.ndarray, n: int, mult: float, mid: np.ndarray, up: np.ndarray, low: np.ndarray, start: int = 0) -> None:
    sma_into(x, n, mid, start)
    N = len(x)
    s = max(start, n - 1)
    up[start:min(s, N)] = low[start:min(s, N)] = np.nan
    if s < N:
        w = np.lib.stride_tricks.sliding_window_view(x[s - n + 1:N], n)
        sd = np.sqrt(((w - mid[s:N, None]) ** 2).sum(axis=1) / n)
        up[s:N] = mid[s:N] + mult * sd
        low[s:N] = mid[s:N] - mult * sd


def vwap_into(bars: Bars, out: np.ndarray, start: int = 0) -> None:
    """VWAP с обнулением в 00:00 UTC; без объёма — NaN."""
    N = len(bars)
    if start >= N:
        return
    t = bars.t
    s = int(np.searchsorted(t, t[start] // DAY_MS * DAY_MS))  # начало дня свечи start
    day = t[s:N] // DAY_MS
    pv = (bars.h[s:N] + bars.l[s:N] + bars.c[s:N]) / 3 * bars.v[s:N]
    vol = bars.v[s:N]
    d = day
    brk = np.flatnonzero(np.diff(d)) + 1
    cpv, cv = np.cumsum(pv), np.cumsum(vol)
    if len(brk):
        idx = np.zeros(len(d), dtype=np.int64)
        idx[brk] = brk
        idx = np.maximum.accumulate(idx)
        base_pv = np.where(idx > 0, cpv[idx - 1], 0.0)
        base_v = np.where(idx > 0, cv[idx - 1], 0.0)
        cpv, cv = cpv - base_pv, cv - base_v
    with np.errstate(invalid="ignore", divide="ignore"):
        res = np.where(cv > 0, cpv / np.where(cv > 0, cv, 1), np.nan)
    out[start:N] = res[start - s:]


def rsi_into(x: np.ndarray, n: int, out: np.ndarray, up: np.ndarray, dn: np.ndarray, start: int = 0) -> None:
    """RSI по Уайлдеру (как arbdesk.indicators.rsi): up/dn — средние роста/падения, состояние для досчёта."""
    N = len(x)
    s = start
    if start <= n:
        s = n
        out[:N] = up[:N] = dn[:N] = np.nan
        if N <= n:
            return
        ch = np.diff(x[:n + 1])
        up[n], dn[n] = np.maximum(ch, 0).sum() / n, np.maximum(-ch, 0).sum() / n
        start = n + 1
    if start < N:
        ch = x[start:N] - x[start - 1:N - 1]
        a = (n - 1) / n
        up[start:N] = _rec(a, np.maximum(ch, 0) / n, up[start - 1])
        dn[start:N] = _rec(a, np.maximum(-ch, 0) / n, dn[start - 1])
    with np.errstate(divide="ignore", invalid="ignore"):
        out[s:N] = np.where(dn[s:N] == 0, 100.0, 100 - 100 / (1 + up[s:N] / dn[s:N]))
