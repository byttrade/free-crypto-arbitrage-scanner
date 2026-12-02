"""Синтетический поток стакана и ленты для тестов FLOW (без сети). Тот же формат пишет record.py с живых бирж.

Событие — строка JSON: {"k": "book", "t", "bids", "asks", "src"} | {"k": "trades", "t", "trades": [market._trade-подобные]}.
Сценарии: плотность на биде 99.5 появляется на 2-й секунде, мигающая заявка на аске (1 с, отсев minAgeMs),
дальше `eaten` — продажи съедают плотность и проходят сквозь, `pulled` — снята без сделок.
WS-сделки без id, REST-запас повторяет хвост ленты уже с id (как у бирж) — проверка дедупликации.

Пересобрать фикстуры: python tests/flow/flowgen.py
"""
from __future__ import annotations

import gzip
import json
import random
import sys
from pathlib import Path

T0 = 1_764_590_400_000
TICK = 0.1
WALL_P, WALL_Q = 99.5, 500.0
DATA = Path(__file__).parent / "data"


def scenario(kind: str, seed: int = 1, secs: int = 20) -> list[dict]:
    rnd = random.Random(seed)
    ev: list[dict] = []
    best_bid, wall = 99.9, 0.0
    sizes = {round(best_bid - i * TICK, 1): rnd.uniform(1, 10) for i in range(60)}
    asks = {round(100.0 + i * TICK, 1): rnd.uniform(1, 10) for i in range(60)}
    tape: list[dict] = []
    n = 0
    for step in range(secs * 10):
        t = T0 + step * 100
        if step == 20:
            wall = WALL_Q
        blink = 15 <= step < 25  # аск-заявка на 1 с — в плотности не попадает
        trades = []
        for _ in range(rnd.randint(0, 3)):  # фон: мелкие сделки по лучшим ценам
            buy = rnd.random() < 0.5
            trades.append({"ts": t + rnd.randint(0, 99), "price": 100.0 if buy else best_bid,
                           "size": round(rnd.uniform(0.01, 2), 3), "side": "buy" if buy else "sell"})
        if kind == "eaten" and 100 <= step < 110:  # 10 с: продажи сносят биды до плотности и съедают её
            if best_bid > WALL_P:
                for p in list(sizes):
                    if p >= best_bid:
                        trades.append({"ts": t + 10, "price": p, "size": round(sizes.pop(p), 3), "side": "sell"})
                best_bid = round(best_bid - TICK, 1)
            else:
                bite = min(wall, 60.0)
                wall -= bite
                trades.append({"ts": t + 20, "price": WALL_P, "size": bite, "side": "sell"})
        if kind == "eaten" and step == 110:
            best_bid = round(WALL_P - TICK, 1)
            wall = 0.0
            trades.append({"ts": t + 20, "price": WALL_P, "size": 20.0, "side": "sell"})  # остаток уровня — сквозь
        if kind == "pulled" and step == 100:
            wall = 0.0
        for tr in trades:
            n += 1
            tr["id"] = str(n)
        trades.sort(key=lambda x: x["ts"])
        tape += trades
        if trades:
            ev.append({"k": "trades", "t": t, "trades": [{k: v for k, v in tr.items() if k != "id"} for tr in trades]})
        if step % 30 == 29:  # REST-запас: последние 40 сделок ещё раз, уже с id
            ev.append({"k": "trades", "t": t, "src": "rest", "trades": tape[-40:]})
        bids = {p: q for p, q in sizes.items() if p <= best_bid}
        if wall > 0:
            bids[WALL_P] = wall
        book_asks = dict(asks)
        if blink:
            book_asks[100.3] = 400.0
        ev.append({"k": "book", "t": t,
                   "bids": [[p, round(q, 3)] for p, q in sorted(bids.items(), reverse=True)][:50],
                   "asks": [[p, round(q, 3)] for p, q in sorted(book_asks.items())][:50]})
        for p in list(sizes):  # стакан живёт: размеры чуть меняются
            if rnd.random() < 0.1:
                sizes[p] = rnd.uniform(1, 10)
    return ev


def write(path: Path, ev: list[dict]) -> None:
    with gzip.GzipFile(path, "wb", mtime=0) as f:  # mtime=0 — пересборка даёт тот же файл
        f.write("\n".join(json.dumps(e, separators=(",", ":")) for e in ev).encode())


def read(path: Path) -> list[dict]:
    with gzip.open(path, "rt") as f:
        return [json.loads(line) for line in f if line.strip()]


if __name__ == "__main__":
    for kind in ("eaten", "pulled"):
        write(DATA / f"synth_{kind}.jsonl.gz", scenario(kind))
    sys.exit(0)
