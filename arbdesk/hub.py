"""Hub ядра: фоновые циклы котировок и один поток событий для всех потребителей.

Потребители — веб-сокет панели (main.py, /ws) и окно desktop-программы. Каждый подписывается
функцией send(dict) и получает snapshot() + поток событий; команды (фильтры, стаканы, ордера) — через command().
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from . import BIG_ORDER, pro
from . import alerts, arb_exec, flow, rebate, catalog, depth, diary, history, integrity, portfolio, research, risk, settings, trade, transfers, update, vault
from . import market
from . import views as view

# Pro: нет модуля (публичная сборка) — None, его команды и циклы выключены
autoarb, fundarb, webhook, lines, robots = (pro(m) for m in ("autoarb", "fundarb", "webhook", "lines", "robots"))
screener, ai, lab, lsp = (pro(m) for m in ("flow.screener", "rules.ai", "rules.lab", "rules.lang.lsp"))
paper, taxexport = pro("paper"), pro("taxexport")
from .market import (
    adapter_status, load_ohlc, book_feed, close_clients, open_clients, poll_funding, start_pollers, sync_live, sync_watch,
)
from .spreads import build_cross, build_funding, coin_venues
from .telegram import new_code as tg_new_code
from .telegram import poll_bot
from .telegram import send as tg_send

Send = Callable[[dict], Awaitable[None]]

UPDATING = "идёт обновление панели, ордера на минуту приостановлены — повторите после перезапуска"
TRADE = ("place", "amend", "cancel", "close", "tpsl", "cancel_all", "leverage", "account", "position_mode", "cond_place",
         "cond_cancel")
KEYS = ("keys", "key_add", "keys_unlock", "key_delete", "paper_open", "paper_drop")
TFS = ("1m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d", "1w")  # графики + ТФ конструктора (rules-2)
PAIR = ("pair_open", "pair_fix", "pair_close", "pair_dismiss", "pair_check")
FUND = ("fund", "fund_open", "fund_auto", "fund_resume")  # F1/F2 фандинг-арбитраж (ордера — связкой arb_exec)
AUTOARB_SEC = 30
DIARY = ("diary", "diary_save", "diary_delete", "diary_import", "diary_export")
BOTS = ("bots", "bot_start", "bot_stop", "bot_stop_all", "bot_backtest")
MAX_CSV = 5_000_000


class Client:
    """Один подписчик: свой фильтр таблиц и свои открытые стаканы."""

    def __init__(self, send: Send):
        self.send = send
        self.view = view.EMPTY
        self.books: list[dict] = []
        self.scan = False  # M7: «Спреды» или «Фандинг» видны в этом окне/вкладке (сообщение visible)
        self.notify = False  # F-08: уведомления об алертах у этого клиента включены (сообщение notify)
        self.off: Callable[[], None] = lambda: None


clients: set[Client] = set()
coin_legs: dict[tuple[str, str, str], float] = {}  # открытая монета: её ноги тоже по WS ~15 с
MWATCH_LIVE = 20  # обзор рынка: столько первых монет идут по WS, пока обзор открыт
loops: dict[str, dict] = {}
_tasks: list[asyncio.Task] = []


# --- запросы, общие для REST веб-панели и окна программы ---
def coin(base: str, quote: str, kind: str) -> list[dict]:
    """Монета на всех биржах; её ноги ~15 с идут по WS (открытая монета — живые цены)."""
    rows = coin_venues(base.upper(), quote.upper(), kind)
    now = time.time()
    for r in rows:
        coin_legs[(r["venue"], kind, r["symbol"])] = now
    return rows


# Ключи: секреты приходят только в add/unlock и наружу не уходят — в ответах vault.public() (биржа, demo, баланс).
async def add_key(body: dict) -> tuple[dict, list[dict]]:
    """ValueError — понятная пользователю ошибка (нет полей, секрет не подходит к сохранённым)."""
    row = vault.add(
        str(body.get("venue") or ""),
        str(body.get("apiKey") or ""),
        str(body.get("apiSecret") or ""),
        str(body.get("password") or ""),
        str(body.get("vaultSecret") or ""),
        bool(body.get("demo", True)),
        str(body.get("spotApiKey") or ""),
        str(body.get("spotSecret") or ""),
    )
    risk.adopt(row["id"], risk.fingerprint(row["venue"], str(body.get("apiKey") or "")))
    trade.kick()  # сессии — сразу, не дожидаясь балансов
    try:
        rows = await vault.refresh()
    except Exception:
        rows = vault.public()
    return row, rows + _paper_rows()


async def unlock_keys(secret: str) -> list[dict]:
    try:
        vault.unlock(secret)
    except Exception as exc:
        raise ValueError("секрет не подошёл") from exc
    trade.kick()  # сессии — сразу, не дожидаясь балансов
    return await vault.refresh() + _paper_rows()


def key_rows() -> list[dict]:
    """Ключи для окна и веба: хранилище и бумажные счета (G1, paper:<биржа>)."""
    return vault.public() + _paper_rows()


def _paper_rows() -> list[dict]:
    return paper.key_rows() if paper else []


def paper_open(venue, balance) -> list[dict]:
    if not paper:
        raise ValueError("бумажные счета — в ArbDesk Pro")
    paper.open_account(str(venue or ""), paper.DEFAULT_BALANCE if balance in (None, "") else balance)
    return key_rows()


def delete_key(key_id: str) -> list[dict]:
    if paper and key_id.startswith("paper:"):  # бумажный счёт — свой файл, в хранилище его нет
        paper.drop_account(key_id.split(":", 1)[1])
        return key_rows()
    row = next((r for r in vault.opened() if r["id"] == key_id), None)  # закрытый ключ — без отпечатка
    vault.remove(key_id)
    risk.drop(key_id, risk.fingerprint(row["venue"], row["apiKey"]) if row else "")
    trade.kick()
    return key_rows()


def telegram_link() -> dict:
    """TG-1: одноразовый код привязки чата (окно и веб показывают «/start <код>»)."""
    return {"type": "telegram_link", **tg_new_code()}


async def telegram_test() -> dict:
    err = await tg_send("BYTtrade Arb Terminal: тест уведомления")
    return {"ok": not err, "error": err}


# --- подписка ---
def snapshot() -> list[dict]:
    """Всё, что нужно новому окну сразу (иначе оно видит только изменения)."""
    return [
        {"type": "hello", "settings": settings.public(), "alerts": alerts.log(), "big": BIG_ORDER},
        {"type": "spreads", "rows": build_cross()[:250]},
        {"type": "pairs", "rows": research.rows(), "research": research.info()},
        {"type": "funding", "rows": (fund := build_funding())[:200], "total": len(fund)},
        {"type": "journal", "rows": arb_exec.public_rows()},
        *trade.snapshot(),
        _risk_msg(),
    ]


def subscribe(send: Send) -> Client:
    client = Client(send)
    clients.add(client)
    client.off = alerts.on_alert(lambda a: asyncio.create_task(_safe(client, {"type": "alert", "alert": a})))
    return client


def unsubscribe(client: Client) -> None:
    client.off()
    clients.discard(client)
    flow.drop(client)
    if screener:
        screener.drop(client)
    set_seen()


def set_seen() -> None:
    """M7: сканер часто — пока он виден хоть в одном клиенте; ушёл последний — редко. F-08: алертам спредов есть кому
    уйти (у подписчика включены уведомления — трей окна или вкладка веба; или настроен Telegram) — опрос не реже market.ALERT_GAP."""
    cfg = settings.get()
    market.set_scan(any(c.scan for c in list(clients)),
                    alerts=any(c.notify for c in list(clients)) or bool(cfg["telegramToken"] and cfg["telegramChatId"]))


def hot_legs() -> list[tuple[str, str, str]]:
    """Ноги, которым нужны живые цены при любом опросе сканера (M7): позиции, открытые связки, линии с сигналом."""
    legs = [(s.venue, "perp", p.symbol) for s in list(trade._sessions.values())
            if s.kind == "perp" and s.positions is not None for p in s.positions.positions if p.size]
    legs += [(leg["venue"], arb_exec._lk(r, leg), leg["symbol"]) for r in arb_exec.journal()
             if r.get("status") in ("open", "partial") for leg in r["legs"]]
    legs += [(ln["venue"], ln["kind"], ln["symbol"]) for ln in list(lines._lines.values())] if lines else []
    return legs


async def _safe(client: Client, msg: dict) -> None:
    try:
        await client.send(msg)
    except Exception:
        pass


async def command(client: Client, msg: dict) -> None:
    """Команда подписчика. Данные от клиента не доверенные: фильтр проходит view.parse, ордера — проверки trade/arb_exec."""
    kind = msg.get("type")
    if kind == "books":
        client.books = (msg.get("books") or [])[:BOOKS_MAX]
    elif kind == "visible":
        client.scan = msg.get("scan") is True
        set_seen()
    elif kind == "notify":  # F-08: алерту есть куда уйти — уведомления окна/вкладки включены
        client.notify = msg.get("on") is True
        set_seen()
    elif kind == "view":
        v = client.view = view.parse(msg)
        mine, total = view.spreads(build_cross(), v)
        await client.send({"type": "spreads", "rows": mine, "total": total})
        fund = build_funding()
        await client.send({"type": "funding", "rows": view.funding(fund, v), "total": len(fund)})
    elif kind == "coin":
        k = msg.get("kind") if msg.get("kind") in ("perp", "spot") else "perp"
        base, quote = str(msg.get("base") or "")[:24], str(msg.get("quote") or "USDT")[:12]
        await client.send({"type": "coin", "base": base.upper(), "quote": quote.upper(), "kind": k,
                           "rows": coin(base, quote, k), "maxAgeSec": settings.get()["maxQuoteAgeSec"]})
    elif kind == "settings":
        patch = msg.get("patch") or {}
        err = settings.bot_limit_error(patch)  # вне пределов — не сохраняем ничего из патча и говорим почему
        if not err:
            settings.save(patch)  # save сам отбрасывает неизвестные ключи и проверяет значения
        await client.send({"type": "settings", "settings": settings.public(), **({"error": err} if err else {})})
    elif kind == "line_alerts" and lines:  # линии графика с сигналом (окно присылает весь список при каждом изменении)
        lines.set_lines(msg.get("lines") or [])
    elif kind == "health":
        await client.send({"type": "health", "quotes": adapter_status(), "research": research.info()})
    elif kind == "candles":
        asyncio.create_task(_candles(client, msg))
    elif kind in ("studies", "studies_catalog"):  # индикаторы графика веб-панели (chart_studies.py)
        asyncio.create_task(_studies(client, msg))
    elif kind in KEYS:
        asyncio.create_task(_keys(client, msg))  # refresh ходит на биржи: не держим остальные команды
    elif kind == "telegram_test":
        asyncio.create_task(_tg_test(client))
    elif kind == "telegram_link":
        await client.send(telegram_link())
    elif kind == "pair_hist":  # история z пары (как /api/pairs/{id}) — окну, свечи с бирж: в фоне
        asyncio.create_task(_pair_hist(client, msg))
    elif kind == "portfolio":  # балансы по биржам и монетам: окно спрашивает, кэш в ядре 20 с
        asyncio.create_task(_portfolio(client, bool(msg.get("force"))))
    elif kind == "pf_cost":  # средняя цена покупки спота по своим сделкам ключа — только чтение
        asyncio.create_task(_pf_cost(client, str(msg.get("keyId") or ""), msg.get("coins") or {}))
    elif kind in TRADE:
        asyncio.create_task(_trade(client, msg))
    elif kind in PAIR:
        asyncio.create_task(_pair(client, msg))
    elif kind == "diary_sync":  # J1: история с бирж — сеть, минуты на большом периоде: в фоне
        asyncio.create_task(_diary_sync(client, msg))
    elif kind == "diary_export" and msg.get("fmt") == "ndfl" and taxexport:  # курсы cbr.ru — сеть, не в цикле ядра
        await client.send(await asyncio.to_thread(diary_command, msg))
    elif kind in DIARY:
        await client.send(diary_command(msg))
    elif kind in BOTS and robots:
        asyncio.create_task(_bots(client, msg))
    elif kind == "mwatch":  # обзор рынка: окно спрашивает раз в секунду, пока виден
        items = list(msg.get("items") or [])
        now = time.time()
        for it in items[:MWATCH_LIVE]:  # M7: при редком опросе сканера открытый обзор держится на WS-ценах
            if isinstance(it, dict) and it.get("venue") and it.get("symbol"):
                coin_legs[(str(it["venue"]), str(it.get("kind") or "perp"), str(it["symbol"]))] = now
        await client.send({"type": "mwatch", "rows": market.watch_rows(items)})
    elif kind == "panic":  # снять все лимитки и закрыть все позиции открытых ключей (после списка-подтверждения)
        asyncio.create_task(_panic(client, msg))
    elif kind == "risk_get":
        await client.send(_risk_msg())
    elif kind == "risk_set":  # лимиты риска ключа: ослабление — со следующего дня UTC (risk.py)
        kid = str(msg.get("keyId") or "")
        try:
            if kid not in {r["id"] for r in vault.public()} | (paper.key_ids() if paper else set()):
                raise ValueError("ключ не найден")
            risk.set_limits(kid, msg.get("limits") or {})
        except ValueError as exc:
            await client.send({"type": "order_ack", "ok": False, "text": f"лимиты: {exc}"})
            return
        asyncio.create_task(_risk_refresh(kid))
        await broadcast(_risk_msg())
    elif kind == "markets":  # окно выбора пары: рынки биржи из памяти ядра (catalog.py)
        await client.send(catalog.markets(msg))
    elif kind == "symbol_spec":
        asyncio.create_task(_spec(client, msg))
    elif kind in ("tester_run", "tester_catalog") and robots:  # tester — над robots
        asyncio.create_task(_tester(client, msg))
    elif kind in ("hooks", "hook_add", "hook_delete", "hook_enable", "hook_rotate", "hook_check") and webhook:  # вебхуки TradingView (G5)
        await _safe(client, await webhook.command(msg))
    elif kind in FUND and autoarb:
        asyncio.create_task(_fund(client, msg))
    elif ai and kind in ai.KINDS:  # ИИ-помощник лаборатории: ключ провайдера, вопрос → предложение через проверку
        asyncio.create_task(ai.handle(msg, client.send))
    elif lab and kind in lab.KINDS:  # лаборатория «мышью»: пресеты, модель, предпросмотр, «на бумагу» (lab_backtest — выше)
        asyncio.create_task(lab.handle(msg, client.send))
    elif lsp and kind in lsp.TYPES:  # редактор правил: дополнение, подсказки, проверка, формат (p95 0,2…12 мс — в цикле)
        await client.send(lsp.handle(msg))
    elif kind == "lab_backtest" and lab:  # конструктор: бэктест правил в фоне с ходом и отменой (docs/lab-api.md §3)
        if msg.get("cancel"):
            ev = _lab_jobs.get((id(client), str(msg.get("job") or "")))
            if ev is not None:
                ev.set()
        else:
            asyncio.create_task(_lab_backtest(client, msg))
    elif kind in ("screen.sub", "screen.unsub") and screener:  # скринер плотностей (C6): стаканы топа монет нескольких бирж
        await screener.handle(client, msg)
    elif kind in ("flow.sub", "flow.unsub", "flow.resync"):  # «Скальпинг»: кластеры, плотности, лента (docs/contracts/scalp.md)
        await flow.handle(client, msg)
    elif kind in ("scalp.settings.get", "scalp.settings.set"):
        await flow.settings(client, msg, list(clients))


def diary_command(msg: dict) -> dict:
    """Дневник для окна: та же логика, что у REST /api/diary*. Ответ всегда несёт свежий вид под фильтр f."""
    kind, f = msg["type"], diary.parse_filter(msg.get("f") or {})
    out: dict = {"type": "diary", "op": kind}
    try:
        if kind == "diary_save":
            out["trade"] = diary.upsert(msg.get("trade") or {})
        elif kind == "diary_delete":
            out["ok"] = diary.delete(str(msg.get("id") or ""))
        elif kind == "diary_import":
            text = str(msg.get("text") or "")
            if len(text) > MAX_CSV:
                raise ValueError("файл больше 5 МБ")
            out["imported"] = diary.import_csv(text)
        elif kind == "diary_export":
            rows = sorted(diary.select(diary.all_trades(), f), key=lambda t: t["openedAt"])
            fmt = msg.get("fmt")  # G7: koinly — Koinly Universal; ndfl — 3-НДФЛ с курсом ЦБ (сеть: зовётся в потоке)
            out["fmt"] = fmt or "csv"
            if fmt in ("koinly", "ndfl") and not taxexport:
                raise ValueError("экспорт Koinly и 3-НДФЛ — в ArbDesk Pro")
            out["csv"] = taxexport.koinly_csv(rows) if fmt == "koinly" else taxexport.ndfl_csv(rows, taxexport.cbr_rate, usdt_usd=msg.get("usdtUsd") is True,
                                                                                           fees_apart=msg.get("feesApart") is not False) \
                if fmt == "ndfl" else diary.export_csv(rows)
            return out
    except ValueError as exc:
        out["error"] = str(exc)
    out["view"] = diary.view(f)
    return out


async def candles(venue: str, symbol: str, kind: str, tf: str, limit: int, until: int = 0, since: int = 0,
                  demo: bool = False, key_id: str = "") -> list[dict]:
    """ValueError — неверный запрос (как 400 у REST /api/candles). demo — свечи demo-биржи ключа, не живого рынка."""
    if kind not in ("perp", "spot") or tf not in TFS:
        raise ValueError("bad candles request")
    ex = market.watch_client({"venue": venue, "kind": kind, "demo": demo, "keyId": key_id})
    if ex is None:
        raise ValueError("demo-ключ ещё подключается" if demo else "нет клиента биржи")
    return await load_ohlc(venue, symbol, kind, tf, max(30, min(int(limit), 1000)), int(since) or None, int(until) or None,
                           ex)


async def _candles(client: Client, msg: dict) -> None:
    out = {"type": "candles", "req": msg.get("req"), "candles": []}
    try:
        out["candles"] = await candles(str(msg.get("venue") or ""), str(msg.get("symbol") or ""), str(msg.get("kind") or "perp"),
                                       str(msg.get("tf") or "5m"), int(msg.get("limit") or 160), int(msg.get("until") or 0),
                                       demo=bool(msg.get("demo")), key_id=str(msg.get("keyId") or ""))
    except Exception as exc:  # сеть биржи: окно покажет «нет свечей», цикл команд не падает
        out["error"] = str(exc).split("\n")[0][:180]
    await _safe(client, out)


async def _studies(client: Client, msg: dict) -> None:
    from . import chart_studies as cs  # numpy — только когда график попросил индикаторы

    out = {"type": msg["type"], "req": msg.get("req")}
    try:
        if msg["type"] == "studies_catalog":
            out.update(cs.catalog())
        else:
            out.update(await cs.compute(msg, candles))
    except Exception as exc:  # сеть биржи или кривой запрос: график покажет ошибку, цикл команд не падает
        out["error"] = str(exc).split("\n")[0][:180]
    await _safe(client, out)


async def _keys(client: Client, msg: dict) -> None:
    kind, out = msg["type"], {"type": "keys"}
    try:
        if kind == "keys":
            out["rows"] = key_rows()
        elif kind == "key_add":
            _row, out["rows"] = await add_key(msg)
            out["ok"] = True
        elif kind == "keys_unlock":
            out["rows"] = await unlock_keys(str(msg.get("vaultSecret") or ""))
            out["ok"] = True
        elif kind == "key_delete":
            out["rows"] = delete_key(str(msg.get("id") or ""))
        elif kind == "paper_open":  # G1: бумажный счёт без ключа — ордера по живому стакану, на биржу не уходят
            out["rows"] = paper_open(msg.get("venue"), msg.get("balance"))
            out["ok"] = True
        elif kind == "paper_drop":
            out["rows"] = delete_key("paper:" + str(msg.get("venue") or ""))
    except ValueError as exc:
        out.update(rows=key_rows(), ok=False, error=str(exc))
    out["rebate"] = rebate.snapshot()  # G2: ставка и «сэкономлено за 30 дн» у ключей
    out["op"] = kind
    await _safe(client, out)


async def _diary_sync(client: Client, msg: dict) -> None:
    out: dict = {"type": "diary", "op": "diary_sync"}
    prog = [0, 0]  # символов готово / всего: загрузка идёт минуты — окно показывает ход, а не вечное «Загружаем…»

    async def tick() -> None:
        while True:
            await asyncio.sleep(2)
            await _send_each(lambda _c: {"type": "diary", "op": "diary_progress", "done": prog[0], "total": prog[1]})
    ticker = asyncio.create_task(tick())
    try:
        out["sync"] = await history.sync(int(msg.get("since") or 0), int(msg.get("until") or time.time() * 1000), prog)
    except ValueError as exc:
        out["error"] = str(exc)
    except Exception as exc:  # сеть биржи — ошибка в окне, цикл команд не падает
        out["error"] = str(exc).split("\n")[0][:180]
    finally:
        ticker.cancel()
    out["view"] = diary.view(diary.parse_filter(msg.get("f") or {}))
    # загрузка идёт минуты: окно могло переподключиться (новый Client) — итог получают все, свой вид — только автор
    for c in list(clients):
        if c is not client:
            await _safe(c, {k: v for k, v in out.items() if k != "view"})
    await _safe(client, out)


async def _pf_cost(client: Client, key_id: str, coins: dict) -> None:
    try:
        clean = {str(c): float(a) for c, a in coins.items() if isinstance(a, (int, float))}
        await _safe(client, await portfolio.cost(key_id, clean))
    except Exception as exc:
        await _safe(client, {"type": "pf_cost", "keyId": key_id, "rows": [], "error": str(exc).split("\n")[0][:180]})


async def _portfolio(client: Client, force: bool) -> None:
    try:
        if portfolio.cached() is not None:  # прошлый снимок — сразу, свежий — как соберётся (первый заход на биржу 10–40 с)
            await _safe(client, portfolio.cached())
        await _safe(client, await portfolio.snapshot(force))
    except Exception as exc:  # сбой расчёта не роняет цикл команд
        await _safe(client, {"type": "portfolio", "error": str(exc).split("\n")[0][:180]})


async def _bots(client: Client, msg: dict) -> None:
    if update.updating and msg["type"] == "bot_start":
        await _safe(client, {**robots.snapshot(), "error": UPDATING})
        return
    await _safe(client, await robots.command(msg))


async def _spec(client: Client, msg: dict) -> None:
    try:
        out = {"type": "symbol_spec", "spec": await market.symbol_spec(str(msg.get("venue")), str(msg.get("kind")),
                                                                      str(msg.get("symbol")))}
    except ValueError as exc:
        out = {"type": "symbol_spec", "error": str(exc), "spec": None}
    await _safe(client, out)


async def _tester(client: Client, msg: dict) -> None:
    tester = pro("tester")

    try:
        if msg["type"] == "tester_catalog":
            await _safe(client, await asyncio.to_thread(tester.catalog))
        else:
            await tester.run(msg, lambda: broadcast(dict(tester.state)))
    except ValueError as exc:
        await _safe(client, {**tester.state, "error": str(exc)})


async def _pair_hist(client: Client, msg: dict) -> None:
    pid = str(msg.get("id") or "")[:200]
    until = msg.get("until")
    until = int(until) if isinstance(until, (int, float)) and until > 0 else None
    try:
        d = await research.history(pid, until)
    except Exception:
        d = None
    pts = [{"ts": p["ts"], "z": p["z"]} for p in (d or {}).get("points") or []]
    await _safe(client, {"type": "pair_hist", "id": pid, "older": bool(until), "points": pts})


_lab_jobs: dict[tuple[int, str], "threading.Event"] = {}
LAB_JOBS_MAX = 2  # бэктестов на окно одновременно: каждый — поток ядра


def _lab_ms(v) -> int:
    """Граница периода: мс или ISO 8601 (как в отчёте arbdesk.backtest/1)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v)
    from datetime import datetime

    return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)


