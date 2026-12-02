"""Условные ордера: стоп-вход, трейлинг-стоп, OCO.

Нативно — через bytx (`ex.supports(...)`: биржа умеет и это проверено на бирже). Иначе — на стороне ArbDesk, с пометкой
«работает, пока открыт ArbDesk»: стоп-вход — ядро следит за ценой и по триггеру шлёт обычный ордер (integrity, риск и
брокерская метка — как у кнопок); трейлинг — `bytx.algos.trailing_stop` с защитным SL на бирже. OCO на стороне ArbDesk
нет: где биржа не умеет — так и пишем. «Не проверено на бирже» в bytx — для ArbDesk то же, что «не умеет».
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools

from bytx import errors
from bytx.conditional import TRIGGERS
from bytx.order_params import owns

from . import integrity, risk

FEATURES = ("stop_entry", "trailing", "oco")
POLL_SEC = 1.0          # стоп-вход на стороне ArbDesk: как часто смотрим цену
_ids = itertools.count(1)
_runs: dict[str, "Run"] = {}                          # клиентские стоп-входы и трейлинги
_known: dict[tuple[str, str], dict[str, dict]] = {}   # (ключ, рынок) → нативные строки прошлого чтения: id → строка
_ocos: dict[tuple[str, str], dict[str, str]] = {}     # (ключ, рынок) → id OCO, поставленных отсюда → символ
_mine_gone: set[str] = set()                          # сняли сами — исчезновение не «сработал»
_syms: dict[tuple[str, str], set[str]] = {}          # (ключ, рынок) → символы с нативными стоп-входами отсюда


def caps(session) -> dict:
    """Что умеет ключ на этом рынке: native / client / none и триггеры. Без сети."""
    perp, ex, out = session.kind == "perp", session.ex, {}
    for f in FEATURES:
        if (f == "oco" and perp) or (f == "trailing" and not perp):
            out[f] = {"how": "none"}
        elif ex.supports(f):
            out[f] = {"how": "native", "triggers": [t for t in TRIGGERS if ex.supports(f, trigger_by=t)]}
        elif f == "oco":
            out[f] = {"how": "none"}
        else:
            out[f] = {"how": "client", "triggers": ["last", "mark"] if perp else ["last"]}
    return out


class Run:
    """Условный ордер на стороне ArbDesk (стоп-вход или трейлинг)."""

    def __init__(self, session, kind: str, symbol: str, side: str, **info) -> None:
        self.id = f"ad-{kind}-{next(_ids)}"
        self.session, self.kind, self.symbol, self.side, self.info = session, kind, symbol, side, info
        self.task: asyncio.Task | None = None
        self.algo = None
        self.state = "open"

    def row(self) -> dict:
        level = getattr(self.algo, "level", None) if self.algo is not None else None
        return {"id": self.id, "src": "client", "kind": self.kind, "symbol": self.symbol, "side": self.side,
                "state": self.state, "level": level, **self.info}


def _num(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


async def _broadcast(text: str, ok: bool = True) -> None:
    from .hub import broadcast
    from .trade import exchange_hint

    await broadcast({"type": "order_ack", "ok": ok, "text": text if ok else exchange_hint(text)})


async def _price(ex, symbol: str, by: str) -> float | None:
    t = await ex.ticker(symbol)
    return (t.mark if by == "mark" else None) or t.last


async def _client_stop(run: Run) -> None:
    """Ждём пересечения триггера в сторону, заданную при постановке, и шлём обычный ордер — один раз, без повтора."""
    from . import trade

    s, i = run.session, run.info
    ex = s.ex
    while True:
        try:
            px = await _price(ex, run.symbol, i["by"])
        except Exception:
            px = None
        if px and (px >= i["trigger"] if i["dir"] == "up" else px <= i["trigger"]):
            break
        await asyncio.sleep(POLL_SEC if px else 3 * POLL_SEC)
    run.state = "triggered"
    name = f"стоп-вход {run.side} {run.symbol} @ {i['trigger']:g}"
    try:
        why = await integrity.gate(s)
        notional = i.get("notional") or (i.get("size") or 0) * px
        # проверка риска → отправка → учёт под замком ключа, как у кнопок: два стоп-входа разом не проходят оба (ревью F-09)
        async with trade._order_lock(s) if risk.limits(s.key_id) else contextlib.nullcontext():
            if not why and risk.limits(s.key_id):
                why = await risk.check(s, run.symbol, run.side, notional, False)
            if why:
                run.state = "failed"
                await _broadcast(f"{name}: сработал, ордер не отправлен — {why}", False)
                return
            amount = {"size": i["size"]} if i.get("size") else {"notional": i["notional"]}
            if not i.get("price") and s.kind == "spot" and "notional" in amount:
                amount = {"size": i["notional"] / px}  # рыночный спот на сумму — в монетах (как у кнопки «рынок»)
            how = {"type": "limit", "price": i["price"]} if i.get("price") else {"type": "market"}
            order = await ex.ws_place_order(run.symbol, run.side, **amount, **how)
            if not i.get("price") and s.kind == "perp":
                risk.sent_market(s, run.symbol, run.side, notional)
            integrity.after_order(s, order)
            trade._remember(s, order)
        run.state = "done"
        await _broadcast(f"{name}: сработал → ордер {order.id}")
        await trade.push_orders(s)
    except (errors.OrderStatusUnknown, errors.UnknownOutcome) as exc:
        run.state = "failed"
        cid = getattr(exc, "client_order_id", None) or "—"
        await _broadcast(f"{name}: статус ордера неизвестен (client_id {cid}), сверяю с биржей — не повторяйте", False)
        asyncio.create_task(trade._reconcile(s))
    except Exception as exc:
        run.state = "failed"
        await _broadcast(f"{name}: сработал, ордер отклонён — {str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__}", False)


async def _client_trailing(run: Run) -> None:
    try:
        res = await run.algo.wait()
        run.state = "done" if res.status == "done" else res.status
        await _broadcast(f"трейлинг {run.symbol}: {res.status} ({res.reason or '—'})", res.status != "failed")
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        run.state = "failed"
        await _broadcast(f"трейлинг {run.symbol}: {exc}", False)


def _start(run: Run, coro) -> None:
    _runs[run.id] = run
    run.task = asyncio.create_task(coro)
    run.task.add_done_callback(lambda _t: _runs.pop(run.id, None) if run.state != "open" else None)


def _trow(o) -> dict:
    return {"id": o.id, "src": "native", "kind": o.kind, "symbol": o.symbol, "side": o.side, "state": o.state or "open",
            "trigger": o.trigger_price, "by": o.trigger_by, "price": o.price,
            "size": o.size, "callbackPct": o.callback_pct, "callback": o.callback, "activation": o.activation_price,
            "positionSide": o.position_side, "clientId": o.client_id}


async def place(socket, session, symbol: str, msg: dict) -> str:
    """Поставить условный ордер. Возвращает текст ответа; ошибки биржи — исключением (ответ даёт trade.handle)."""
    ex, what = session.ex, msg.get("cond")
    cap = caps(session).get(what) if what in FEATURES else None
    if not cap or cap["how"] == "none":
        return "!" + {"oco": "OCO — только на споте, где биржа ставит его сама" if session.kind == "perp" else
                      "OCO: биржа не умеет (или это не проверено на бирже) — поставьте TP и стоп отдельно",
                      "trailing": "трейлинг — только на позицию перпа"}.get(what, "неизвестный условный ордер")
    by = msg.get("triggerBy") or "last"
    if what != "oco" and by not in cap["triggers"]:
        return f"!триггер {by}: биржа даёт {', '.join(cap['triggers']) or '—'}"
    if what == "stop_entry":
        side, trig, price = msg.get("side"), _num(msg.get("trigger")), _num(msg.get("price"))
        size, notional = _num(msg.get("size")), _num(msg.get("notional"))
        if side not in ("buy", "sell") or not trig or bool(size) == bool(notional):
            return "!нужны сторона, триггер и объём (в монете или в USDT)"
        if risk.limits(session.key_id):
            why = await risk.check(session, symbol, side, notional or size * (price or trig), False)
            if why:
                return "!" + why
        amount = {"size": size} if size else {"notional": notional}
        if cap["how"] == "native":
            o = await ex.place_trigger_order(symbol, side, trigger_price=trig, trigger_by=by, price=price, **amount)
            _syms.setdefault((session.key_id, session.kind), set()).add(symbol)
            integrity.after_order(session, o)
            return f"стоп-вход на бирже: {side} {symbol} при {by} {trig:g}" + (f" → лимит {price:g}" if price else " → рынок")
        now = await _price(ex, symbol, by)
        if not now:
            return "!нет цены — стоп-вход на стороне ArbDesk не поставить"
        if trig == now:
            return "!триггер равен текущей цене — поставьте обычный ордер"
        run = Run(session, "stop_entry", symbol, side, trigger=trig, by=by, price=price, dir="up" if trig > now else "down",
                  **amount)
        _start(run, _client_stop(run))
        return f"стоп-вход на стороне ArbDesk (работает, пока открыт ArbDesk): {side} {symbol} при {by} {trig:g}"
    if what == "trailing":
        side = msg.get("positionSide")
        pct, act, size = _num(msg.get("callbackPct")), _num(msg.get("activation")), _num(msg.get("size"))
        pos = session.positions.get(symbol, side) if session.positions is not None and side in ("long", "short") else None
        if pos is None or not pos.size:
            return "!трейлинг ставится на открытую позицию — позиции нет"
        if not pct:
            return "!нужен откат, %"
        if size and size > pos.size:
            return "!объём трейлинга больше позиции"
        if cap["how"] == "native":
            o = await ex.place_trailing_stop(symbol, side, callback_pct=pct, activation_price=act, size=size, trigger_by=by)
            integrity.after_order(session, o)
            return f"трейлинг на бирже: {symbol} {side}, откат {pct:g}%" + (f" от {act:g}" if act else "")
        algo = ex.algos.trailing_stop(symbol, side, distance_pct=pct, activation_price=act, size=size,
                                      price_source="mark" if by == "mark" else "last", exchange_stop=True)
        run = Run(session, "trailing", symbol, "sell" if side == "long" else "buy", positionSide=side, callbackPct=pct,
                  activation=act, by=by, size=size)
        run.algo = algo
        _start(run, _client_trailing(run))
        return f"трейлинг на стороне ArbDesk (работает, пока открыт ArbDesk; на бирже стоит защитный SL): {symbol} {side} {pct:g}%"
    side, tp, stop = msg.get("side"), _num(msg.get("tp")), _num(msg.get("stop"))
    size, notional = _num(msg.get("size")), _num(msg.get("notional"))
    if side not in ("buy", "sell") or not tp or not stop or bool(size) == bool(notional):
        return "!нужны сторона, цена TP, цена стопа и объём"
    if notional:
        now = await _price(ex, symbol, "last")
        if not now:
            return "!нет цены для пересчёта суммы — укажите объём в монете"
        size = notional / now
    if side == "buy":  # покупка OCO — открытие: дневной стоп, серия, пределы (ревью M4)
        ref = await _price(ex, symbol, "last") if not notional else now
        why = await risk.check(session, symbol, side, size * (ref or 0), False)
        if why:
            return "!" + why
    o = await ex.place_oco(symbol, side, size=size, take_profit_price=tp, stop_price=stop,
                           stop_limit_price=_num(msg.get("stopLimit")))
    _ocos.setdefault((session.key_id, session.kind), {})[o.id] = symbol
    for leg in o.legs:
        integrity.after_order(session, leg)
    return f"OCO на бирже: {side} {symbol} · TP {tp:g} · стоп {stop:g}"


async def cancel(session, symbol: str, msg: dict) -> str:
    oid = str(msg.get("orderId") or "")
    run = _runs.get(oid)
    if run is not None:
        if run.session is not session:
            return "!это условный ордер другого ключа"
        if run.state == "triggered":  # ордер уже уходит: прервать отправку посередине — исход неизвестен (ревью L3)
            return "!стоп-вход уже сработал, ордер отправляется — итог придёт сообщением"
        run.state = "canceled"
        if run.algo is not None:
            await run.algo.cancel("user")  # снимает и защитный SL на бирже
        if run.task is not None:
            run.task.cancel()
        _runs.pop(oid, None)
        return "условный ордер ArbDesk снят"
    _mine_gone.add(oid)  # заранее: событие исчезновения может прийти раньше ответа на снятие
    try:
        if oid in _ocos.get((session.key_id, session.kind), {}):
            await session.ex.cancel_oco(symbol, oid)
            _ocos[(session.key_id, session.kind)].pop(oid, None)
            return "OCO снят"
        await session.ex.cancel_trigger_order(symbol, oid)
    except BaseException:
        _mine_gone.discard(oid)  # не снят — его срабатывание надо сообщить (ревью L4)
        raise
    return "условный ордер снят"


async def rows(session, symbol: str) -> list[dict]:
    """Строки панели по символу: нативные с биржи + свои OCO + на стороне ArbDesk. Исчезнувший нативный — сообщаем,
    сработал он или снят (по ответу биржи на чтение по id)."""
    ex, key = session.ex, (session.key_id, session.kind)
    out: list[dict] = []
    c = caps(session)
    if any(c[f]["how"] == "native" for f in ("stop_entry", "trailing")):
        fresh = {o.id: _trow(o) for o in await ex.trigger_orders(symbol)}
        old = {i: r for i, r in _known.get(key, {}).items() if r["symbol"] == symbol}
        for oid in old.keys() - fresh.keys():
            if oid in _mine_gone:
                _mine_gone.discard(oid)
                continue
            asyncio.create_task(_gone(session, symbol, old[oid]))
        known = {i: r for i, r in _known.get(key, {}).items() if r["symbol"] != symbol}
        _known[key] = {**known, **fresh}
        out += list(fresh.values())
    for oid, sym in list(_ocos.get(key, {}).items()):
        if sym != symbol:
            continue
        try:
            o = await ex.oco_order(symbol, oid)
        except Exception:
            continue
        if o.state != "open":
            _ocos[key].pop(oid, None)
            if oid not in _mine_gone:
                await _broadcast(f"OCO {symbol}: {'исполнен' if o.state == 'done' else 'снят'}")
            continue
        legs = {lg.type: lg for lg in o.legs}
        out.append({"id": o.id, "src": "native", "kind": "oco", "symbol": symbol, "side": o.side, "state": o.state,
                    "price": next((lg.price for lg in o.legs if lg.price), None), "size": o.legs[0].size if o.legs else None,
                    "clientId": o.client_id, "legs": sorted(legs)})
    out += [r.row() for r in list(_runs.values()) if r.session is session and r.symbol == symbol]
    return out


async def _gone(session, symbol: str, row: dict) -> None:
    try:
        o = await session.ex.trigger_order(symbol, row["id"])
        state, fill = o.state, o.fill_order_id
    except Exception:
        state, fill = None, None
    name = {"stop_entry": "стоп-вход", "trailing": "трейлинг"}.get(row["kind"], "условный ордер")
    if state == "triggered":
        await _broadcast(f"{name} {symbol} сработал" + (f" → ордер {fill}" if fill else ""))
        from . import trade

        await trade._reconcile(session)  # WS позиций не у всех бирж (Gate demo) — позицию от срабатывания сверяем по REST
    else:
        await _broadcast(f"{name} {symbol}: {'снят биржей' if state == 'canceled' else 'больше не стоит на бирже'}")


async def drop_trailing(session, symbol: str, side: str) -> None:
    """Позицию закрыли целиком: свой нативный трейлинг снимаем сами — Binance его при закрытии не снимает."""
    ex = session.ex
    if not ex.supports("trailing"):
        return
    for o in await ex.trigger_orders(symbol, kinds=("trailing",)):
        if o.position_side in (side, None) and owns(o, ex.client_id_prefix, session.venue):
            _mine_gone.add(o.id)
            await ex.cancel_trigger_order(symbol, o.id)


async def drop_entries(session) -> int:
    """«Паника»: свои стоп-входы (нативные — по тегу ArbDesk, на стороне ArbDesk — все) снять, иначе после закрытия
    позиции стоп-вход открыл бы новую. Трейлинги — закрывающие, их не трогаем."""
    n = 0
    for run in [r for r in list(_runs.values()) if r.session is session and r.kind == "stop_entry"]:
        if run.state == "triggered" and run.task is not None:
            await asyncio.wait([run.task])  # ордер уже уходит: ждём исход, его позицию паника закроет (ревью F-05)
            continue
        await cancel(session, run.symbol, {"orderId": run.id})
        n += 1
    for o in await native_entries(session):
        await session.ex.cancel_trigger_order(o.symbol, o.id)
        _mine_gone.add(o.id)
        n += 1
    return n


async def native_entries(session) -> list:
    """Свои нативные стоп-входы на бирже — с биржи, а не из памяти процесса: после перезапуска ArbDesk память пуста
    (ревью M1). Без символа, где биржа умеет; иначе — по символам позиций, ордеров и известных стоп-входов."""
    ex = session.ex
    if not ex.supports("stop_entry"):
        return []
    try:
        rows = await ex.trigger_orders(None, kinds=("stop_entry",))
    except Exception:
        key = (session.key_id, session.kind)
        syms = _syms.get(key, set()) | {r["symbol"] for r in _known.get(key, {}).values()} \
            | {p.symbol for p in (session.positions.positions if session.positions is not None else []) if p.size} \
            | {o.symbol for o in session.orders.open_orders}
        rows = [o for sym in sorted(syms) for o in await ex.trigger_orders(sym, kinds=("stop_entry",))]
    return [o for o in rows if owns(o, ex.client_id_prefix, session.venue)]


async def entries_now(session) -> int:
    """Для списка «паники»: свои стоп-входы на стороне ArbDesk и нативные — прочитанные с биржи сейчас."""
    local = sum(1 for r in _runs.values() if r.session is session and r.kind == "stop_entry")
    try:
        return local + len(await asyncio.wait_for(native_entries(session), 8))
    except Exception:
        return entry_count(session)  # биржа не ответила — что видела панель; снятие всё равно перечитает


def entry_count(session) -> int:
    """Для списка «паники» без сети: свои стоп-входы на стороне ArbDesk и нативные из последнего чтения панели."""
    key, ex = (session.key_id, session.kind), session.ex
    native = [r for r in _known.get(key, {}).values() if r["kind"] == "stop_entry"
              and owns(r.get("clientId"), getattr(ex, "client_id_prefix", None), session.venue)]
    return len(native) + sum(1 for r in _runs.values() if r.session is session and r.kind == "stop_entry")


def stop_session(session) -> None:
    """Ключ закрыт или программа выходит: задачи на стороне ArbDesk останавливаем без отмены — защитный SL трейлинга
    остаётся на бирже."""
    for run in [r for r in list(_runs.values()) if r.session is session]:
        if run.task is not None:
            run.task.cancel()
        if run.algo is not None and run.algo._task is not None:
            run.algo._task.cancel()
        _runs.pop(run.id, None)

