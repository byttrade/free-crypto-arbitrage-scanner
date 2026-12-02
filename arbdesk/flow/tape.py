"""Лента скальпинга: дедупликация, фильтры (склейка, сторона, порог USDT), «спидометр». Контракт scalp.md §4.4, §4.6."""
from __future__ import annotations

from collections import deque


def px10(v: float) -> float:
    """Цена, нормализованная до 10 значащих (как px10 в web/src/ladder.ts) — ключ строки у клиента."""
    return float(f"{v:.10g}")


def norm(t) -> tuple[int, float, float, bool, str | None]:
    """Сделка из ядра (dict market._trade / load_tape) или bytx.Trade → (t, p, q, buy, id)."""
    if isinstance(t, dict):
        ts, p, q, side, tid = t.get("ts") or t.get("timestamp"), t.get("price"), t.get("size"), t.get("side"), t.get("id")
    else:
        ts, p, q, side, tid = t.timestamp, t.price, t.size, t.side, getattr(t, "id", None)
    return int(ts or 0), float(p), float(q), str(side or "buy") != "sell", (str(tid) if tid not in (None, "") else None)


class Dedup:
    """REST-запас ядра повторно присылает последние сделки целиком; ключ — id сделки, без id — (t, p, q, сторона).
    Окно — последние KEEP ключей; сделка старше вытесненных отбрасывается (иначе посчиталась бы второй раз)."""

    KEEP = 20000

    def __init__(self) -> None:
        self._ids: set[str] = set()
        self._tuples: set[tuple] = set()  # все сделки
        self._noid: set[tuple] = set()  # сделки, пришедшие без id (WS без id, REST с id — одна сделка)
        self._order: deque = deque()
        self.floor = -1  # время последней вытесненной сделки

    def fresh(self, trades) -> list[tuple]:
        out = []
        for raw in trades:
            tr = norm(raw)
            t, p, q, buy, tid = tr
            if q <= 0 or p <= 0 or t <= self.floor:
                continue
            tup = (t, p, q, buy)
            if (tid in self._ids) if tid else (tup in self._tuples):
                continue
            if tid and tup in self._noid:
                continue
            self._tuples.add(tup)
            if tid:
                self._ids.add(tid)
            else:
                self._noid.add(tup)
            self._order.append((tid, tup))
            out.append(tr)
        while len(self._order) > self.KEEP:
            tid, tup = self._order.popleft()
            self._ids.discard(tid)
            self._tuples.discard(tup)
            self._noid.discard(tup)
            self.floor = max(self.floor, tup[0])
        return out


class TapeFilter:
    """Порядок: (дедупликация — у рынка) → склейка mergeMs → сторона → minUsdt. Незакрытая группа не отправляется."""

    def __init__(self, min_usdt: float = 0, side: str = "all", merge_ms: int = 0, big_usdt: float = 0) -> None:
        self.min_usdt, self.side, self.merge, self.big = float(min_usdt), side, int(merge_ms), float(big_usdt)
        self.g: list | None = None  # [t, p, q, usdt, buy, n, получено ядром (мс)]

    def push(self, t: int, p: float, q: float, buy: bool, now: int, out: list) -> None:
        g = self.g
        if g and g[4] == buy and t - g[0] <= self.merge:
            g[1], g[2], g[3], g[5] = p, g[2] + q, g[3] + p * q, g[5] + 1
            return
        if g:
            self._emit(g, out)
        self.g = [t, p, q, p * q, buy, 1, now]
        if self.merge <= 0:
            self._emit(self.g, out)
            self.g = None

    def flush(self, now: int, out: list) -> None:
        """Закрыть группу по истечении mergeMs (часы ядра: у биржи свои)."""
        if self.g and now - self.g[6] > self.merge:
            self._emit(self.g, out)
            self.g = None

    def _emit(self, g: list, out: list) -> None:
        t, p, q, usdt, buy, n, _ = g
        if (self.side == "buy" and not buy) or (self.side == "sell" and buy) or usdt < self.min_usdt:
            return
        row = {"t": t, "p": px10(p), "q": q, "usdt": round(usdt, 2), "side": "buy" if buy else "sell", "n": n}
        if self.big > 0 and usdt >= self.big:
            row["big"] = True
        out.append(row)


class Speed:
    """«Спидометр» по нефильтрованной ленте: корзины по 100 мс за 15 мин (≤ 9000 корзин)."""

    BUCKET, AVG_MS = 100, 15 * 60_000

    def __init__(self) -> None:
        self.b: deque = deque()  # [номер корзины, usdt, usdt покупок, сделок]
        self.first = None

    def add(self, ts: int, usdt: float, buy: bool) -> None:
        k = ts // self.BUCKET
        if self.first is None:
            self.first = ts
        if self.b and self.b[-1][0] == k:
            x = self.b[-1]
        elif self.b and self.b[-1][0] > k:  # опоздала: до 1 с — в последнюю корзину, старше — не в счёт
            if self.b[-1][0] - k > 10:
                return
            x = self.b[-1]
        else:
            x = [k, 0.0, 0.0, 0]
            self.b.append(x)
        x[1] += usdt
        x[2] += usdt if buy else 0.0
        x[3] += 1

    def get(self, now: int) -> dict:
        k = now // self.BUCKET
        while self.b and self.b[0][0] <= k - self.AVG_MS // self.BUCKET:
            self.b.popleft()
        v1 = v10 = buy10 = n10 = tot = 0.0
        for kk, u, bu, n in self.b:
            tot += u
            if kk > k - 100:
                v10, buy10, n10 = v10 + u, buy10 + bu, n10 + n
                if kk > k - 10:
                    v1 += u
        span = min(self.AVG_MS, max(1000, now - (self.first if self.first is not None else now))) / 1000
        return {"v1": round(v1, 2), "v10": round(v10 / 10, 2), "avg": round(tot / span, 2),
                "buyPct": round(100 * buy10 / v10) if v10 else 0, "tps": round(n10 / 10, 1)}