def _lab_symbol(base: str, kind: str) -> str:
    """Монета модели (BTC) → рынок биржи: перп BTC/USDT:USDT, спот BTC/USDT."""
    return base if "/" in base else f"{base}/USDT:USDT" if kind == "perp" else f"{base}/USDT"


async def _lab_backtest(client: Client, msg: dict) -> None:
    import threading

    backtest, graph = pro("rules.backtest"), pro("rules.graph")

    job = str(msg.get("job") or "")[:40]
    out: dict = {"type": "lab_backtest", "job": job}
    key = (id(client), job)
    if not job or key in _lab_jobs or sum(1 for c, _ in _lab_jobs if c == id(client)) >= LAB_JOBS_MAX:
        await _safe(client, {**out, "error": {"code": "busy", "msg": "бэктест уже идёт — дождитесь или отмените"}})
        return
    ev = _lab_jobs[key] = threading.Event()
    prog = [0.0]

    async def tick() -> None:
        while True:
            await asyncio.sleep(0.5)
            await _safe(client, {**out, "state": "running", "progress": round(prog[0], 3)})
    ticker = asyncio.create_task(tick())
    try:
        doc = msg.get("model")
        if not isinstance(doc, dict) or not isinstance(doc.get("market"), dict):
            raise ValueError("нет модели стратегии")
        venue, kind = str(msg.get("exchange") or ""), str(doc["market"].get("type") or "")
        since, until = _lab_ms(msg.get("from")), _lab_ms(msg.get("to"))
        if not since < until:
            raise ValueError("период: from раньше to")
        g = graph.Graph(doc, msg.get("params"))  # проверка модели: ошибки → RulesError (ValueError)

        def fetch(v, s, k, tf):
            return lambda u: candles(v, _lab_symbol(s, k), k, tf, 1000, until=u)
        cache, data = history.CandleCache(), {}
        for base in doc["market"].get("symbols") or []:
            if ev.is_set():
                raise backtest.Cancelled()
            data[base] = await g.bars(cache, venue, kind, base, since, until, fetch)
        if ev.is_set():  # отменили, пока грузились свечи: движок проверяет отмену только раз в 2000 свечей
            raise backtest.Cancelled()
        base0 = next(iter(data), "")
        res = await asyncio.to_thread(
            backtest.run, doc, data, exchange=venue, fee_pct=market.taker(venue, kind, _lab_symbol(base0, kind)) * 100,
            slippage_pct=msg.get("slippage_pct"), funding=None,  # история фандинга пока не грузится — в отчёте «unavailable»
            params=msg.get("params"), start=since, cancel=ev, progress=lambda x: prog.__setitem__(0, float(x)),
            tv_compare=msg.get("tv_compare") is True)
        out.update(state="done", **res)
        if res.get("backtest_hash"):  # RBOT: прогон этой версии модели засчитан — условие LIVE бота правил
            rules_bot = pro("bots.rules_bot")
            rules_bot.note_backtest(rules_bot.run_hash(doc, msg.get("params")), res["backtest_hash"])
    except backtest.Cancelled:
        out["state"] = "cancelled"
    except ValueError as exc:  # модель, период, свечи: текст — окну; RulesError несёт список ошибок
        out["error"] = {"code": "bad_request", "msg": str(exc)[:300], "errors": getattr(exc, "errors", None)}
    except Exception as exc:  # сеть биржи и прочее — ошибка в окне, цикл команд не падает
        out["error"] = {"code": "failed", "msg": str(exc).split("\n")[0][:180]}
    finally:
        ticker.cancel()
        _lab_jobs.pop(key, None)
    await _safe(client, out)


