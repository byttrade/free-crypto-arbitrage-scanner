"""Прогон записанного потока через FLOW без сети и без хаба: часы — время событий, такт — каждые 100 мс потока.
Клиент применяет сообщения как форма (full — заменить, diff — поверх) — так проверяется и протокол, и расчёт."""
from __future__ import annotations

import asyncio

from arbdesk.flow import sub

KEY = "binance|perp|BTC/USDT:USDT"
SPEC = {"type": "flow.sub", "sid": "w1", "venue": "binance", "kind": "perp", "symbol": "BTC/USDT:USDT"}


class Client:
    def __init__(self) -> None:
        self.msgs: list[dict] = []
        self.book = {"bids": {}, "asks": {}}
        self.cells: dict[tuple, list] = {}
        self.dens: dict[str, dict] = {}
        self.events: list[dict] = []
        self.tape: list[dict] = []

    async def send(self, m: dict) -> None:
        self.msgs.append(m)
        typ = m["type"]
        if typ == "flow.book":
            for side in ("bids", "asks"):
                if m["full"]:
                    self.book[side] = {}
                for p, q in m.get(side, []):
                    if q:
                        self.book[side][p] = q
                    else:
                        self.book[side].pop(p, None)
        elif typ == "flow.clusters":
            if m["full"]:
                self.cells = {}
            for ct, r, b, a in m["cells"]:
                self.cells[(ct, r)] = [b, a]
        elif typ == "flow.dens":
            if m["full"]:
                self.dens = {}
            for it in m["items"]:
                if it["state"] == "live":
                    self.dens[it["id"]] = it
                else:
                    self.dens.pop(it["id"], None)
                    self.events.append(it)
        elif typ == "flow.tape":
            self.tape += m["trades"]


def run(events: list[dict], monkeypatch, msg: dict | None = None, history=None, hist_from=None,
        tick: float | None = 0.1) -> Client:
    """tick=None — шаг цены угадывает FLOW по стакану (записи живых бирж: у каждой монеты свой шаг)."""
    clock = [events[0]["t"]]
    monkeypatch.setattr(sub, "_now", lambda: clock[0])
    monkeypatch.setattr(sub, "_ensure_loop", lambda: None)  # такт ведёт прогон, не настоящие часы

    async def no_history(spec, since):
        return (history or []), (hist_from or since)

    monkeypatch.setattr(sub, "fetch_history", no_history)
    c = Client()

    async def go() -> None:
        await sub.handle(c, {**SPEC, **(msg or {})})
        await asyncio.sleep(0)  # задача предыстории
        next_tick = clock[0]
        for e in events:
            while next_tick <= e["t"]:
                clock[0] = next_tick
                sub.tick(next_tick)
                await asyncio.sleep(0)
                next_tick += 100
            clock[0] = e["t"]
            if e["k"] == "book":
                sub.on_book(KEY, e["bids"], e["asks"], e["t"], tick=tick, src=e.get("src", "ws"))
            else:
                sub.on_trades(KEY, e["trades"])
        for _ in range(10):  # дотянуть отложенные решения по плотностям и хвост ленты
            next_tick += 100
            clock[0] = next_tick
            sub.tick(next_tick)
            await asyncio.sleep(0)
        sub.drop(c)

    asyncio.run(go())
    return c
