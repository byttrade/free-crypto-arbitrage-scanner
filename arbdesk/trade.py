"""Лимитки, правка и позиции по приватному сокету bytx.

Браузер шлёт команды в тот же /ws. На биржу уходят ws_place_order / ws_amend_order /
ws_cancel_order. Открытые ордера и позиции читает приватный поток (order_tracker,
position_tracker): один REST-снимок при подключении, дальше только сокет.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

import ccxt

from bytx import create_exchange, errors
from bytx.exchanges import tp_sl_trigger_by
from bytx.order_params import numeric_client_id, numeric_client_id_prefix, owns

from . import cond, integrity, portfolio, pro, vault

paper = pro("paper")  # бумажные счета — Pro
from .market import proxy_for, taker
from . import risk

_lock = asyncio.Lock()
TPSL_RETRY_SEC = 30.0
TPSL_GAP_SEC = 1.0  # между чтениями TP/SL сессии: пачка по чужим позициям общего счёта ловит 100410 BingX на минуты
_now = time.monotonic  # отдельное имя: тест двигает время, не трогая часы цикла asyncio
_sessions: dict[tuple[str, str], "Session"] = {}


class Session:
    def __init__(self, row: dict, kind: str, ex, orders, positions) -> None:
        self.key_id = row["id"]
        self.venue = row["venue"]
        # S1: флаг demo не подтверждён подписью ядра — для проверок ключ live (подтверждение, без Python-роботов);
        # хост биржи — по row["demo"]. "verified" всегда есть в vault.opened(); умолчание — для строк тестов
        self.demo = bool(row["demo"]) and row.get("verified", True) is not False
        self.kind = kind
        self.ex = ex
        self.orders = orders
        self.positions = positions
        self.guard = None  # integrity.Guard, created on the first order
        self.tpsl: dict[tuple[str, str], dict] = {}  # (символ, сторона позиции) → {"tp", "tpId", "sl", "slId"}
        self.tpsl_seen: set[str] = set()  # символы, по которым TP/SL уже читали с биржи
        self.tpsl_retry: dict[str, float] = {}  # символ → когда снова прочитать TP/SL (чтение не удалось)
        self.tpsl_lock = asyncio.Lock()  # чтения TP/SL — по одному, с паузой TPSL_GAP_SEC
        self.tpsl_at = float("-inf")
        self.filled: set[str] = set()  # id ордеров, об исполнении которых уже сообщили
        self.soon: set[str] = set()  # «orders» / «positions» уже запланированы: пачка обновлений — одно сообщение
        self.post_only: set[str] = set()  # свои post-only в книге: снятие биржей (цена забрала бы ликвидность) — сообщить
        self.warm = None  # задача прогрева WS-соединения ордеров (bytx warm_orders)


def kick() -> None:
    asyncio.create_task(sync())


RETRY_SEC = (15, 30, 60, 120, 300)  # повтор подключения после сетевого сбоя: пауза растёт до 5 минут
_fails: dict[tuple[str, str], int] = {}
_retry: dict[tuple[str, str], asyncio.Task] = {}  # одна отложенная попытка на (ключ, рынок) — без размножения цепочек


def _retry_later(key: tuple[str, str], exc: Exception) -> None:
    """Сеть или биржа не ответили при запуске сессии — подключиться снова позже (иначе рынок молчит до переоткрытия
    ключей). Отказ по существу (ключ, «биржа этого не умеет») не повторяем."""
    if not isinstance(exc, (ccxt.NetworkError, OSError, asyncio.TimeoutError)):
        return
    if (t := _retry.get(key)) is not None and not t.done():
        return
    n = _fails.get(key, 0)
    _fails[key] = n + 1

    async def again() -> None:
        await asyncio.sleep(RETRY_SEC[min(n, len(RETRY_SEC) - 1)])
        _retry.pop(key, None)
        async with _lock:  # поднимаем только свою сессию, если ключ ещё открыт и сессии нет
            row = next((r for r in vault.opened() if r["id"] == key[0]), None)
            if row is not None and key not in _sessions:
                await _start(row, key[1])
    _retry[key] = asyncio.create_task(again())


async def shutdown() -> None:
    for t in _retry.values():
        t.cancel()
    _retry.clear()
    async with _lock:
        for key in list(_sessions):
            await _stop(_sessions.pop(key))


# Статус торговой сессии по ключу и рынку — окну и вебу: подключается / работает / переподключается / ошибка.
_status: dict[tuple[str, str], dict] = {}
_GAP = ("disconnected", "reconnecting", "stale")
_PRIVATE = ("orders", "positions", "balance", "fills", "my_trades")


def _status_msg() -> dict:
    return {"type": "trade_status", "rows": list(_status.values())}


async def _push_status() -> None:
    from .hub import broadcast

    await broadcast(_status_msg())


async def _set_status(row: dict, kind: str, state: str, text: str = "") -> None:
    _status[(row["id"], kind)] = {"keyId": row["id"], "venue": row["venue"], "kind": kind, "demo": bool(row.get("demo")),
                                  "state": state, "text": text}
    await _push_status()


def _on_stream_state(key: tuple[str, str], ev) -> None:
    """ex.stream.on_state: разрыв приватного потока — «переподключается», снова на связи — «работает»."""
    cur = _status.get(key)
    if cur is None or ev.kind not in _PRIVATE:
        return
    state = "reconnecting" if ev.state in _GAP else "ok" if ev.state == "connected" else \
        "error" if ev.state == "stopped" else None
    if state is None or state == cur["state"]:
        return
    cur.update(state=state, text=str(ev.error or "")[:160] if state == "error" else "")
    try:
        asyncio.get_running_loop().create_task(_push_status())
    except RuntimeError:
        pass  # вне цикла (тесты) — отдадим со следующим снимком


_signed: dict[str, bool] = {}  # key_id → флаг demo, подтверждённый сверкой (для сессий, что ещё подключались)


def set_demo(key_id: str, demo: bool) -> None:
    """vault подтвердил флаг ключа после сверки с биржей — сессиям, поднятым до неё."""
    _signed[key_id] = bool(demo)
    for (kid, _kind), s in _sessions.items():
        if kid == key_id:
            s.demo = bool(demo)


def _drop_status(key: tuple[str, str]) -> None:
    _status.pop(key, None)


async def sync() -> None:
    async with _lock:
        opened = vault.opened()
        wanted = {(row["id"], kind) for row in opened for kind in ("perp", "spot")}
        for key in list(_sessions):
            if key not in wanted:
                await _stop(_sessions.pop(key))
                _drop_status(key)
        for key in [k for k in _status if k not in wanted]:  # ключ закрыли, а сессия так и не поднялась
            _drop_status(key)
        # параллельно: медленная биржа (таймаут demo-API) не держит остальные ключи; _start ловит свои ошибки сам
        await asyncio.gather(*(_start(row, kind) for row in opened for kind in ("perp", "spot")
                               if (row["id"], kind) not in _sessions))


async def _start(row: dict, kind: str) -> None:
    market = "spot" if kind == "spot" else "swap"
    # Тег ArbDesk в client_id (hex и строчные — годится и Hyperliquid, и BingX): по нему после закрытия снимаем только свои TP/SL.
    tag = numeric_client_id_prefix(CLIENT_TAG) if numeric_client_id(row["venue"], market) else CLIENT_TAG
    await _set_status(row, kind, "connecting")
    try:
        ex = create_exchange(
            row["venue"],
            **vault.auth(row["venue"], row, market),
            demo=bool(row["demo"]),
            market=market,
            # Перпы OKX и Bitget без явного режима маржи ордер не принимают.
            margin_mode="cross" if kind == "perp" else None,
            proxy=proxy_for(row["venue"]),
            timeout=20,
            retries=0,
            client_id_prefix=tag,
        )
        await ex.connect()
    except Exception as exc:
        print("trade connect", row["venue"], kind, type(exc).__name__, str(exc)[:160], flush=True)
        await _set_status(row, kind, "error", f"{type(exc).__name__}: {str(exc).splitlines()[0][:160] if str(exc) else ''}")
        _retry_later((row["id"], kind), exc)
        return
    orders = ex.order_tracker()
    positions = ex.position_tracker() if kind == "perp" else None
    session = Session(row, kind, ex, orders, positions)
    if row["id"] in _signed:  # D1: сверка закончилась, пока шёл connect, — row из снимка до подписи
        session.demo = _signed[row["id"]]
    _sessions[(row["id"], kind)] = session
    try:
        orders.on_update(lambda order: _on_order(session, order))
        await orders.start()
        if positions is not None:
            positions.on_update(lambda pos: _on_position(session, pos))
            await positions.start()
            # TP/SL позиций — фоном, вне общего лока: на demo-счёте со ~100 позиций чтение по одному с паузой шло
            # минуты, и всё это время ждали новые ключи и выход (ревью M8)
            syms = [p.symbol for p in positions.positions if p.size and p.symbol not in session.tpsl_seen]
            session.tpsl_seen.update(syms)  # уже читается из on_update при старте трекера — не дважды
            if syms:
                asyncio.create_task(_tpsl_all(session, syms))
        await push_orders(session)
        await push_positions(session)
        try:
            ex.stream.on_state(lambda ev: _on_stream_state((row["id"], kind), ev))
        except Exception:
            pass  # без событий потока статус всё равно «работает» после старта
        await _set_status(row, kind, "ok")
        _fails.pop((row["id"], kind), None)
        if getattr(ex, "warm_orders", None) is not None:  # bytx с прогревом; старый — без него
            session.warm = asyncio.create_task(_keep_warm(ex))
    except Exception as exc:
        _sessions.pop((row["id"], kind), None)
        await _stop(session)
        print("trade watch", row["venue"], kind, type(exc).__name__, str(exc)[:160], flush=True)
        await _set_status(row, kind, "error", f"{type(exc).__name__}: {str(exc).splitlines()[0][:160] if str(exc) else ''}")
        _retry_later((row["id"], kind), exc)


WARM_SEC = 60.0  # проверка WS-соединения ордеров: открыто — ничего не шлём; упало — откроем до следующей связки


async def _keep_warm(ex) -> None:
    """Держать WS-соединение ордеров открытым (Binance WS API, Bybit v5/trade): первая нога связки не платит
    за TCP+TLS+рукопожатие. Там, где ордера идут по REST или по соединению приватных потоков, — ничего не делает."""
    while True:
        try:
            if not await ex.warm_orders():
                return
        except Exception:
            pass
        await asyncio.sleep(WARM_SEC)


async def _stop(session: Session) -> None:
    if session.warm is not None:
        session.warm.cancel()
    cond.stop_session(session)
    for tracker in (session.positions, session.orders):
        if tracker is None:
            continue
        try:
            await tracker.stop()
        except Exception:
            pass
    try:
        await session.ex.close()
    except Exception:
        pass


def _find(venue: str, kind: str, key_id: str = "") -> tuple[Session | None, str]:
    if key_id:
        hit = _sessions.get((key_id, kind))
        if hit is None or hit.venue != venue:
            return None, "ключ ещё подключается или закрыт"
        return hit, ""
    hits = [s for s in list(_sessions.values()) if s.venue == venue and s.kind == kind]
    if not hits:
        return None, "ключ ещё подключается или закрыт"
    if len(hits) > 1:
        return None, "на бирже несколько открытых ключей — выберите ключ"
    return hits[0], ""


def _order_row(session: Session, order) -> dict:
    return {
        "id": order.id,
        "keyId": session.key_id,
        "venue": session.venue,
        "kind": session.kind,
        "demo": session.demo,
        "symbol": order.symbol,
        "side": order.side,
        "price": order.price,
        "size": order.size,
        "filled": order.filled,
        "status": order.status,
    }


def _mine(session: Session, order) -> bool:
    """Единый счёт (Bybit, OKX): трекер спот-сессии видит и ордера перпов — без фильтра исполнение пришло бы дважды."""
    return (":" in (order.symbol or "")) == (session.kind == "perp")


COALESCE_SEC = 0.1  # события трекера (на демо-счёте с сотней позиций — десятки в секунду) → не чаще раза в 100 мс


def _soon(session: Session, what: str) -> None:
    if what in session.soon:
        return
    session.soon.add(what)

    async def later() -> None:
        try:
            await asyncio.sleep(COALESCE_SEC)
        finally:
            session.soon.discard(what)
        await (push_orders if what == "orders" else push_positions)(session)
    asyncio.create_task(later())


def _on_order(session: Session, order) -> None:
    if not _mine(session, order):
        return
    _soon(session, "orders")
    # Исполнение — по статусу из трекера: исчезновение из списка открытых бывает и при отмене.
    if order.id in session.post_only and order.status in ("closed", "canceled", "rejected", "expired"):
        session.post_only.discard(order.id)
        if not (order.filled or 0) and order.status != "closed":
            asyncio.create_task(_post_only_gone(session, order))
    if order.status == "closed" and (order.filled or 0) > 0 and order.id not in session.filled:
        if len(session.filled) > 5000:
            session.filled.clear()
        session.filled.add(order.id)
        asyncio.create_task(_push_fill(session, order))


async def _post_only_gone(session: Session, order) -> None:
    from .hub import broadcast

    await broadcast({"type": "order_ack", "ok": False, "text": f"{session.venue}: post-only {order.symbol} @ {order.price} "
                     "снят биржей — по этой цене он исполнился бы сразу"})


async def _push_fill(session: Session, order) -> None:
    from .hub import broadcast

    await broadcast({"type": "fill", "keyId": session.key_id, "venue": session.venue, "kind": session.kind,
                     "demo": session.demo, "symbol": order.symbol, "side": order.side,
                     "price": order.average or order.price, "size": order.filled})


def _on_position(session: Session, pos) -> None:
    _soon(session, "positions")
    # Новая позиция (например, исполнилась лимитка) — один раз читаем её TP/SL с биржи.
    due = session.tpsl_retry.get(pos.symbol)
    if getattr(pos, "size", 0) and (pos.symbol not in session.tpsl_seen or (due and _now() >= due)):
        session.tpsl_seen.add(pos.symbol)
        session.tpsl_retry.pop(pos.symbol, None)
        asyncio.create_task(_refresh_tpsl(session, pos.symbol))


async def _load_tpsl(session: Session, symbol: str) -> None:
    """Активные TP/SL символа с биржи → session.tpsl. Ошибку чтения не роняем: просто не покажем."""
    session.tpsl_seen.add(symbol)
    try:
        async with session.tpsl_lock:
            await asyncio.sleep(max(0.0, session.tpsl_at + TPSL_GAP_SEC - _now()))
            session.tpsl_at = _now()
            rows = await session.ex.tp_sl_orders(symbol)
    except Exception:
        # BingX под лимитом частоты (100410) и т. п.: не молчим навсегда — повтор со следующим обновлением позиции
        session.tpsl_retry[symbol] = _now() + TPSL_RETRY_SEC
        return
    fresh: dict[tuple[str, str], dict] = {}
    mine = lambda o: owns(o, getattr(session.ex, "client_id_prefix", None), session.venue)
    for o in sorted(rows, key=mine):  # свои последними: на общем счёте чужой TP/SL не подменяет свой
        if getattr(o, "state", None) not in (None, "open") or not getattr(o, "position_side", None):
            continue
        leg = fresh.setdefault((symbol, o.position_side), {})
        if o.kind in ("take_profit", "tp_sl") and o.take_profit:
            leg.update(tp=float(o.take_profit), tpId=o.id)
        if o.kind in ("stop_loss", "tp_sl") and o.stop_loss:
            leg.update(sl=float(o.stop_loss), slId=o.id)
    for key in [k for k in session.tpsl if k[0] == symbol]:
        session.tpsl.pop(key)
    session.tpsl.update(fresh)


async def _tpsl_all(session: Session, symbols: list[str]) -> None:
    for sym in symbols:
        await _load_tpsl(session, sym)
    await push_positions(session)


async def _refresh_tpsl(session: Session, symbol: str) -> None:
    await _load_tpsl(session, symbol)
    await push_positions(session)


async def _quiet(call):
    try:
        return await call()
    except Exception:
        return None


async def _spec(session: Session, symbol: str) -> dict:
    """Для превью и проверки формы до отправки: комиссии, предел плеча, ставка поддерживающей маржи, минимумы и шаги
    (в монете), режим позиции. Чего биржа не дала — None: форма так и показывает, не придумывает."""
    ex, perp = session.ex, session.kind == "perp"
    m = await _quiet(lambda: ex.market(symbol))
    cs = (getattr(m, "contract_size", None) or 1) if m else 1
    coin = lambda v: None if v is None else round(v * cs, 12)  # noqa: E731 — контракты → монеты
    return {
        "taker": (m and m.taker_fee) or taker(session.venue, session.kind, symbol),
        "maker": m and m.maker_fee,
        "maxLeverage": (m and m.max_leverage) if perp else None,
        "mmr": await _quiet(lambda: ex.maintenance_margin_rate(symbol)) if perp else None,
        "minCoin": m and coin(m.min_amount),
        "minCost": m and m.min_cost,
        "sizeStep": m and coin(m.amount_step),
        "priceStep": m and m.price_step,
        "hedge": await _quiet(lambda: ex.is_hedge_mode(symbol)) if perp else None,
        "trigger": tp_sl_trigger_by(session.venue) if perp else None,  # TP/SL при входе — по этому триггеру биржи
        "cond": cond.caps(session),  # стоп-вход, трейлинг, OCO: на бирже / на стороне ArbDesk / нет
        **await _clock(ex),
    }


async def _clock(ex) -> dict:
    """Шапка стакана: пинг (последний HTTP-запрос к бирже) и сдвиг часов биржи от своих, мс (+ — биржа впереди)."""
    t0 = time.time() * 1000
    st = await _quiet(getattr(ex, "server_time", None) or (lambda: None))
    t1 = time.time() * 1000
    ping = getattr(ex, "latency_ms", None)
    return {"ping": round(ping) if isinstance(ping, (int, float)) else round(t1 - t0) if st else None,
            "clockMs": round(st - (t0 + t1) / 2) if isinstance(st, (int, float)) and st > 0 else None}


async def _too_small(session: Session | None, symbol: str) -> str:
    text = "объём меньше минимума биржи"
    try:
        m = await session.ex.market(symbol)
    except Exception:
        return text
    parts = []
    if m.min_amount:
        parts.append(f"от {m.min_amount * (m.contract_size or 1):g} {m.base}")
    if m.min_cost:
        parts.append(f"от {m.min_cost:g} USDT")
    return text + (": " + ", ".join(parts) if parts else "")


def _pos_row(session: Session, pos) -> dict:
    prot = session.tpsl.get((pos.symbol, pos.side), {})
    return {
        "keyId": session.key_id,
        "venue": session.venue,
        "kind": session.kind,
        "demo": session.demo,
        "symbol": pos.symbol,
        "side": pos.side,
        "size": pos.size,
        "entry": pos.entry_price,
        "pnl": pos.unrealized_pnl,
        "leverage": pos.leverage,
        "marginMode": getattr(pos, "margin_mode", None),
        "margin": getattr(pos, "margin", None),
        "roe": getattr(pos, "pnl_pct", None),  # PnL к марже, %, как ROE на биржах; нет маржи — None
        "liq": portfolio.liq_price(pos),
        "mark": getattr(pos, "mark_price", None),
        "taker": taker(session.venue, session.kind, pos.symbol),
        "tp": prot.get("tp"),
        "sl": prot.get("sl"),
    }


_FILL_IN = ("symbol", "side", "type", "status", "price", "size", "filled", "remaining", "client_id", "timestamp", "reduce_only",
            "post_only", "time_in_force")


def _remember(session: Session, order) -> None:
    """Ответ биржи на ордер — в трекер. Ответ бывает неполным (Bybit на правку: без цены, стороны и статуса, через REST —
    и без символа): пустые поля берутся из уже известной записи, иначе он затёр бы её, и строка пропала бы из списка."""
    try:
        old = session.orders.get(order.id) if order.id else None
        if old is not None:
            for f in _FILL_IN:
                if getattr(order, f, None) in (None, "") and getattr(old, f, None) not in (None, ""):
                    setattr(order, f, getattr(old, f))
        session.orders.track(order)
    except Exception:
        pass


def _orders_msg(session: Session) -> dict:
    # неполное обновление трекера (снятие пришло без стороны и цены) — не строка ордера
    rows = [_order_row(session, o) for o in session.orders.open_orders if _mine(session, o) and o.side and o.price]
    return {"type": "orders", "keyId": session.key_id, "venue": session.venue, "kind": session.kind, "rows": rows}


def _positions_msg(session: Session) -> dict:
    rows = []
    if session.positions is not None:
        rows = [_pos_row(session, pos) for pos in session.positions.positions if pos.size]
    return {"type": "positions", "keyId": session.key_id, "venue": session.venue, "kind": session.kind, "rows": rows}


def snapshot() -> list[dict]:
    """Текущие ордера и позиции всех ключей — новой вкладке браузера (иначе она видит только изменения)."""
    out = [_status_msg()] if _status else []
    for session in list(_sessions.values()):
        try:
            out += [_orders_msg(session), _positions_msg(session)]
        except Exception:
            pass
    return out + (paper.snapshot() if paper else [])


async def push_orders(session: Session) -> None:
    from .hub import broadcast

    await broadcast(_orders_msg(session))


async def push_positions(session: Session) -> None:
    from .hub import broadcast

    await broadcast(_positions_msg(session))


OKX_54092 = ("OKX: биржа требует действия в интерфейсе — откройте торговлю спотом (или TradFi-фьючерсами) "
             "на сайте или в приложении OKX и подтвердите запрос биржи, затем повторите (код 54092)")


def exchange_hint(text: str) -> str:
    """Ответы бирж, которые пользователь чинит сам в интерфейсе биржи, — понятным текстом вместо сырого JSON."""
    low = text.lower()
    return OKX_54092 if "54092" in text and ("okx" in low or "action required" in low) else text


async def _ack(socket, ok: bool, text: str) -> None:
    """socket — подписчик hub (веб-сокет или окно программы)."""
    try:
        await socket.send({"type": "order_ack", "ok": ok, "text": text if ok else exchange_hint(text)})
    except Exception:
        pass


_closing: set[tuple] = set()  # (ключ, символ, сторона): закрытие в пути — второе не отправляем
CLIENT_TAG = "ad"
SETTLE_SEC = 1.5  # после рыночного ордера/закрытия сверяем позицию по REST: WS позиций у бирж (Bitget demo) запаздывает


def _num(value) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


async def handle(socket, msg: dict) -> None:
    if paper and str(msg.get("keyId") or "").startswith("paper:"):  # G1: бумажный счёт — исполнение по живому стакану в paper.py
        await paper.handle(socket, msg)
        return
    action = msg.get("type")
    kind = msg.get("kind") if msg.get("kind") in ("perp", "spot") else "perp"
    session = None
    try:
        session, err = _find(str(msg.get("venue") or ""), kind, str(msg.get("keyId") or ""))
        if session is None:
            if action == "account":  # FV-13: чтение панели до сессии ключа — ответ панели, не красный тост; спросит снова на «работает»
                await socket.send({"type": "account", "what": msg.get("what"), "keyId": str(msg.get("keyId") or ""),
                                   "venue": str(msg.get("venue") or ""), "kind": kind, "symbol": str(msg.get("symbol") or ""),
                                   "error": err})
                return
            await _ack(socket, False, err)
            return
        if action == "account":  # только чтение: история, сделки, активы, плечо
            await _account(socket, session, msg)
            return
        # Боевой ключ: всё, кроме отмены, только с подтверждением из UI.
        if not session.demo and action not in ("cancel", "cancel_all") and msg.get("confirmLive") is not True:
            await _ack(socket, False, "live-ключ: нужно подтверждение")
            return
        if action in ("place", "amend", "cond_place"):  # отмена и закрытие позиции доступны всегда
            why = await integrity.gate(session)
            if why:
                await _ack(socket, False, why)
                return
        symbol = str(msg.get("symbol") or "")
        ex = session.ex
        if action == "place":
            side = msg.get("side")
            market = msg.get("orderType") == "market"
            price = _num(msg.get("price")) or 0
            notional = _num(msg.get("notional")) or 0
            size = _num(msg.get("size")) or 0
            if notional > 0 and size > 0:
                await _ack(socket, False, "укажите объём в монете или в USDT, не оба")
                return
            if side not in ("buy", "sell") or max(notional, size) <= 0 or (price <= 0 and not market):
                await _ack(socket, False, "нужны сторона, цена и сумма")
                return
            tif = msg.get("tif") or "GTC"
            if tif not in ("GTC", "IOC", "FOK"):
                await _ack(socket, False, "срок ордера: GTC, IOC или FOK")
                return
            extra = {}  # необязательное — только если задано: вызов для простого ордера не меняется
            if tif != "GTC" and not market:
                extra["time_in_force"] = tif
            if msg.get("reduceOnly") is True:
                extra["reduce_only"] = True
            for leg, arg in (("tp", "take_profit"), ("sl", "stop_loss")):
                if _num(msg.get(leg)):
                    extra[arg] = _num(msg.get(leg))
            if extra and session.kind != "perp":
                await _ack(socket, False, "TP/SL и reduce-only — только на фьючерсах")
                return
            if "take_profit" in extra or "stop_loss" in extra:
                # OKX по WS отклоняет ордер с TP/SL (60013 Invalid args), bytx видит это как «статус неизвестен»;
                # REST принимает. Вход с защитой не гонится за задержкой — REST на всех биржах.
                extra["ws"] = False
            # проверка риска → отправка → учёт в трекере под замком ключа: два быстрых клика не проходят оба мимо
            # предела, не видя друг друга (ревью M4)
            async with _order_lock(session) if risk.limits(session.key_id) else contextlib.nullcontext():
                if risk.limits(session.key_id):  # лимиты риска ключа: только открытие, до отправки
                    ref = price
                    if not ref:
                        t = await ex.ticker(symbol)
                        ref = (t.ask if side == "buy" else t.bid) or t.last or 0
                    why = await risk.check(session, symbol, side, notional or size * ref, msg.get("reduceOnly") is True)
                    if why:
                        await _ack(socket, False, why)
                        return
                amount = {"size": size} if size > 0 else {"notional": notional}
                if market and session.kind == "spot" and not size:
                    # Рыночный спот на сумму bytx шлёт Binance с лишним параметром (-1104) — пересчёт в монеты по лучшей
                    # встречной цене; биржа округлит вниз по шагу лота.
                    t = await ex.ticker(symbol)
                    ref = (t.ask if side == "buy" else t.bid) or t.last
                    if not ref:
                        await _ack(socket, False, "нет цены для пересчёта суммы — укажите объём в монете")
                        return
                    amount = {"size": notional / ref}
                if market:
                    order = await ex.ws_place_order(symbol, side, **amount, type="market", **extra)
                    if session.kind == "perp" and msg.get("reduceOnly") is not True:
                        risk.sent_market(session, symbol, side, notional or size * (ref if risk.limits(session.key_id) else 0))
                else:
                    order = await ex.ws_place_order(symbol, side, **amount, price=price, type="limit",
                                                    post_only=msg.get("postOnly") is True, **extra)
                integrity.after_order(session, order)
                if msg.get("postOnly") is True and not market and order.id:
                    if len(session.post_only) > 1000:
                        session.post_only.clear()
                    session.post_only.add(order.id)
                _remember(session, order)
            mark = "demo" if session.demo else "live"
            at = "по рынку" if market else order.price
            await _ack(socket, True, f"{mark}: {'покупка' if order.side == 'buy' else 'продажа'} {order.symbol} @ {at}")
            if market:
                asyncio.create_task(_settle(session, symbol))
        elif action == "amend":
            async with _order_lock(session) if risk.limits(session.key_id) else contextlib.nullcontext():
                why = await _amend_risk(session, msg)  # правка объёма или цены — тоже прирост номинала (ревью M4)
                if why:
                    await _ack(socket, False, why)
                    return
                order = await ex.ws_amend_order(
                    symbol,
                    str(msg.get("orderId") or ""),
                    price=_num(msg.get("price")),
                    size=_num(msg.get("size")),
                    side=msg.get("side") if msg.get("side") in ("buy", "sell") else None,
                )
                _remember(session, order)
            await _ack(socket, True, "лимитка изменена")
        elif action == "cancel":
            session.post_only.discard(str(msg.get("orderId") or ""))  # снимает пользователь — не биржа
            order = await ex.ws_cancel_order(symbol, str(msg.get("orderId") or ""))
            _remember(session, order)
            await _ack(socket, True, "лимитка снята")
        elif action == "cancel_all":
            # Как на бирже: все открытые ордера счёта на этом рынке (по символу или по всем), в том числе не из ArbDesk;
            # снимаем по id лимиток из трекера — без all_orders, тот снял бы и TP/SL позиций (они — в строке позиции).
            ids: dict[str, list[str]] = {}
            own = msg.get("own") is True  # «паника»: только ордера ArbDesk (ревью M2); кнопка «снять все» — все счёта
            for o in session.orders.open_orders:
                if _mine(session, o) and o.side and o.price and (not symbol or o.symbol == symbol) and (not own or _own(session, o)):
                    ids.setdefault(o.symbol, []).append(o.id)
            failed = 0
            for sym, group in ids.items():
                session.post_only.difference_update(group)
                rep = await ex.cancel_all(sym, order_ids=group)
                failed += len(getattr(rep, "failed", None) or [])
            n = sum(len(g) for g in ids.values())
            await _ack(socket, not failed, f"снято ордеров: {n - failed}" + (f", не снято: {failed}" if failed else ""))
            asyncio.create_task(_reconcile(session))
        elif action == "leverage":
            if session.kind != "perp":
                await _ack(socket, False, "плечо — только на фьючерсах")
                return
            lev = _num(msg.get("leverage")) or 0
            mode = msg.get("marginMode")
            if not 1 <= lev <= 200 or mode not in (None, "cross", "isolated"):
                await _ack(socket, False, "плечо от 1 до 200, режим cross или isolated")
                return
            if mode:  # OKX, Hyperliquid, Gate переключают режим вместе с плечом
                await ex.set_margin_mode(symbol, mode, leverage=lev)
            got = await ex.set_leverage(symbol, lev)
            text = f"плечо {got or lev:g}x" + (f" (биржа ограничила до {got:g}x)" if got and got < lev else "")
            await _ack(socket, True, text + (f" · {mode}" if mode else ""))
            return
        elif action == "position_mode":
            # Биржа меняет режим только без открытых позиций и ордеров — её отказ отдаём как есть.
            if session.kind != "perp":
                await _ack(socket, False, "режим позиции — только на фьючерсах")
                return
            if not isinstance(msg.get("hedge"), bool):
                await _ack(socket, False, "режим позиции: hedge или one-way")
                return
            await ex.set_position_mode(msg["hedge"], symbol or None)
            await _ack(socket, True, f"режим позиции: {'hedge' if msg['hedge'] else 'one-way'}")
            return
        elif action == "tpsl":
            await _tpsl(socket, session, symbol, msg)
            return
        elif action in ("cond_place", "cond_cancel"):
            text = await (cond.place(socket, session, symbol, msg) if action == "cond_place" else cond.cancel(session, symbol, msg))
            await _ack(socket, not text.startswith("!"), text.lstrip("!"))
            return
        elif action == "close":
            if session.positions is None:
                await _ack(socket, False, "позиции только на перпах")
                return
            pos = session.positions.get(symbol, msg.get("side") or None)
            if pos is None or not pos.size:
                await _ack(socket, False, "позиции нет")
                return
            part = _num(msg.get("fraction")) or 1.0
            price = _num(msg.get("price"))
            if not 0 < part <= 1 or (msg.get("orderType") == "limit" and not price):
                await _ack(socket, False, "доля закрытия от 0 до 100%, для лимитки нужна цена")
                return
            busy = (session.key_id, symbol, pos.side)
            if busy in _closing:
                await _ack(socket, False, "закрытие уже отправлено — дождитесь ответа")
                return
            _closing.add(busy)
            try:
                side = "sell" if pos.side == "long" else "buy"
                how = {"price": price, "type": "limit"} if msg.get("orderType") == "limit" else {"type": "market"}
                # Шаг лота биржа округлит вниз; 100% — ровно вся позиция, без округления доли.
                amount = {"contracts": pos.contracts * part} if pos.contracts else {"size": pos.size * part}
                order = await ex.ws_place_order(symbol, side, reduce_only=True, **amount, **how)
            finally:
                _closing.discard(busy)
            _remember(session, order)
            pct = f"{part * 100:g}%"
            await _ack(socket, True, f"закрытие {pct} отправлено" + (f" лимиткой @ {order.price}" if how["type"] == "limit" else ""))
            asyncio.create_task(_settle(session, symbol, pos.side if part == 1 and how["type"] == "market" else ""))
        else:
            return
        await push_orders(session)
        await push_positions(session)
    except errors.PositionAlreadyClosed:
        await _ack(socket, False, "позиции на бирже уже нет")
        if session is not None:
            asyncio.create_task(_reconcile(session))
    except errors.OrderTooSmall:
        if action == "close":
            await _ack(socket, False, "меньше минимального лота биржи — закройте большую долю")
        else:  # bytx проверяет минимум до отправки — показываем, сколько нужно
            await _ack(socket, False, await _too_small(session, str(msg.get("symbol") or "")))
    except (errors.OrderStatusUnknown, errors.UnknownOutcome) as exc:
        # Ордер мог дойти: не повторяем, сверяем по client_id через трекер.
        cid = getattr(exc, "client_order_id", None) or "—"
        await _ack(socket, False, f"статус ордера неизвестен (client_id {cid}), сверяю с биржей — не повторяйте")
        if session is not None:
            asyncio.create_task(_reconcile(session))
    except ccxt.NetworkError:  # обрыв до ответа: показываем по-человечески и сверяемся, ничего не повторяя
        await _ack(socket, False, "нет связи с биржей — проверьте сеть, сверяю с биржей")
        if session is not None:
            asyncio.create_task(_reconcile(session))
    except Exception as exc:
        await _ack(socket, False, str(exc).split("\n")[0][:180])


_order_locks: dict[str, asyncio.Lock] = {}


def _order_lock(session: Session) -> asyncio.Lock:
    return _order_locks.setdefault(session.key_id, asyncio.Lock())


async def _amend_risk(session: Session, msg: dict) -> str:
    """Правка своей лимитки при лимитах риска: прирост номинала проверяется как новое открытие."""
    if not risk.limits(session.key_id):
        return ""
    oid = str(msg.get("orderId") or "")
    o = next((o for o in session.orders.open_orders if o.id == oid), None)
    if o is None or getattr(o, "reduce_only", False) or not o.price or not o.size:
        return ""
    rest = o.size - (o.filled or 0.0)
    size, price = _num(msg.get("size")), _num(msg.get("price"))
    grow = ((size - (o.filled or 0.0)) if size else rest) * (price or o.price) - rest * o.price
    return await risk.check(session, o.symbol, o.side, grow, False) if grow > 0 else ""


def _own(session: Session, order) -> bool:
    """Ордер поставлен ArbDesk (тег в client_id), а не ботом или рукой на бирже."""
    return owns(getattr(order, "client_id", None), getattr(session.ex, "client_id_prefix", None), session.venue)


async def panic_plan(key_ids: list | None = None, read_entries: bool = True) -> list[dict]:
    """Что сделает «паника» по открытым ключам: снять свои лимитки ArbDesk (без TP/SL позиций) и стоп-входы,
    закрыть все позиции перпов рыночным reduce-only. Монеты спота не продаются. Без read_entries — без сети
    (исполнение подтверждённой паники: закрытие не ждёт чтения стоп-входов, ревью N5)."""
    robots = pro("robots")  # robots импортирует trade; в публичной сборке его нет

    out = []
    sessions = [s for s in list(_sessions.values()) if not key_ids or s.key_id in key_ids]
    counts = await asyncio.gather(*(cond.entries_now(s) for s in sessions)) if read_entries else \
        [cond.entry_count(s) for s in sessions]
    for s, entries in zip(sessions, counts):
        orders = [o for o in s.orders.open_orders if _mine(s, o) and o.side and o.price and _own(s, o)]
        pos = [p for p in (s.positions.positions if s.positions is not None else []) if p.size]
        bots = robots.working(s.key_id, s.kind) if robots else []  # иначе робот снова откроет позицию на следующем сигнале
        if orders or pos or entries or bots or (not read_entries and key_ids):  # подтверждённый ключ — стоп-входы снять
            out.append({"keyId": s.key_id, "venue": s.venue, "kind": s.kind, "demo": s.demo, "orders": len(orders),
                        "entries": entries, "bots": bots,
                        "positions": [{"symbol": p.symbol, "side": p.side, "size": p.size,
                                       "usdt": abs(n) if (n := getattr(p, "notional", None)) else None} for p in pos]})
    return out + (paper.plan_rows(key_ids) if paper else [])


ENTRY_DROP_SEC = 15  # снятие стоп-входов паникой: дольше не ждём — ошибка в итоге
PANIC_BOTS_SEC = 5  # остановка роботов паникой: дольше не ждём — прерываем, строка в итоге


class _Sink:
    """Собирает ответы шагов «паники», чтобы отдать один итог."""
    def __init__(self) -> None:
        self.acks: list[dict] = []

    async def send(self, m: dict) -> None:
        self.acks.append(m)


async def panic(socket, msg: dict) -> None:
    """Без confirm — только список для подтверждения (panic_plan). С confirm — по каждому ключу параллельно: снять
    лимитки, затем закрыть позиции; шаги те же, что у кнопок (handle), — ни повтора ордера, ни чужого рынка."""
    keys = [str(k) for k in msg.get("keyIds") or []] or None
    if msg.get("confirm") is not True:
        await socket.send({"type": "panic_plan", "rows": await panic_plan(keys)})
        return
    plan = await panic_plan(keys, read_entries=False)
    if any(not r["demo"] for r in plan) and msg.get("confirmLive") is not True:
        await _ack(socket, False, "live-ключ: нужно подтверждение")
        return
    sink = _Sink()
    # ключ из подтверждённого списка без сессии (ядро перезапустилось, сессии ещё подключаются) — не «успех» (ревью M3)
    for k in sorted(set(keys or []) - {s.key_id for s in _sessions.values()} - (paper.key_ids() if paper else set())):
        await sink.send({"ok": False, "text": f"ключ {k}: торговая сессия ещё подключается — не выполнено"})

    # роботы — до всего остального: позицию, которую закроет паника, они не откроют снова (ревью N7). Их сбой — в
    # отдельную строку итога, не в ошибки снятия и закрытия
    robots = pro("robots")
    bots_note, bots = "", []
    for r in plan:
        if r.get("bots"):
            try:
                bots += robots.stop_for_panic(r["keyId"], r["kind"]) or []
            except Exception as exc:
                bots_note = f"; роботы: {str(exc).splitlines()[0][:120] if str(exc) else type(exc).__name__}"
    if bots:
        # ждём остановки: робот, уже отправляющий ордер, не поставит его после закрытия; DG снимает свои ордера сам —
        # без двойного снятия. Не успел — прерываем (ревью F-06)
        _done, slow = await asyncio.wait(bots, timeout=PANIC_BOTS_SEC)
        if slow:
            for t in slow:
                t.cancel()
            await asyncio.wait(slow, timeout=1)
            bots_note += f"; роботы не остановились за {PANIC_BOTS_SEC:g} с — прерваны, проверьте их ордера"
        for r in plan:  # роботы могли снять ордера и закрыть позиции сами — список заново, без сети
            if r.get("bots") and (s := _sessions.get((r["keyId"], r["kind"]))) is not None:
                await _reconcile(s)
        plan = await panic_plan(keys or [r["keyId"] for r in plan], read_entries=False)

    async def drop(r: dict, s) -> None:
        try:
            await asyncio.wait_for(cond.drop_entries(s), ENTRY_DROP_SEC)
        except Exception as exc:
            await sink.send({"ok": False, "text": f"{r['venue']}: стоп-входы — {str(exc).splitlines()[0][:120] if str(exc) else type(exc).__name__ or 'нет ответа'}"})

    async def one(r: dict) -> None:
        base = {"venue": r["venue"], "kind": r["kind"], "keyId": r["keyId"], "confirmLive": True}
        s = _sessions.get((r["keyId"], r["kind"]))
        # стоп-входы снимаются параллельно: чтение с биржи (до ENTRY_DROP_SEC) не задерживает закрытие (ревью N5)
        entries = asyncio.create_task(drop(r, s)) if s is not None else None
        if r["orders"]:
            await handle(sink, {**base, "type": "cancel_all", "own": True})
        for p in r["positions"]:
            await handle(sink, {**base, "type": "close", "symbol": p["symbol"], "side": p["side"], "orderType": "market"})
        if entries is not None:
            await entries
        if s is None or s.positions is None:
            return
        # стоп-вход мог сработать между закрытием и снятием: позиции — с биржи заново, новые закрываются (ревью F-05)
        await _reconcile(s)
        done = {(p["symbol"], p["side"]): p["size"] for p in r["positions"]}
        for p in [p for p in s.positions.positions if p.size and p.size > done.get((p.symbol, p.side), 0)]:
            late.append(p.symbol)
            await handle(sink, {**base, "type": "close", "symbol": p.symbol, "side": p.side, "orderType": "market"})
    late: list[str] = []
    await asyncio.gather(*(one(r) for r in plan))
    bad = [a["text"] for a in sink.acks if not a.get("ok")]
    n_pos = sum(len(r["positions"]) for r in plan)
    text = f"стоп-кран: позиций к закрытию {n_pos}, ключей {len(plan)}" + \
        (f"; открылось во время стоп-крана: {len(late)} ({', '.join(late[:6])}) — закрываются" if late else "") + \
        (f"; ошибок {len(bad)}: " + "; ".join(bad[:6]) if bad else "") + bots_note
    await _ack(socket, not bad, text)


FUNDING_DAYS = 30  # фандинг в панели — за 30 дней, как в журналах бирж
HISTORY_LIMIT = 100


# Причина отмены — поле ответа биржи как есть (документация бирж): Bybit v5 cancelType / rejectReason,
# OKX v5 cancelSourceReason, Gate finish_as, Bitget v2 cancelReason. Binance, MEXC, KuCoin причину не дают — пусто.
REASON_KEYS = ("cancelSourceReason", "cancelType", "rejectReason", "finish_as", "cancelReason")
NO_REASON = {"", "UNKNOWN", "EC_NoError", "filled", "open", "cancelled", "_"}


def _cancel_reason(o) -> str:
    if o.status in ("closed", "open"):
        return ""
    raw = o.raw if isinstance(o.raw, dict) else {}
    info = raw.get("info") if isinstance(raw.get("info"), dict) else raw
    return next((str(v) for k in REASON_KEYS if str(v := info.get(k) or "") not in NO_REASON), "")


def _hist_row(o) -> dict:
    return {"id": o.id, "symbol": o.symbol, "side": o.side, "type": o.type, "status": o.status, "price": o.price,
            "average": o.average, "size": o.size, "filled": o.filled, "reduceOnly": o.reduce_only, "ts": o.timestamp,
            "fee": o.fee, "feeCur": o.fee_currency, "reason": _cancel_reason(o)}


def _fill_row(f) -> dict:
    return {"id": f.id, "orderId": f.order_id, "symbol": f.symbol, "side": f.side, "price": f.price, "size": f.size,
            "fee": f.fee, "feeCur": f.fee_currency, "maker": f.maker, "ts": f.timestamp}


async def _account(socket, session: Session, msg: dict) -> None:
    """Чтение по REST для нижней панели: история ордеров, свои сделки (по символу — так требуют биржи), активы, плечо."""
    what = msg.get("what")
    symbol = str(msg.get("symbol") or "")
    out = {"type": "account", "what": what, "keyId": session.key_id, "venue": session.venue, "kind": session.kind,
           "symbol": symbol}
    try:
        since = int(msg["since"]) if msg.get("since") else None
        ex = session.ex
        if what in ("history", "trades", "lever", "funding") and not symbol:
            out["error"] = "выберите символ"
        elif what == "history":
            out["rows"] = [_hist_row(o) for o in await ex.closed_orders(symbol, since=since, limit=HISTORY_LIMIT)]
        elif what == "trades":
            out["rows"] = [_fill_row(f) for f in await ex.my_trades(symbol, since=since, limit=HISTORY_LIMIT)]
        elif what == "funding":
            if session.kind != "perp":
                out["error"] = "фандинг — только на фьючерсах"
            else:
                got = await ex.funding_paid(symbol, since=since or int((time.time() - FUNDING_DAYS * 86400) * 1000))
                out["rows"] = [{"ts": i.ts, "amount": i.amount, "currency": i.currency, "side": i.side}
                               for i in sorted(got.items, key=lambda i: -i.ts)]
                out.update(total=got.total, complete=got.complete, issues=list(got.issues))
        elif what == "cond":
            out["rows"] = await cond.rows(session, symbol)
        elif what == "assets":
            bal = await ex.balance()
            out["rows"] = [{"coin": i.currency, "free": i.free, "used": i.used, "total": i.total}
                           for i in bal.items.values() if i.total]
        elif what == "lever":
            out["leverage"] = out["marginMode"] = None
            if session.kind == "perp":
                out["marginMode"] = ex.margin_mode_of(symbol)
                try:
                    out["leverage"] = await ex.leverage(symbol)
                except Exception:
                    pass  # Gate без позиции отвечает POSITION_NOT_FOUND — плечо «не измерено», не ошибка
            out["spec"] = await _spec(session, symbol)
        else:
            out["error"] = "неизвестный запрос"
    except Exception as exc:
        out["error"] = str(exc).split("\n")[0][:180]
    try:
        await socket.send(out)
    except Exception:
        pass


async def _tpsl(socket, session: Session, symbol: str, msg: dict) -> None:
    """Тейк и стоп на позицию: новый — set_tp_sl, стоящий — modify_tp_sl (биржа двигает без окна без стопа)."""
    side = msg.get("side")
    if session.positions is None or side not in ("long", "short"):
        await _ack(socket, False, "TP/SL только на позицию перпа")
        return
    pos = session.positions.get(symbol, side)
    if pos is None or not pos.size:
        await _ack(socket, False, "позиции нет")
        return
    ex = session.ex
    clear = msg.get("clear")
    if clear in ("tp", "sl"):
        await ex.cancel_tp_sl(symbol, side=side, kind="take_profit" if clear == "tp" else "stop_loss")
        text = f"{clear.upper()} снят"
    else:
        want = {"tp": _num(msg.get("tp")), "sl": _num(msg.get("sl"))}
        if not any(want.values()):
            await _ack(socket, False, "укажите цену TP или SL")
            return
        how = {}  # по умолчанию — как у биржи (триггер) и на всю позицию
        if msg.get("triggerBy"):
            if msg["triggerBy"] not in ("last", "mark"):
                await _ack(socket, False, "триггер TP/SL: last или mark")
                return
            how["trigger_by"] = msg["triggerBy"]
        part = _num(msg.get("size"))
        if part:
            if part > pos.size:
                await _ack(socket, False, "объём TP/SL больше позиции")
                return
            # Частичный TP/SL — отдельный ордер на часть, стоящий на всю позицию не двигаем.
            await ex.set_tp_sl(symbol, **{("take_profit" if k == "tp" else "stop_loss"): v
                                          for k, v in want.items() if v}, side=side, size=part, **how)
            await _load_tpsl(session, symbol)
            await _ack(socket, True, " · ".join(f"{k.upper()} {v:g}" for k, v in want.items() if v) + f" на {part:g}")
            await push_positions(session)
            return
        await _load_tpsl(session, symbol)
        cur = session.tpsl.get((symbol, side), {})
        new = {}
        for leg, px in want.items():
            if not px:
                continue
            arg = "take_profit" if leg == "tp" else "stop_loss"
            if cur.get(f"{leg}Id"):
                await ex.modify_tp_sl(symbol, cur[f"{leg}Id"], **{arg: px}, **how)
            else:
                new[arg] = px
        if new:
            await ex.set_tp_sl(symbol, **new, side=side, **how)
        text = " · ".join(f"{k.upper()} {v:g}" for k, v in want.items() if v)
    await _load_tpsl(session, symbol)
    await _ack(socket, True, text)
    await push_positions(session)


async def _settle(session: Session, symbol: str = "", closed_side: str = "") -> None:
    await asyncio.sleep(SETTLE_SEC)
    if closed_side:
        # Закрыли всю позицию: Binance свои TP/SL позиции при этом не снимает — висящий стоп закрыл бы следующую.
        # Снимаем, только если позиции действительно больше нет (частичное исполнение — защита остаётся).
        await _reconcile(session)
        pos = session.positions.get(symbol, closed_side) if session.positions is not None else None
        if pos is None or not pos.size:
            try:
                await cond.drop_trailing(session, symbol, closed_side)
            except Exception as exc:
                print("trailing drop", session.venue, symbol, type(exc).__name__, str(exc)[:120], flush=True)
            try:
                # Только свои (по тегу client_id ArbDesk): на общем счёте стоят чужие TP/SL того же символа.
                ex = session.ex
                rows = await ex.tp_sl_orders(symbol, side=closed_side)
                ids = [o.id for o in rows if getattr(o, "state", None) in (None, "open")
                       and owns(o, ex.client_id_prefix, session.venue)]
                if ids:
                    await ex.cancel_all(symbol, order_ids=ids)
            except Exception as exc:
                print("tpsl drop", session.venue, symbol, type(exc).__name__, str(exc)[:120], flush=True)
    if symbol:  # TP/SL по символу: после закрытия биржа их снимает или уменьшает
        await _load_tpsl(session, symbol)
    await _reconcile(session)


async def _reconcile(session: Session) -> None:
    try:
        await session.orders.resync()
        if session.positions is not None:
            await session.positions.resync()
    except Exception:
        pass
    await push_orders(session)
    await push_positions(session)