async def _tg_test(client: Client) -> None:
    await _safe(client, {"type": "telegram_test", **await telegram_test()})


# Ответы trade.handle, когда ордер мог дойти (сверка по client_id, повтор запрещён)
UNKNOWN = ("статус ордера неизвестен", "нет связи с биржей")


class _Ref:
    """Ответы order_ack с ref запроса: строка карточки «Паники» узнаёт свой ответ среди параллельных закрытий;
    unknown — исход неизвестен, ядро сверяет, строка не даёт отправить снова."""

    def __init__(self, client, ref: str):
        self.client, self.ref = client, ref

    async def send(self, m: dict) -> None:
        if m.get("type") == "order_ack":
            m = {**m, "ref": self.ref, **({"unknown": True} if str(m.get("text") or "").startswith(UNKNOWN) else {})}
        await self.client.send(m)


async def _trade(client: Client, msg: dict) -> None:
    if msg.get("ref"):
        client = _Ref(client, str(msg["ref"]))
    if update.updating:
        await _safe(client, {"type": "order_ack", "ok": False, "text": UPDATING})
        return
    async with update.activity():
        await trade.handle(client, msg)


async def _panic(client: Client, msg: dict) -> None:
    if update.updating and msg.get("confirm") is True:
        await _safe(client, {"type": "order_ack", "ok": False, "text": UPDATING})
        return
    async with update.activity():
        await trade.panic(client, msg)


