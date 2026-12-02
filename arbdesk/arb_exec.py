"""Связка одной кнопкой: обе ноги сразу, журнал и PnL.

Ноги уходят одновременно IOC-лимитками на одинаковое число монет с допуском по цене. Объём режется
по свободному балансу. Если одна нога исполнилась, а другая нет (или частично), сервер сам ничего
не досылает: в журнале появляется перекос, и пользователь решает — догнать отстающую ногу или
выровнять (закрыть лишнее на исполненной). Повтор ордера при таймауте запрещён — только сверка.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid

import ccxt
from bytx import errors

from . import integrity, risk, settings, trade
from .market import quotes, taker

MIN_NOTIONAL = 5.0
_journal: list[dict] = []
_loaded = False
_busy: set[str] = set()  # связки, по которым сейчас идут ордера
UNIFIED = {"bybit", "okx", "bitget"}  # спот и перпы на одном балансе (Bybit UTA, OKX единый счёт; Bitget — делим всегда)
LEG_KINDS = {"perp": ("perp", "perp"), "spot": ("spot", "spot"), "spotperp": ("spot", "perp")}  # рынок ноги (buy, sell)


def _lk(row: dict, leg: dict) -> str:
    """Рынок ноги: у связки спот/перп он свой у каждой ноги (старые строки журнала — общий kind)."""
    return leg.get("kind") or row["kind"]


def _exclusive(fn):
    """Одно действие на связку за раз: двойной клик «Закрыть» не должен отправить ордера дважды."""
    async def run(msg: dict) -> tuple[bool, str]:
        pid = str(msg.get("id") or "")
        if pid in _busy:
            return False, "по связке уже идёт действие — дождитесь ответа"
        _busy.add(pid)
        try:
            return await fn(msg)
        finally:
            _busy.discard(pid)
    return run


def _file():
    return settings.DATA_DIR / "journal.json"


def journal() -> list[dict]:
    global _loaded
    if not _loaded:
        _loaded = True
        try:
            _journal.extend(json.loads(_file().read_text(encoding="utf-8")))
        except Exception:
            pass
    return _journal


def _save() -> None:
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(json.dumps(_journal[-500:], indent=1), encoding="utf-8")
    tmp.replace(_file())  # атомарно: журнал денег не должен обрезаться при сбое записи


def _quote(venue: str, kind: str, symbol: str) -> dict | None:
    q = quotes.get(f"{venue}|{kind}|{symbol}")
    if not q or time.time() - q.get("seen", 0) > settings.get()["maxQuoteAgeSec"]:
        return None
    return q


async def _own_book(session, symbol: str, q: dict | None) -> dict | None:
    """Цена IOC-ноги для demo-ключа — из стакана самой demo-площадки: котировки ядра боевые, а стакан demo сдвинут
    (Binance demo HBAR: bid 0,05067 при боевом 0,05085 — IOC с допуском 0,3 % не исполнялась). Не прочитали — котировка ядра."""
    if q is None or not session.demo:
        return q
    try:
        ob = await asyncio.wait_for(session.ex.order_book(symbol, 5), 5)
        return {**q, "bid": float(ob.bids[0][0]), "ask": float(ob.asks[0][0])}
    except Exception:
        return q


WS_QUIET_SEC = 1.0  # исход IOC ждём из приватного WS; тишина дольше — дочитываем по REST, как раньше


def _complete(order) -> bool:
    return order is not None and order.status in ("closed", "canceled", "expired", "rejected") \
        and order.filled is not None and not getattr(order, "partial_info", False)


async def _final(session, symbol: str, order) -> object:
    """IOC закрывается сразу, но ответ на размещение не всегда содержит исполнение (Bybit, OKX — только id).
    Сначала ждём событие ордера из приватного WS (трекер сессии), REST — только при тишине WS дольше порога."""
    ex = session.ex
    tracker = session.orders
    if not _complete(order) and order is not None and order.id and getattr(tracker, "live", False):
        try:
            got = await tracker.wait(order.id, timeout=WS_QUIET_SEC)
            # спот: валюта комиссии нужна для количества ноги (feeBase); у Bybit в WS-событии её нет
            # (demo 02.12: fee_currency None, REST — DOGE) — тогда REST
            if _complete(got) and (session.kind != "spot" or getattr(got, "fee_currency", None)):
                return got
        except Exception:
            pass  # тишина WS / поток остановлен — REST ниже
    for _ in range(4):
        if _complete(order):
            return order
        await asyncio.sleep(0.4)
        try:
            order = await ex.order(symbol, order.id)
        except Exception:
            pass
    return order


def _why(exc: Exception) -> str:
    """Текст ошибки для пользователя: сетевой сбой — без URL запроса биржи."""
    if isinstance(exc, (ccxt.NetworkError, OSError, asyncio.TimeoutError)):
        return "нет связи с биржей"
    return str(exc).splitlines()[0][:80] if str(exc) else type(exc).__name__


def _fill(out: dict, order, symbol: str) -> None:
    out.update(orderId=order.id, filled=float(order.filled or 0), avg=order.average or order.price,
               status=order.status, clientId=getattr(order, "client_id", None))
    # спот: комиссия покупки в монете (Bybit, Binance без BNB) — на счёт пришло меньше filled
    if getattr(order, "fee", None) and getattr(order, "fee_currency", None) == symbol.split("/", 1)[0]:
        out["feeBase"] = float(order.fee)


async def _send(session, symbol: str, side: str, size: float, price: float, reduce_only: bool = False) -> dict:
    """Одна IOC-нога. Результат — словарь для журнала, ошибки не бросает.
    unknown=True — исход не выяснен (таймаут без ответа по client_id): повторять нельзя, только сверка."""
    out = {"side": side, "size": size, "price": price, "filled": 0.0, "avg": None, "orderId": None, "error": None}
    try:
        order = await session.ex.ws_place_order(symbol, side, size=size, price=price, type="limit",
                                                time_in_force="IOC", reduce_only=reduce_only)
        integrity.after_order(session, order)
        order = await _final(session, symbol, order)
        _fill(out, order, symbol)
    except errors.OrderStatusUnknown as exc:
        # Ордер мог дойти: не повторяем, ищем по client_id.
        cid = getattr(exc, "client_order_id", None)
        out.update(error=f"статус неизвестен (client_id {cid})", unknown=True, clientId=cid)
        if cid:
            try:
                _fill(out, await session.ex.order(symbol, client_id=cid), symbol)
                out.update(error=None, unknown=False)
            except Exception:
                pass
    except errors.UnknownOutcome as exc:
        out.update(error=f"статус неизвестен: {str(exc).splitlines()[0][:120] if str(exc) else ''}", unknown=True)
    except errors.PositionAlreadyClosed:
        out.update(error="позиции на бирже уже нет", gone=True)  # закрыли вне ArbDesk: повторять нечего
    except Exception as exc:
        out["error"] = str(exc).split("\n")[0][:180]
    return out


def _mid(leg: dict, kind: str) -> float | None:
    q = _quote(leg["venue"], kind, leg["symbol"])
    return (q["bid"] + q["ask"]) / 2 if q else None


def _close_outside(leg: dict, kind: str) -> dict:
    """Нога закрыта не нами (на бирже вручную, ликвидация): выход ≈ по текущей цене, помечаем как оценку."""
    qty, _ = _net_qty(leg)
    return {"side": "sell" if leg["side"] == "buy" else "buy", "filled": max(qty, 0.0), "avg": _mid(leg, kind),
            "orderId": None, "error": None, "outside": True}


def _sessions(msg: dict):
    kind = msg.get("kind") if msg.get("kind") in LEG_KINDS else "perp"
    legs = {}
    for role, leg_kind in zip(("buy", "sell"), LEG_KINDS[kind]):
        leg = msg.get(role) or {}
        s, err = trade._find(str(leg.get("venue") or ""), leg_kind, str(leg.get("keyId") or ""))
        if s is None:
            return None, f"{role}: {err}", kind
        legs[role] = (s, str(leg.get("symbol") or ""))
    return legs, "", kind


def _free_quote(bal, ccy: str) -> float:
    """Свободно в валюте котировки; на демо BingX USDT называется VST."""
    return bal.free(ccy) or (bal.free("VST") if ccy == "USDT" else 0.0)


def _leg_ccy(symbol: str, default: str) -> str:
    """Валюта денег ноги: расчётная у перпа (AVAX/USDC:USDC → USDC), котировки у спота (AVAX/USDT → USDT)."""
    tail = symbol.split(":", 1)[1] if ":" in symbol else symbol.split("/", 1)[1] if "/" in symbol else ""
    return tail or default


async def _unified(session) -> bool:
    """Спот и перп ключа на одном балансе? Gate — по признаку биржи (режим счёта), остальные — по списку UNIFIED."""
    if session.venue != "gate":
        return session.venue in UNIFIED
    try:
        return bool(await session.ex.ccxt.load_unified_status())
    except Exception:
        return True  # признак не прочитан — считаем как единый: недоставить безопаснее, чем поставить 2×


async def _caps(legs: dict, kind: str, base: str, quote_ccy: str, buy_ask: float) -> tuple[float, str]:
    """Сколько можно поставить, в валюте котировки. Плечо не угадываем: считаем как 1x."""
    (sb, _), (ss, _) = legs["buy"], legs["sell"]
    bal_b, bal_s = await asyncio.gather(sb.ex.balance(), ss.ex.balance())
    ccy_b = _leg_ccy(legs["buy"][1], quote_ccy)
    cap_buy = _free_quote(bal_b, ccy_b)
    if ss.kind == "perp":
        # маржа ноги продажи — в её валюте расчётов (Hyperliquid — USDC при USDT на ноге покупки). Лимит суммы
        # считаем USDC = USDT (стейблы, расхождение доли процента; запас 2% на комиссию в open) — валюты видны в why
        ccy_s = _leg_ccy(legs["sell"][1], quote_ccy)
        cap_sell = _free_quote(bal_s, ccy_s)
        why = f"свободно {cap_buy:.2f} {ccy_b} / {cap_sell:.2f} {ccy_s}"
        if sb.kind == "spot" and sb.venue == ss.venue and sb.key_id == ss.key_id and ccy_b == ccy_s and await _unified(ss):
            # единый счёт: покупка спота и маржа перпа (1x) — из одних денег, на ногу половина
            cap_buy = cap_sell = min(cap_buy, cap_sell) / 2
            why = f"единый счёт: свободно {cap_buy * 2:.2f} {ccy_b} на обе ноги"
    else:
        cap_sell = bal_s.free(base) * buy_ask  # спот: продаём монеты, которые уже лежат на бирже продажи
        why = f"свободно {cap_buy:.2f} {ccy_b} / {bal_s.free(base):.6g} {base}"
    return min(cap_buy, cap_sell), why


async def _base_step(session, symbol: str) -> float:
    try:
        m = await session.ex.market(symbol)
    except Exception:
        return 0.0
    return float(m.amount_step or 0) * float(m.contract_size or 1)


async def _common_size(legs: dict, size: float) -> float:
    """Одинаковое число монет на обеих ногах: вниз до более крупного шага лота (OKX DOGE — 10 монет)."""
    steps = await asyncio.gather(*(_base_step(s, sym) for s, sym in legs.values()))
    step = max(steps)
    if step <= 0:
        return size
    return int(size / step + 1e-9) * step


def _fees(row: dict, coin: bool = True) -> float:
    """Комиссии в валюте котировки: в монете (спот-покупка) — по бирже, feeBase × цена, иначе по taker-ставке рынка.
    coin=False — без комиссий в монете: они уже в меньшем количестве ноги, из PnL их второй раз не вычитаем."""
    total = 0.0
    for leg in row["legs"]:
        for part in [leg] + leg.get("fixes", []) + ([leg["exit"]] if leg.get("exit") else []):
            if part.get("filled") and part.get("avg"):
                if part.get("feeBase"):
                    total += part["feeBase"] * part["avg"] if coin else 0.0
                else:
                    total += part["filled"] * part["avg"] * taker(leg["venue"], _lk(row, leg), leg["symbol"])
    return total


def _net_qty(leg: dict) -> tuple[float, float]:
    """Позиция ноги: (монет, средняя цена входа) с учётом догоняющих и выравнивающих ордеров."""
    qty, cost = 0.0, 0.0
    for part in [leg] + leg.get("fixes", []):
        f, px = part.get("filled") or 0.0, part.get("avg") or 0.0
        fee = part.get("feeBase") or 0.0  # монет ушло в комиссию: у лонга их нет, у шорта — продано больше
        if part["side"] == leg["side"]:
            qty += f - fee if leg["side"] == "buy" else f
            cost += f * px
        else:
            qty -= f + fee if leg["side"] == "buy" else f
            cost -= f * px
    return qty, (cost / qty if qty > 1e-12 else 0.0)


def _cash(leg: dict) -> float:
    """Деньги ноги: продажи плюс, покупки минус (ордер ноги и выравнивания)."""
    return sum((1 if part["side"] == "sell" else -1) * (part.get("filled") or 0.0) * (part.get("avg") or 0.0)
               for part in [leg] + leg.get("fixes", []))


def pnl(row: dict) -> dict:
    """PnL связки с выплатами фандинга (у связок fundarb; + получено, − заплачено)."""
    out = _pnl_trades(row)
    out["funding"] = sum(p["amount"] for p in (row.get("fund") or {}).get("payments", []))
    if out["pnl"] is not None:
        out["pnl"] += out["funding"]
    return out


def _pnl_trades(row: dict) -> dict:
    """PnL связки: закрытая — по ценам выхода, открытая — по текущим bid/ask (лонг выходит по bid, шорт по ask)."""
    buy = next(leg for leg in row["legs"] if leg["role"] == "buy")
    sell = next(leg for leg in row["legs"] if leg["role"] == "sell")
    qb, pb = _net_qty(buy)
    qs, ps = _net_qty(sell)
    out = {"qtyBuy": qb, "qtySell": qs, "imbalance": qb - qs, "entrySpreadPct": None, "pnl": None, "fees": _fees(row)}
    fees = _fees(row, coin=False)  # в PnL: комиссия в монете уже в _net_qty / _cash
    if pb and ps:
        out["entrySpreadPct"] = (ps - pb) / pb * 100
    if row.get("status") == "closed":
        xb, xs = buy.get("exit") or {}, sell.get("exit") or {}
        if not xb and not xs:  # выровнена до нуля (unwind): PnL — движение денег по всем ордерам ног
            out["pnl"] = sum(_cash(leg) for leg in row["legs"]) - fees
        elif xb.get("avg") and xs.get("avg"):
            out["pnl"] = (xb["avg"] - pb) * (xb.get("filled") or 0) + (ps - xs["avg"]) * (xs.get("filled") or 0) - fees
        return out
    qb_now = _quote(buy["venue"], _lk(row, buy), buy["symbol"])
    qs_now = _quote(sell["venue"], _lk(row, sell), sell["symbol"])
    if qb_now and qs_now and pb and ps:
        exit_fees = (qb * qb_now["bid"] * taker(buy["venue"], _lk(row, buy), buy["symbol"])
                     + qs * qs_now["ask"] * taker(sell["venue"], _lk(row, sell), sell["symbol"]))
        out["pnl"] = (qb_now["bid"] - pb) * qb + (ps - qs_now["ask"]) * qs - fees - exit_fees
    return out


def public_rows() -> list[dict]:
    return [{**row, **pnl(row)} for row in reversed(journal()[-200:]) if not row.get("hidden")]


async def _push() -> None:
    from .hub import broadcast

    await broadcast({"type": "journal", "rows": public_rows()})


def _status(row: dict) -> str:
    p = pnl(row)
    if p["qtyBuy"] <= 1e-12 and p["qtySell"] <= 1e-12:
        # нога с неизвестным исходом могла исполниться: не «не исполнилась» (её убрали бы из журнала), ждёт сверки
        return "partial" if any(x.get("unknown") and not x.get("checked") for x in _parts(row)) else "failed"
    tol = max(abs(p["qtyBuy"]), abs(p["qtySell"])) * 0.01  # округление размера биржами
    return "open" if abs(p["imbalance"]) <= tol else "partial"


async def open_pair(msg: dict) -> tuple[bool, str]:
    legs, err, kind = _sessions(msg)
    if legs is None:
        return False, err
    (sb, sym_b), (ss, sym_s) = legs["buy"], legs["sell"]
    if not (sb.demo and ss.demo) and msg.get("confirmLive") is not True:
        return False, "live-ключ: нужно подтверждение"
    for s in (sb, ss):
        if why := await integrity.gate(s):
            return False, f"{s.venue}: {why}"
    qb, qs = _quote(sb.venue, sb.kind, sym_b), _quote(ss.venue, ss.kind, sym_s)
    if not qb or not qs:
        return False, "котировки устарели — дождитесь обновления"
    qb, qs = await asyncio.gather(_own_book(sb, sym_b, qb), _own_book(ss, sym_s, qs))
    tol = min(max(float(msg.get("tolPct") or 0.2), 0.02), 2.0)
    want = float(msg.get("notional") or 0)
    if want < MIN_NOTIONAL:
        return False, f"сумма меньше {MIN_NOTIONAL:g}"
    cap, why = await _caps(legs, kind, qb["base"], qb["quote"], qb["ask"])
    notional = min(want, cap * 0.98)  # запас на комиссию
    if notional < MIN_NOTIONAL:
        return False, f"мало средств ({why})"
    size = await _common_size(legs, notional / qb["ask"])
    if size <= 0:
        return False, "сумма меньше минимального лота одной из бирж"
    for s, sym, side, px in ((sb, sym_b, "buy", qb["ask"]), (ss, sym_s, "sell", qs["bid"])):
        if why := await risk.check(s, sym, side, size * px, False):  # лимиты риска ключа каждой ноги
            return False, f"{s.venue}: {why}"
    rb, rs = await asyncio.gather(
        _send(sb, sym_b, "buy", size, qb["ask"] * (1 + tol / 100)),
        _send(ss, sym_s, "sell", size, qs["bid"] * (1 - tol / 100)),
    )
    row = {
        "id": uuid.uuid4().hex[:12], "ts": int(time.time() * 1000), "kind": kind,
        "base": qb["base"], "quote": qb["quote"], "notional": notional, "tolPct": tol,
        "quoteSpreadPct": (qs["bid"] - qb["ask"]) / qb["ask"] * 100,
        "legs": [
            {"role": "buy", "venue": sb.venue, "symbol": sym_b, "keyId": sb.key_id, "demo": sb.demo, "kind": sb.kind,
             **rb, "fixes": []},
            {"role": "sell", "venue": ss.venue, "symbol": sym_s, "keyId": ss.key_id, "demo": ss.demo, "kind": ss.kind,
             **rs, "fixes": []},
        ],
    }
    if isinstance(msg.get("fund"), dict):  # фандинг-арбитраж (fundarb): выплаты и доход считает он
        row["fund"] = msg["fund"]
    row["status"] = _status(row)
    journal().append(row)
    _save()
    await _push()
    p = pnl(row)
    text = {"open": "связка открыта", "partial": f"перекос {p['imbalance']:+.6g} {row['base']} — догоните или выровняйте",
            "failed": "ни одна нога не исполнилась"}[row["status"]]
    if any(x.get("unknown") for x in _parts(row)):
        text = "исход ордера неизвестен — сверьте на бирже, повтор не отправлен"
    errs = "; ".join(f"{leg['venue']}: {leg['error']}" for leg in row["legs"] if leg.get("error"))
    return row["status"] != "failed", text + (f" ({errs})" if errs else "") + (f" · урезано до {notional:.2f}: {why}" if notional < want else "")


def _row(pid: str) -> dict | None:
    return next((r for r in journal() if r["id"] == pid), None)


def _leg_session(leg: dict, kind: str):
    s, err = trade._find(leg["venue"], kind, leg["keyId"])
    return s, err


def _parts(row: dict) -> list[dict]:
    return [part for leg in row["legs"] for part in [leg] + leg.get("fixes", []) + ([leg["exit"]] if leg.get("exit") else [])]


async def reconcile(row: dict) -> str:
    """Неизвестные исходы связки — сверка по client_id (повторно ордер не шлём). Найден — исполнение учтено;
    не найден — отмечен notFound (подтверждённый пользователем «сверено» дальше не дочитываем).
    '' — неизвестных без «сверено» не осталось, иначе текст отказа."""
    left = []
    for leg in row["legs"]:
        for part in [leg] + leg.get("fixes", []) + ([leg["exit"]] if leg.get("exit") else []):
            if not part.get("unknown") or (part.get("checked") and part.get("notFound")):
                continue
            cid = part.get("clientId")
            s, _err = _leg_session(leg, _lk(row, leg)) if cid else (None, "")
            try:
                if s is None:
                    raise errors.OrderNotFound("нет client_id или ключа")
                _fill(part, await s.ex.order(leg["symbol"], client_id=cid), leg["symbol"])
                part.update(unknown=False, error=None)
            except errors.OrderNotFound:
                part["notFound"] = True
                if not part.get("checked"):
                    left.append(f"{leg['venue']} client_id {cid or '—'} не найден")
            except Exception as exc:  # сеть: исход всё ещё неизвестен
                if not part.get("checked"):
                    left.append(f"{leg['venue']} client_id {cid or '—'}: {_why(exc)}")
    if not left:
        _restatus(row)
    _save()
    return ("исход ордера неизвестен (" + "; ".join(left) + ") — сверьте на бирже и отметьте «сверено», повтор не отправлен") if left else ""


@_exclusive
async def check_pair(msg: dict) -> tuple[bool, str]:
    """«Сверено» (INT: кнопка у связки): сначала дочитать по client_id, не найденное — отметить проверенным пользователем."""
    row = _row(str(msg.get("id") or ""))
    if not row:
        return False, "связка не найдена"
    await reconcile(row)
    for part in _parts(row):
        if part.get("unknown"):
            part["checked"] = True
    _restatus(row)
    _save()
    await _push()
    return True, "сверено"


def _restatus(row: dict) -> None:
    """Статус после сверки: досчитанное исполнение могло закрыть связку (обе ноги в нуле — закрыта, не «не исполнилась»)."""
    if row["status"] not in ("open", "partial", "failed"):
        return
    was, row["status"] = row["status"], _status(row)
    if row["status"] == "failed" and was != "failed":
        row.update(status="closed", closedAt=int(time.time() * 1000))


@_exclusive
async def fix_pair(msg: dict) -> tuple[bool, str]:
    """chase — дослать отстающую ногу до размера исполненной; unwind — закрыть лишнее на исполненной."""
    row = _row(str(msg.get("id") or ""))
    if row and (why := await reconcile(row)):
        await _push()
        return False, why
    if not row or row["status"] != "partial":
        return False, "перекоса нет"
    p = pnl(row)
    gap = p["imbalance"]  # >0: купили больше, чем продали
    action = msg.get("action")
    tol = row["tolPct"]
    if action == "chase":
        leg = next(l for l in row["legs"] if l["role"] == ("sell" if gap > 0 else "buy"))
        side = leg["side"]
    elif action == "unwind":
        leg = next(l for l in row["legs"] if l["role"] == ("buy" if gap > 0 else "sell"))
        side = "sell" if leg["side"] == "buy" else "buy"
    else:
        return False, "неизвестное действие"
    s, err = _leg_session(leg, _lk(row, leg))
    if s is None:
        return False, err
    if not s.demo and msg.get("confirmLive") is not True:
        return False, "live-ключ: нужно подтверждение"
    if action == "chase" and (why := await integrity.gate(s)):  # выровнять (уменьшить) можно всегда
        return False, why
    q = _quote(leg["venue"], _lk(row, leg), leg["symbol"])
    if not q:
        return False, "котировка устарела"
    q = await _own_book(s, leg["symbol"], q)
    price = q["ask"] * (1 + tol / 100) if side == "buy" else q["bid"] * (1 - tol / 100)
    res = await _send(s, leg["symbol"], side, abs(gap), price, reduce_only=(action == "unwind" and _lk(row, leg) == "perp"))
    leg["fixes"].append(res)
    row["status"] = _status(row)
    if row["status"] == "failed":  # было что выравнивать — значит, нога исполнялась: связка закрыта, не «не исполнилась»
        row.update(status="closed", closedAt=int(time.time() * 1000))
    _save()
    await _push()
    if res.get("error"):
        return False, res["error"]
    return True, "перекос закрыт" if row["status"] == "open" else f"осталось {pnl(row)['imbalance']:+.6g}"


@_exclusive
async def close_pair(msg: dict) -> tuple[bool, str]:
    row = _row(str(msg.get("id") or ""))
    if row and row["status"] != "closed" and (why := await reconcile(row)):
        await _push()
        return False, why
    if not row or row["status"] not in ("open", "partial"):
        return False, "связка уже закрыта"
    sessions = []
    for leg in row["legs"]:
        s, err = _leg_session(leg, _lk(row, leg))
        if s is None:
            return False, f"{leg['venue']}: {err}"
        sessions.append(s)
    if not all(s.demo for s in sessions) and msg.get("confirmLive") is not True:
        return False, "live-ключ: нужно подтверждение"
    tol = row["tolPct"]
    jobs = []
    for leg, s in zip(row["legs"], sessions):
        qty, _ = _net_qty(leg)
        q = _quote(leg["venue"], _lk(row, leg), leg["symbol"])
        if qty <= 1e-12:
            jobs.append(asyncio.sleep(0, result={"filled": 0.0, "avg": None}))
            continue
        if not q:
            return False, f"{leg['venue']}: котировка устарела"
        q = await _own_book(s, leg["symbol"], q)
        side = "sell" if leg["side"] == "buy" else "buy"
        price = q["bid"] * (1 - tol / 100) if side == "sell" else q["ask"] * (1 + tol / 100)
        jobs.append(_send(s, leg["symbol"], side, qty, price, reduce_only=_lk(row, leg) == "perp"))
    results = await asyncio.gather(*jobs)
    for leg, res in zip(row["legs"], results):
        leg["exit"] = _close_outside(leg, _lk(row, leg)) if res.get("gone") else res
    left = [abs(_net_qty(leg)[0] - (leg["exit"].get("filled") or 0)) for leg in row["legs"]]
    row["status"] = "closed" if all(x <= max(1e-9, _net_qty(l)[0] * 0.01) for x, l in zip(left, row["legs"])) else "closing"
    if row["status"] == "closed":
        row["closedAt"] = int(time.time() * 1000)
    if row["status"] == "closing":
        # Частично закрыто: досчитываем остаток в позицию как «fix», чтобы повторное закрытие взяло только его.
        for leg in row["legs"]:
            ex = leg.pop("exit")
            leg["fixes"].append({**ex, "side": ex.get("side") or ("sell" if leg["side"] == "buy" else "buy")})
        row["status"] = _status(row)
    _save()
    await _push()
    errs = "; ".join(f"{leg['venue']}: {r['error']}" for leg, r in zip(row["legs"], results) if r.get("error") and not r.get("gone"))
    return row["status"] == "closed", ("связка закрыта" if row["status"] == "closed" else "закрыто не полностью") + (f" ({errs})" if errs else "")


@_exclusive
async def dismiss_pair(msg: dict) -> tuple[bool, str]:
    """Без ордеров: неудавшуюся связку убрать из журнала, открытую — отметить закрытой вне ArbDesk (выход ≈ рынок)."""
    row = _row(str(msg.get("id") or ""))
    if not row or row["status"] == "closed":
        return False, "связка уже закрыта"
    if row["status"] == "failed":
        row["hidden"] = True
        text = "связка убрана из журнала"
    else:
        for leg in row["legs"]:
            leg["exit"] = _close_outside(leg, _lk(row, leg))
        row.update(status="closed", closedAt=int(time.time() * 1000), outside=True)
        text = "связка отмечена закрытой, выход — по текущей цене"
    _save()
    await _push()
    return True, text
