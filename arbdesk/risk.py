"""Лимиты риска счёта для ручной торговли (на ключ): дневной стоп, предел позиции на символ и суммарного номинала,
пауза после серии убытков.

Дневной результат — по журналу счёта биржи с 00:00 UTC (bytx account_report: реализованный PnL − комиссии + фандинг)
плюс текущий нереализованный PnL открытых позиций. Его не сбрасывает перезапуск программы и не искажают переводы.
Серия убытков — по закрытиям из того же журнала. Неполный журнал (биржа не отдала часть, сбой страниц) — результат
и серия «неизвестны», а не частичное число. Биржа не отдаёт только комиссии или фандинг закрытых позиций (KuCoin) —
серия известна, а к результату дня добавляется худшая оценка недостающего; блок — если она достигает предела.
На диске (risk.json) — лимиты и символы ключа за день (их требует MEXC).

Ослабить лимит (поднять, снять, укоротить паузу) можно только со следующего дня UTC — как в проп-терминалах:
сорвавшийся день не отменяется правкой настроек. Ужесточение действует сразу.
Блокируется только открытие: закрыть позицию, снять ордер, reduce-only — всегда можно.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time

from . import settings

FIELDS = ("dayLoss", "maxPos", "maxTotal", "streak", "pauseMin")
REFRESH_SEC = 60      # фоновый пересчёт дневного результата, пока у ключа есть лимит
STALE_SEC = 150       # старше — перед открытием пересчитать
DAY_FRESH_SEC = 30    # при дневном стопе — свежее
STREAK_SAFE = ("equity:", "positions:", "unrealized_pnl:")  # части отчёта bytx, от которых серия не зависит
NEED_SYMBOLS = ("mexc",)  # журнал сделок биржи читается только по списку символов (bytx mexc order_deals)
FUNDING_GAP = re.compile(r"^\w+ funding\b")  # bytx: фандинг части символов не прочитан («kucoin funding: …»)
CLOSE_GAP_MS = 5000   # исполнения одного закрытия (несколько сделок по символу подряд) — одно закрытие
DAY_MS = 86_400_000

_cfg: dict[str, dict] = {}     # keyId → {"limits": {...}, "next": {...} | None, "nextDay": "YYYY-MM-DD" | None}
_state: dict[str, dict] = {}   # keyId → последний пересчёт (в памяти)
_locks: dict[str, asyncio.Lock] = {}


def _file():
    return settings.DATA_DIR / "risk.json"


def _today(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now if now is not None else time.time()))


def load() -> None:
    global _cfg
    try:
        _cfg = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _cfg = {}


def _save() -> None:
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(_cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def clean(raw: dict) -> dict:
    """Данные из интерфейса — не доверенные. Пусто или 0 — лимита нет (кроме паузы: 0 — до конца дня)."""
    out: dict = {}
    for k in FIELDS:
        v = raw.get(k)
        if v in (None, ""):
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{k}: нужно число") from None
        if not math.isfinite(v) or v < 0:
            raise ValueError(f"{k}: число не меньше 0")
        if k in ("streak", "pauseMin"):
            v = int(v)
        if v > 0 or k == "pauseMin":
            out[k] = v
    if "pauseMin" in out and "streak" not in out:
        out.pop("pauseMin")
    return out


def _strict(k: str, v) -> float:
    """Строгость значения: больше — строже. Нет лимита — самое мягкое."""
    if v is None:
        return -math.inf
    if k == "pauseMin":
        return math.inf if v == 0 else v  # 0 — до конца дня
    return -v  # меньше порог — строже


def limits(key_id: str, now: float | None = None) -> dict:
    """Действующие лимиты ключа (отложенное ослабление вступает в силу со своего дня)."""
    c = _cfg.get(key_id)
    if not c:
        return {}
    if c.get("next") is not None and c.get("nextDay") and _today(now) >= c["nextDay"]:
        c["limits"], c["next"], c["nextDay"] = c["next"], None, None
        _save()
    return dict(c.get("limits") or {})


def set_limits(key_id: str, raw: dict, now: float | None = None) -> dict:
    """Ужесточение — сразу, ослабление любого поля — со следующего дня UTC: сейчас по каждому полю действует более
    строгое из старого и нового, весь новый набор — с 00:00 UTC."""
    new = clean(raw)
    cur = limits(key_id, now)
    # серия без паузы — блок до конца дня (как в blocked): для сравнения это пауза 0, самая строгая (ревью H3)
    day = {k: d | {"pauseMin": 0} if d.get("streak") and "pauseMin" not in d else d for k, d in (("cur", cur), ("new", new))}
    looser = any(_strict(k, day["new"].get(k)) < _strict(k, day["cur"].get(k)) for k in FIELDS)
    c = _cfg.setdefault(key_id, {"limits": {}, "next": None, "nextDay": None})
    if looser:
        strict = {}
        for k in FIELDS:
            v = max((day["cur"].get(k), day["new"].get(k)), key=lambda x: _strict(k, x))
            if v is not None:
                strict[k] = v
        if "pauseMin" in strict and "streak" not in strict:
            strict.pop("pauseMin")
        c["limits"], c["next"] = strict, new
        c["nextDay"] = _today((now if now is not None else time.time()) + 86400)
    else:
        c["limits"], c["next"], c["nextDay"] = new, None, None
    _save()
    return row(key_id, now)


def fingerprint(venue: str, api_key: str) -> str:
    """Тот же ключ биржи при повторном добавлении (id в хранилище новый): хэш, сам ключ на диск не пишем."""
    return "fp:" + hashlib.sha256(f"{venue}|{api_key}".encode()).hexdigest()[:24]


def drop(key_id: str, fp: str = "", now: float | None = None) -> None:
    """Ключ удалён. Лимиты того же ключа биржи держим до конца дня UTC: удалить и добавить ключ заново —
    не способ снять их раньше срока (ревью L2)."""
    c = _cfg.pop(key_id, None)
    if fp and c and (c.get("limits") or c.get("next")):
        _cfg[fp] = c | {"until": _today((now if now is not None else time.time()) + 86400)}
    if c is not None:
        _save()
    _state.pop(key_id, None)


def adopt(key_id: str, fp: str, now: float | None = None) -> None:
    """Ключ добавлен: удалённый сегодня тот же ключ биржи возвращает свои лимиты (и отложенное ослабление)."""
    c = _cfg.pop(fp, None)
    if c is None:
        return
    if _today(now) < c.pop("until", ""):
        _cfg[key_id] = c
    _save()


# --- дневной результат и серия ---

def closes(items: list, day_start_ms: int) -> list[tuple[int, float]]:
    """Закрытия за день из записей журнала 'realized' по порядку: соседние по символу в пределах CLOSE_GAP_MS —
    одно закрытие (одна позиция закрывается несколькими сделками). Если биржа сообщает position_closed (bytx 0.2.12:
    Bybit, OKX linear, Hyperliquid), частичные закрытия (False) одной позиции копятся до полного — одно закрытие
    в момент последней части; None — только склейка по времени."""
    rows = sorted((i for i in items if i.kind == "realized" and i.ts >= day_start_ms), key=lambda i: i.ts)
    out: list[list] = []  # [ts, pnl, symbol]
    partial: dict[str, list] = {}  # символ → закрытие, позиция которого ещё не закрыта целиком
    for i in rows:
        cur = partial.pop(i.symbol, None)
        if cur is not None:
            del out[next(k for k, x in enumerate(out) if x is cur)]  # по тождеству: равные списки — разные закрытия
            out.append(cur)  # порядок серии — по последней части
        elif out and out[-1][2] == i.symbol and i.ts - out[-1][0] <= CLOSE_GAP_MS:
            cur = out[-1]
        if cur is not None:
            cur[0], cur[1] = i.ts, cur[1] + i.amount
        else:
            cur = [i.ts, i.amount, i.symbol]
            out.append(cur)
        if getattr(i, "position_closed", None) is False:
            partial[i.symbol] = cur
    return [(t, p) for t, p, _ in out]


def streak_of(closes_: list[tuple[int, float]]) -> tuple[int, int | None]:
    """Сколько последних закрытий подряд в минус и время последнего."""
    n = 0
    for _, pnl in reversed(closes_):
        if pnl >= 0:
            break
        n += 1
    return n, (closes_[-1][0] if n else None)


def day_symbols(session, now: float, extra: str = "") -> list[str]:
    """Символы ключа за день UTC: открытые позиции, свои ордера, ордера «в пути», символ открытия и все, что видели
    сегодня раньше (на диске: закрытую до перезапуска позицию MEXC иначе не прочитать)."""
    c = _cfg.get(session.key_id)
    seen = (c or {}).get("syms") or {}
    old = set(seen.get("list") or ()) if seen.get("day") == _today(now) else set()
    pos = session.positions.positions if getattr(session, "positions", None) is not None else []
    new = old | {p.symbol for p in pos if p.size} | {o.symbol for o in session.orders.open_orders if o.symbol} | \
        {sym for _, sym, _ in getattr(session, "recent", ())} | ({extra} if extra else set())
    if c is not None and (new != old or seen.get("day") != _today(now)):
        c["syms"] = {"day": _today(now), "list": sorted(new)}
        _save()
    return sorted(new)


async def _missing(session, rep, day0: int, now: float, fee_gap: bool, issues: list[str]) -> tuple[float | None, str]:
    """Чего нет в отчёте — комиссий и фандинга позиций, закрытых за день: худшая оценка в USDT (None — оценить нельзя)
    и текст, что оценено, а чего нет. Оборот — сделки ключа за день; комиссия — по тейкеру (мейкер не дороже); фандинг —
    |ставки дня| × (оборот символа + номинал открытой позиции): позиция за день не больше этой суммы. bytx 0.2.11 на
    KuCoin без symbols не отдаёт фандинг и открытых позиций — тогда оцениваются все символы. symbols KuCoin не передаём:
    фильтр скрыл бы из реализованного сделки вне ArbDesk."""
    ex, end, known = session.ex, int(now * 1000), True
    open_: dict[str, float] = {}
    for p in rep.positions or ():
        if p.size:
            open_[p.symbol] = open_.get(p.symbol, 0.0) + abs(_notional(p))
    syms = sorted({i.symbol for i in rep.items if i.symbol and "/" in i.symbol} | set(open_) | set(day_symbols(session, now)))
    gap = [i for i in issues if FUNDING_GAP.match(i)]
    # фандинг открытых bytx прочитал сам; оцениваем закрытые и те, чья история неполна
    closed = [s for s in syms if "funding" in (rep.unavailable or ()) or s not in open_ or any(s in i for i in gap)]
    total, parts = 0.0, []
    try:
        turn = {}
        for s in syms:
            turn[s] = sum(abs(f.price * f.size) for f in await ex.my_trades(s, since=day0, until=end))
    except Exception:
        turn = None
    if fee_gap:
        try:
            fee = 0.0
            for s, v in turn.items():
                if v:
                    fee += v * (await ex.trading_fee(s)).taker
            total += fee
            parts.append(f"комиссии биржа не отдаёт: оценка −{fee:.2f} USDT (тейкер × оборот {sum(turn.values()):.0f} USDT)")
        except Exception:
            known = False
            parts.append("комиссии: нет данных")
    if (gap or "funding" in (rep.unavailable or ())) and closed:
        try:
            # shortcut: номинал — по цене сделок, не по марку в момент фандинга; при резком движении цены за день — занижен
            fund = 0.0
            for s in closed:
                if size := turn[s] + open_.get(s, 0.0):
                    rates = await ex.funding_history(s, since=day0)
                    fund += size * sum(abs(r.rate) for r in rates if day0 <= r.timestamp <= end)
            total += fund
            what = "позиций" if "funding" in (rep.unavailable or ()) else "закрытых позиций"
            parts.append(f"фандинг {what}: оценка до −{fund:.2f} USDT (ставки × оборот и номинал)")
        except Exception:
            known = False
            parts.append(f"фандинг {'позиций' if 'funding' in (rep.unavailable or ()) else 'закрытых позиций'}: нет данных")
    return (total if known else None), "; ".join(parts)


async def refresh(session, now: float | None = None, symbol: str = "") -> dict:
    """Пересчёт по журналу биржи. Ошибка или неполные данные — честно «неизвестно», без выдумки."""
    now = now if now is not None else time.time()
    day0 = int(now * 1000) // DAY_MS * DAY_MS
    lock = _locks.setdefault(session.key_id, asyncio.Lock())
    async with lock:
        st = {"at": now, "day": _today(now), "pnl": None, "complete": False, "streak": 0, "lastLoss": None, "error": "",
              "streakSure": False}
        try:
            if getattr(session, "venue", "") in NEED_SYMBOLS:
                st["syms"] = day_symbols(session, now, symbol)
                rep = await session.ex.account_report(since=day0, keep_items=True, symbols=st["syms"] or None)
            else:
                rep = await session.ex.account_report(since=day0, keep_items=True)
            net = rep.net_pnl
            st["streak"], st["lastLoss"] = streak_of(closes(rep.items, day0))
            if not rep.complete:
                st["error"] = "; ".join(rep.issues)[:200]
            unav = set(getattr(rep, "unavailable", None) or ())
            issues = [str(i) for i in rep.issues] if not rep.complete else []
            fee_gap = "fee" in unav
            fund_gap = "funding" in unav or any(FUNDING_GAP.match(i) for i in issues)
            # журнал закрытий полон: сбой equity или PnL открытых позиций не меняет ни серию (ревью N4), ни реализованное;
            # нет комиссий или фандинга — тоже (F-02). Иначе (MEXC без символов, сбой страниц) net_pnl — число без части
            # сделок: это «неизвестно» (F-01)
            sure = "realized" not in unav and all(
                i.startswith(STREAK_SAFE) or FUNDING_GAP.match(i) or (fee_gap and "fee" in i.lower()) for i in issues)
            st["streakSure"] = sure
            st["complete"] = bool(rep.complete) and net is not None
            if net is None and sure and (fee_gap or fund_gap):
                net = (rep.realized_pnl or 0.0) - (rep.fees or 0.0) + (rep.funding or 0.0)
            st["pnl"] = st["worst"] = None if net is None or not sure else net + (rep.unrealized_pnl or 0.0)
            if st["pnl"] is not None and (fee_gap or fund_gap):
                miss, st["est"] = await _missing(session, rep, day0, now, fee_gap, issues)
                st["worst"] = None if miss is None else st["pnl"] - miss
                st["error"] = "; ".join([st["est"]] + [i for i in issues if i.startswith(STREAK_SAFE)])[:300]
        except Exception as exc:
            st["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        _state[session.key_id] = st
        return st


def blocked(key_id: str, now: float | None = None) -> str:
    """Причина блокировки открытия по дневному стопу и серии; '' — можно."""
    now = now if now is not None else time.time()
    lim, st = limits(key_id, now), _state.get(key_id)
    if not lim or not st or st["day"] != _today(now):
        return ""
    worst = st.get("worst", st["pnl"])  # с худшей оценкой того, чего биржа не отдала (F-02)
    if lim.get("dayLoss") and (st["pnl"] is None or worst is None):  # стоп мог сработать — не пропускаем (ревью M5)
        return "результат дня неизвестен (" + (st.get("error") or "биржа не отдала журнал") + \
            ") — открытие закрыто, пока он не прочитается; закрытие доступно"
    if lim.get("dayLoss") and st.get("est") and worst <= -lim["dayLoss"]:
        return f"дневной стоп по оценке: результат дня не лучше {worst:.2f} USDT ({st['est']}), предел −{lim['dayLoss']:g}" \
            " — открытие до 00:00 UTC закрыто"
    if lim.get("dayLoss") and st["pnl"] <= -lim["dayLoss"]:
        return f"дневной стоп: результат дня {st['pnl']:.2f} USDT, предел −{lim['dayLoss']:g} — открытие до 00:00 UTC закрыто"
    n = lim.get("streak")
    if n and not st.get("streakSure", True) and st["streak"] < n:  # закрытий могло не хватить до предела — не пропускаем
        return f"серия убытков неизвестна ({st['error'] or 'журнал закрытий неполный'}) — открытие закрыто, пока журнал не прочитается"
    if n and st["streak"] >= n and st["lastLoss"]:
        pause = lim.get("pauseMin", 0)
        if not pause:
            return f"убытков подряд: {st['streak']} (предел {n}) — открытие до 00:00 UTC закрыто"
        until = st["lastLoss"] / 1000 + pause * 60
        if now < until:
            return f"убытков подряд: {st['streak']} (предел {n}) — пауза до {time.strftime('%H:%M', time.localtime(until))}"
    return ""


RECENT_SEC = 5.0


def sent_market(session, symbol: str, side: str, notional: float) -> None:
    """Рыночный ордер на открытие ушёл — до обновления позиции он учитывается в пределах (ревью M4)."""
    now = time.time()
    session.recent = [x for x in getattr(session, "recent", []) if now - x[0] < RECENT_SEC] + \
        [(now, symbol, notional if side == "buy" else -notional)]


def _notional(p) -> float:
    px = p.mark_price or p.entry_price or 0.0
    return abs(p.size or 0.0) * px * (1 if p.side == "long" else -1)


def exposure_after(session, symbol: str, side: str, notional: float) -> tuple[float, float, float, float]:
    """(по символу до, после; по ключу до, после) — USDT. Свои открытые ордера на открытие считаются как исполненные.
    Hedge (по символу открыты и лонг, и шорт): стороны складываются, а не взаимозачитываются (ревью L1)."""
    pos = session.positions.positions if session.positions is not None else []
    buy: dict[str, float] = {}
    sell: dict[str, float] = {}
    sides: dict[str, set] = {}

    def add(sym: str, signed: float) -> None:
        book = buy if signed >= 0 else sell
        book[sym] = book.get(sym, 0.0) + abs(signed)
    for p in pos:
        if p.size:
            add(p.symbol, _notional(p))
            sides.setdefault(p.symbol, set()).add(p.side)
    for o in session.orders.open_orders:
        if o.price and o.size and o.side and not getattr(o, "reduce_only", False) and ":" in (o.symbol or ""):
            rest = (o.size - (o.filled or 0.0)) * o.price
            add(o.symbol, rest if o.side == "buy" else -rest)
    # рыночные «в пути»: исполнены, а трекер позиций ещё не обновился — считаем их RECENT_SEC (строже, не мягче)
    for ts, sym, signed in getattr(session, "recent", ()):
        if time.time() - ts < RECENT_SEC:
            add(sym, signed)

    def value(sym: str, b: float = 0.0, s: float = 0.0) -> float:
        b, s = buy.get(sym, 0.0) + b, sell.get(sym, 0.0) + s
        return b + s if len(sides.get(sym, ())) == 2 else b - s
    cur = value(symbol)
    new = value(symbol, *((notional, 0.0) if side == "buy" else (0.0, notional)))
    total = sum(abs(value(sym)) for sym in {*buy, *sell})
    return cur, new, total, total - abs(cur) + abs(new)


async def check(session, symbol: str, side: str, notional: float, reduce_only: bool, now: float | None = None) -> str:
    """Перед открытием: '' — можно, иначе причина отказа. Закрытие (reduce-only) и продажа спота — всегда можно."""
    now = now if now is not None else time.time()
    lim = limits(session.key_id, now)
    if not lim or reduce_only or (session.kind == "spot" and side == "sell"):
        return ""
    if lim.get("dayLoss") or lim.get("streak"):
        st = _state.get(session.key_id)
        # дневной стоп: результат старше 30 с — пересчёт перед открытием, иначе после крупного убытка ордера
        # проходили до фонового пересчёта (ревью L11)
        # MEXC: символа открытия не было в отчёте — его сделки не прочитаны
        new_sym = bool(symbol) and "syms" in (st or {}) and symbol not in st["syms"]
        if not st or new_sym or now - st["at"] > (DAY_FRESH_SEC if lim.get("dayLoss") else STALE_SEC) or st["day"] != _today(now):
            await refresh(session, now, symbol)
        why = blocked(session.key_id, now)
        if why:
            return why
    if session.kind == "perp" and (lim.get("maxPos") or lim.get("maxTotal")):
        cur, new, total, total_new = exposure_after(session, symbol, side, notional)
        if lim.get("maxPos") and abs(new) > lim["maxPos"] and abs(new) > abs(cur):
            return f"предел позиции {symbol}: {abs(new):.0f} USDT больше {lim['maxPos']:g} (с учётом своих лимиток)"
        if lim.get("maxTotal") and total_new > lim["maxTotal"] and total_new > total:
            return f"предел номинала ключа: {total_new:.0f} USDT больше {lim['maxTotal']:g}"
    return ""


def row(key_id: str, now: float | None = None) -> dict:
    """Строка для окна и веба: лимиты, отложенное ослабление, результат дня, серия, блок, доля дневного стопа."""
    now = now if now is not None else time.time()
    lim, c, st = limits(key_id, now), _cfg.get(key_id) or {}, _state.get(key_id) or {}
    used = None
    worst = st.get("worst", st.get("pnl"))
    if lim.get("dayLoss") and worst is not None:
        used = max(0.0, -worst) / lim["dayLoss"] * 100
    return {"keyId": key_id, "limits": lim, "next": c.get("next"), "nextDay": c.get("nextDay"),
            "pnl": st.get("pnl"), "complete": st.get("complete", False), "streak": st.get("streak", 0),
            "error": st.get("error", ""), "at": st.get("at"), "usedPct": used, "blocked": blocked(key_id, now)}


def rows() -> list[dict]:
    return [row(k) for k in _cfg if not k.startswith("fp:")]  # fp: — лимиты удалённого ключа, ждут его возврата


def watched() -> list[str]:
    """Ключи, которым нужен фоновый пересчёт (есть дневной стоп или серия)."""
    return [k for k in _cfg if not k.startswith("fp:") and (lim := limits(k)) and (lim.get("dayLoss") or lim.get("streak"))]