async def _pair(client: Client, msg: dict) -> None:
    fn = {"pair_open": arb_exec.open_pair, "pair_fix": arb_exec.fix_pair, "pair_close": arb_exec.close_pair,
          "pair_dismiss": arb_exec.dismiss_pair, "pair_check": arb_exec.check_pair}[msg["type"]]
    try:
        if update.updating:
            ok, text = False, UPDATING
        else:
            async with update.activity():
                ok, text = await fn(msg)
    except Exception as exc:  # деньги: любую ошибку показываем, а не теряем в логе
        ok, text = False, str(exc).split("\n")[0][:180]
    await _safe(client, {"type": "order_ack", "ok": ok, "text": text})


def fund_snapshot() -> dict:
    return {"type": "fund", "opps": fundarb.scan(), "rows": fundarb.public(), "auto": autoarb.public()}


async def _fund(client: Client, msg: dict) -> None:
    """F1/F2: снимок, открытие связки фандинга (LIVE — только с confirmLive, как у связок), авто и «сверено»."""
    kind = msg["type"]
    try:
        if kind == "fund_open":
            if update.updating:
                ok, text = False, UPDATING
            else:
                async with update.activity():
                    ok, text, _row = await fundarb.open_fund(msg)
            await _safe(client, {"type": "order_ack", "ok": ok, "text": text,
                                 "needLive": not ok and text == "live-ключ: нужно подтверждение"})
        elif kind == "fund_auto":
            autoarb.set_config({k: v for k, v in msg.items() if k != "type"})
        elif kind == "fund_resume":
            autoarb.resume()
    except Exception as exc:  # деньги: ошибку показываем, а не теряем в логе
        await _safe(client, {"type": "order_ack", "ok": False, "text": str(exc).split("\n")[0][:180]})
    await _safe(client, fund_snapshot())


