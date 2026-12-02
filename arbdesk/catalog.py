"""Рынки одной биржи для окна выбора пары (шапка «Торговли» и «Графиков»): цена, изменение и объём за 24 ч, дата листинга.

Только то, что ядро уже знает: котировки общего опроса (market.quotes) и даты из списка рынков (market.listed).
Своих запросов к биржам нет.
"""
from __future__ import annotations

from . import market


def markets(msg: dict) -> dict:
    venue = str(msg.get("venue") or "")
    kind = "spot" if msg.get("kind") == "spot" else "perp"
    rows = [{"symbol": q["symbol"], "base": q["base"], "last": q["last"], "pct": q.get("pct"), "vol": q["volumeUsd"],
             "listed": market.listed.get(f"{venue}|{kind}|{q['symbol']}")}
            for q in list(market.quotes.values()) if q["venue"] == venue and q["kind"] == kind]
    # listed: биржа вообще даёт дату листинга для этого рынка — иначе «Новые» так и говорят, а не сортируют наугад
    return {"type": "markets", "venue": venue, "kind": kind, "rows": rows, "listed": any(r["listed"] for r in rows)}


def quote(venue: str, kind: str, symbol: str) -> dict | None:
    """R9: рынок из каталога биржи (котировка общего опроса: объём за 24 ч, bid/ask) или None — такой монеты нет."""
    return market.quotes.get(f"{venue}|{kind}|{symbol}")


def not_ready(venue: str, kind: str) -> str:
    """Почему каталога биржи нет вовсе: рынок не опрашивается или первый опрос ещё не прошёл (после запуска — до ~90 с).
    Пусто — каталог есть, монеты в нём просто нет."""
    if venue not in (market.spot if kind == "spot" else market.perp):
        return f"бот: рынок {kind} биржи {venue} не опрашивается — оборот монеты проверить нельзя"
    if f"{venue}:{kind}" not in market._last_ok:
        return f"бот: каталог биржи {venue} ещё загружается — повторите через минуту"
    return ""
