"""Плотности стакана: порог, гистерезис, «съедена»/«снята». Контракт scalp.md §4.5, §6; решения владельца §11."""
from __future__ import annotations

from collections import deque
from statistics import median

from .tape import px10

HOLD = 0.8  # гистерезис: live, пока q ≥ 0.8 × порог
ATE_EATEN, ATE_THROUGH = 0.6, 0.3  # §11 п.2: ≥ 60 % ушедшего объёма подтверждено сделками → «съедена»
SKEW_MS = 250  # допуск на расхождение потоков стакана и ленты
TRADES_MS = 10_000

# §11 п.1: суточный оборот монеты, USDT → (minUsdt плотности, bigUsdt ленты)
TIERS = ((1e9, 1_000_000, 100_000), (1e8, 250_000, 25_000), (1e7, 50_000, 5_000), (0, 10_000, 1_000))


def auto_tier(volume_usd: float | None) -> tuple[float, float]:
    v = float(volume_usd or 0)
    for lim, dens, big in TIERS:
        if v >= lim:
            return dens, big
    return TIERS[-1][1:]


class Density:
    def __init__(self, rule: dict, depth: int) -> None:
        self.rule, self.depth = rule, depth
        self.cand: dict[tuple, int] = {}  # (сторона, цена) → время, с которого условия держатся
        self.live: dict[tuple, dict] = {}
        self.pend: list[tuple] = []  # исчезнувшие: ждём сделки ещё SKEW_MS
        self.trades: deque = deque()  # (t, p, q, buy)
        self.changes: dict[str, dict] = {}  # id → последнее состояние для diff
        self.lost = False  # плотность ушла за глубину стакана — без события, клиенту нужен full

    def trade(self, t: int, p: float, q: float, buy: bool) -> None:
        self.trades.append((t, p, q, buy))
        while self.trades and self.trades[0][0] < t - TRADES_MS:
            self.trades.popleft()

    def book(self, bids: list, asks: list, t: int) -> None:
        bids, asks = bids[: self.depth], asks[: self.depth]
        qs = [q for _, q in bids] + [q for _, q in asks]
        if not qs:
            return
        med = median(qs)
        mid = (bids[0][0] + asks[0][0]) / 2 if bids and asks else None
        min_usdt, mult, age = float(self.rule.get("minUsdt") or 0), float(self.rule.get("mult") or 0), int(self.rule.get("minAgeMs") or 0)
        seen = set()
        for side, lv in (("bid", bids), ("ask", asks)):
            for p, q in lv:
                k = (side, p)
                seen.add(k)
                thr = max(min_usdt / p, mult * med)
                it = self.live.get(k)
                if it is not None:
                    if q >= HOLD * thr:
                        it["_t"] = t
                        if q != it["q"]:
                            self._fill(it, q, med, mid, t)
                            self.changes[it["id"]] = self._pub(it)
                    else:
                        self._gone(k, it, q, t, bids, asks)
                    continue
                if q >= thr and thr > 0:
                    first = self.cand.setdefault(k, t)
                    if t - first >= age:
                        del self.cand[k]
                        it = self.live[k] = {"id": f"{side}:{px10(p)}:{first}", "side": side, "p": px10(p),
                                             "first": first, "_t": t, "q": q}
                        self._fill(it, q, med, mid, t)
                        self.changes[it["id"]] = self._pub(it)
                else:
                    self.cand.pop(k, None)
        for k in [k for k in self.cand if k not in seen]:  # непрерывность прервана — отсчёт заново
            del self.cand[k]
        for k in [k for k in self.live if k not in seen]:
            side, p = k
            lv = bids if side == "bid" else asks
            out_of_view = len(lv) >= self.depth and (p < lv[-1][0] if side == "bid" else p > lv[-1][0])
            if out_of_view:
                del self.live[k]
                self.lost = True
            else:
                self._gone(k, self.live[k], 0.0, t, bids, asks)

    def _fill(self, it: dict, q: float, med: float, mid: float | None, t: int) -> None:
        p = it["p"]
        it.update(q=q, usdt=round(q * p, 2), x=round(q / med, 1) if med else None,
                  distPct=round((p - mid) / mid * 100, 3) if mid else None, ageMs=t - it["first"])

    @staticmethod
    def _pub(it: dict) -> dict:
        return {k: v for k, v in it.items() if k not in ("_t", "first")} | {"state": "live"}

    def _gone(self, k: tuple, it: dict, q_now: float, t: int, bids: list, asks: list) -> None:
        del self.live[k]
        side, p = k
        lv = bids if side == "bid" else asks
        through = bool(lv) and (lv[0][0] < p if side == "bid" else lv[0][0] > p)  # цена прошла сквозь уровень
        self.pend.append((t + SKEW_MS, it, q_now, it["_t"] - SKEW_MS, t, through))

    def poll(self, now: int) -> None:
        """Решить «съедена»/«снята» для исчезнувших, у которых истёк допуск SKEW_MS."""
        keep = []
        for due, it, q_now, t0, t1, through in self.pend:
            if now < due:
                keep.append((due, it, q_now, t0, t1, through))
                continue
            p, dq = it["p"], it["q"] - q_now
            bid = it["side"] == "bid"
            vol = sum(q for tt, tp, q, buy in self.trades
                      if t0 <= tt <= t1 + SKEW_MS and buy != bid and (tp <= p if bid else tp >= p))
            ate = min(1.0, vol / dq) if dq > 0 else 0.0  # Δq ≤ 0: ушла под выросший порог, сделкам подтверждать нечего
            eaten = ate >= ATE_EATEN or (through and ate >= ATE_THROUGH)
            # Δq ≤ 0 — ушла под выросший порог, объём на месте: тихо убрать (gone), не «снята» (владелец 02.12, «а»)
            state = "gone" if dq <= 0 else "eaten" if eaten else "pulled"
            self.changes[it["id"]] = {"id": it["id"], "side": it["side"], "p": p, "q": q_now, "usdt": round(q_now * p, 2),
                                      "ageMs": t1 - it["first"], "state": state, "ate": round(ate, 2)}
        self.pend = keep

    def msg(self, full: bool, now: int) -> dict | None:
        self.poll(now)
        if full or self.lost:
            events = [c for c in self.changes.values() if c["state"] != "live"]  # событие не теряется в full
            self.changes.clear()
            self.lost = False
            return {"full": True, "rule": self.rule, "items": [self._pub(it) for it in self.live.values()] + events}
        if not self.changes:
            return None
        items = list(self.changes.values())
        self.changes.clear()
        return {"full": False, "items": items}