async def _autoarb_loop():
    """F2: авто-фандинг по порогу — раз в AUTOARB_SEC (выключен по умолчанию; стоп при неизвестном исходе)."""
    while True:
        try:
            await autoarb.tick()
        except Exception as exc:
            print("autoarb", type(exc).__name__, str(exc)[:120], flush=True)
        await asyncio.sleep(AUTOARB_SEC)


async def _fundsync_loop():
    """F1: сверка выплат фандинга открытых связок — раз в fundarb.SYNC_SEC."""
    while True:
        try:
            await fundarb.sync_open()
        except Exception as exc:
            print("fundsync", type(exc).__name__, str(exc)[:120], flush=True)
        await asyncio.sleep(fundarb.SYNC_SEC)


# --- рассылка ---
async def broadcast(obj: dict) -> None:
    await _send_each(lambda _c: obj)


async def _send_each(make) -> None:
    """make(client) -> сообщение для этого подписчика (у каждого свой фильтр)."""
    dead = []
    for c in list(clients):
        try:
            # Медленный или зависший подписчик не должен останавливать котировки для всех.
            await asyncio.wait_for(c.send(make(c)), 3)
        except Exception:
            dead.append(c)
    for c in dead:
        unsubscribe(c)


async def send_spreads(rows: list[dict]) -> None:
    cache: dict[str, dict] = {}

    def make(c: Client):
        key = repr(sorted(c.view.items()))
        if key not in cache:
            mine, total = view.spreads(rows, c.view)
            cache[key] = {"type": "spreads", "rows": mine, "total": total}
        return cache[key]

    await _send_each(make)


async def send_funding(rows: list[dict]) -> None:
    cache: dict[str, dict] = {}

    def make(c: Client):
        key = repr(sorted(c.view.items()))
        if key not in cache:
            cache[key] = {"type": "funding", "rows": view.funding(rows, c.view), "total": len(rows)}
        return cache[key]

    await _send_each(make)


BOOKS_MAX = 8  # потоков стакана/ленты на подписчика: раскладка из 6 графиков + запас


def wanted_books() -> list[dict]:
    return [b for c in list(clients) for b in c.books] + flow.wanted()  # FLOW держит поток рынка, пока форма открыта


# --- жизненный цикл ---
def load() -> None:
    settings.load()
    vault.load()
    risk.load()


def _loop_errors(loop: asyncio.AbstractEventLoop, ctx: dict) -> None:
    """ccxt отвечает на ping биржи задачей pong без обработчика: на закрытом сокете — трассировка в лог на каждый
    обрыв. Это не ошибка ядра — одна строка; остальное — как обычно."""
    fut, exc = ctx.get("future"), ctx.get("exception")
    coro = fut.get_coro() if isinstance(fut, asyncio.Task) else None
    if isinstance(exc, ConnectionResetError) and getattr(coro, "__name__", "") == "pong":
        print("ws pong on closed socket:", exc, flush=True)
        return
    loop.default_exception_handler(ctx)


def start(extra: tuple = ()) -> None:
    """Запуск циклов в текущем asyncio-цикле. extra — циклы конкретного потребителя (обновление pip-версии)."""
    asyncio.get_running_loop().set_exception_handler(_loop_errors)
    asyncio.create_task(asyncio.to_thread(integrity.clean))  # заранее, чтобы первый ордер не ждал
    open_clients()
    start_pollers()
    _tasks.extend(asyncio.create_task(_supervise(fn)) for fn in (*LOOPS, *extra))


async def stop() -> None:
    tasks = list(_tasks)
    _tasks.clear()
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=5)
    await depth.stop()
    if robots:
        await robots.stop_all()  # до закрытия сессий: исполнитель не должен обратиться к закрытому клиенту
    await trade.shutdown()
    await portfolio.close()
    await close_clients()


async def _supervise(fn) -> None:
    """Цикл не должен умирать молча: CancelledError из ccxt/aiohttp — не повод остановить котировки."""
    name = fn.__name__.strip("_")
    while True:
        try:
            await fn()
        except asyncio.CancelledError as e:
            if asyncio.current_task().cancelling():
                raise
            loops.setdefault(name, {})["restarts"] = loops.get(name, {}).get("restarts", 0) + 1
            loops[name]["lastError"] = f"CancelledError {e}"[:200]
            print("loop", name, "cancelled from inside, restart")
        except Exception as e:
            loops.setdefault(name, {})["restarts"] = loops.get(name, {}).get("restarts", 0) + 1
            loops[name]["lastError"] = repr(e)[:200]
            print("loop", name, repr(e))
        await asyncio.sleep(1)


def _beat(name: str) -> None:
    loops.setdefault(name, {})["beat"] = int(time.time())


async def _tick_loop():
    last = {"depth": 0.0, "live": 0.0}
    while True:
        try:
            set_seen()  # Telegram подключили или отключили в настройках — режим опроса следом
            rows = build_cross()
            now = time.monotonic()
            if now - last["depth"] >= 2:  # раз в ~2 с: стаканы верхних строк для спреда на объём
                last["depth"] = now
                depth.refresh(rows)
            depth.annotate(rows)
            transfers.annotate(rows)
            if now - last["live"] >= 10:  # раз в ~10 с: WS-цены для позиций, открытых стаканов и верхних строк
                last["live"] = now
                legs = hot_legs() + [(b["venue"], b.get("kind") or "perp", b["symbol"])
                                     for b in wanted_books() if b.get("venue") and b.get("symbol")]
                fresh = time.time() - 15
                for leg, at in list(coin_legs.items()):
                    if at < fresh:
                        coin_legs.pop(leg)
                legs += list(coin_legs)
                legs += market.row_legs(rows, [view.spreads(rows, c.view, market.LIVE_VIEW_ROWS)[0]
                                               for c in list(clients) if c.scan])  # видимые строки + топ спредов
                sync_live(list(dict.fromkeys(legs)))
            alerts.check_spreads(rows)
            if lines:
                lines.check(market.quotes)
            await send_spreads(rows)
            _beat("tick_loop")
        except Exception as e:
            print("tickers", e)
        await asyncio.sleep(0.4 if market.scan_fast else 2)  # M7: сканер не виден — котировки раз в ~3 с (алерты) или ~12 с


FUNDING_PART_SEC = 3  # FV-20: пока опрос идёт, уже полученные ставки — подписчикам с этим шагом


async def _poll_funding_partial() -> None:
    """Опрос всех бирж ждёт самую медленную (Gate отвечает до минуты): первая таблица фандинга приходила через
    1–2 мин после старта. Пока опрос идёт, ставки, которые уже есть, уходят подписчикам."""
    poll = asyncio.create_task(poll_funding())
    sent = len(market.funding)
    try:
        while not poll.done():
            await asyncio.wait({poll}, timeout=FUNDING_PART_SEC)
            if not poll.done() and len(market.funding) != sent:
                sent = len(market.funding)
                await send_funding(build_funding())
        await poll
    finally:
        poll.cancel()


async def _funding_loop():
    while True:
        try:
            await _poll_funding_partial()
            rows = build_funding()
            alerts.check_funding(rows)
            await send_funding(rows)
        except Exception as e:
            print("funding", e)
        await asyncio.sleep(30)


async def _transfer_loop():
    await asyncio.sleep(20)  # сначала котировки
    while True:
        await transfers.poll()
        await asyncio.sleep(60)


async def _research_loop():
    await asyncio.sleep(12)
    while True:
        try:
            run = asyncio.create_task(research.run())
            await asyncio.sleep(0)  # FV-20: «грузим свечи» видно сразу, а не «ждём» до конца расчёта (~1 мин)
            await broadcast({"type": "pairs", "rows": research.rows(), "research": research.info()})
            await run
            await broadcast({"type": "pairs", "rows": research.rows(), "research": research.info()})
        except Exception as e:
            print("research", e)
        await asyncio.sleep(30 * 60 if research.rows() else 60)  # первый расчёт сорвался (сеть) — повтор через минуту


def _risk_msg() -> dict:
    return {"type": "risk", "rows": risk.rows()}


async def _risk_refresh(key_id: str) -> None:
    """Пересчитать дневной результат ключа по журналу биржи (perp-сессия; нет её — spot)."""
    s = trade._sessions.get((key_id, "perp")) or trade._sessions.get((key_id, "spot"))
    if s is not None:
        await risk.refresh(s)
        await broadcast(_risk_msg())


async def _risk_loop():
    """Пока у ключа есть дневной стоп или серия — результат дня раз в минуту: полоса «использовано» и блок видны
    до попытки ордера."""
    while True:
        for k in risk.watched():
            try:
                await _risk_refresh(k)
            except Exception as exc:
                print("risk", k, type(exc).__name__, str(exc)[:120], flush=True)
        await asyncio.sleep(risk.REFRESH_SEC)


def liq_rows() -> list[tuple]:
    """Позиции открытых ключей и расстояние до ликвидации: цена — живая котировка сканера (не старше минуты),
    иначе марк из позиции; без цены ликвидации от биржи — None (не выдумываем)."""
    out = []
    now = time.time()
    for s in list(trade._sessions.values()):
        if s.kind != "perp" or s.positions is None:
            continue
        for p in s.positions.positions:
            if not p.size:
                continue
            q = market.quotes.get(market._key(s.venue, "perp", p.symbol))
            mark = (q["bid"] + q["ask"]) / 2 if q and now - q["seen"] < 60 else p.mark_price
            out.append((s.key_id, s.venue, p.symbol, p.side, portfolio.liq_pct(p.side, mark, p.liquidation_price), portfolio.liq_price(p)))
    return out


async def _liq_loop():
    while True:
        await asyncio.sleep(15)
        try:
            alerts.check_liq(liq_rows())
        except Exception as exc:
            print("liq", type(exc).__name__, str(exc)[:120], flush=True)


async def _tg_loop():
    while True:
        try:
            await poll_bot()
        except Exception:
            pass
        await asyncio.sleep(2.5)


async def _book_loop():
    while True:
        seen: dict[str, dict] = {}
        for b in wanted_books():
            k = f"{b.get('venue')}|{b.get('kind')}|{b.get('symbol')}"
            # tape — только лента (доп. графики раскладки); если кому-то нужен и стакан — поток полный
            tape = bool(b.get("tape")) and seen.get(k, {}).get("tape", True)
            prev = seen.get(k)
            base = prev if prev and b.get("tape") and not prev.get("tape") else b  # demo/live решает полный поток
            seen[k] = {**base, "tape": tape}
        sync_watch(list(seen.values()))
        await asyncio.sleep(0.4)


async def _feed_loop():
    while True:
        msg = await book_feed().get()
        await broadcast(msg)


LOOPS = (_tick_loop, _funding_loop, _research_loop, _tg_loop, _book_loop, _feed_loop, _transfer_loop,
         *((robots.loop,) if robots else ()), _risk_loop,
         _liq_loop, *((_autoarb_loop, _fundsync_loop) if autoarb else ()))  # фоновые задачи ядра (hub.start)
