"""Портфель по открытым ключам: сумма в USD, по биржам и по монетам (спот + фьючерсы), нереализованный PnL.

Источники — bytx: balance() спота и деривативов, equity() деривативного счёта (по докам биржи, с нереализованным PnL),
positions(). Сумма биржи = equity деривативов в USD + монеты деривативного счёта, которых нет в equity (Binance
single-asset: USDC и BTC рядом с USDT) + спот, если это отдельный счёт. Bybit UTA и OKX — один счёт: баланс один раз.
Цены монет — из котировок ядра (спот → перп, сначала та же биржа); стейблкоины = 1. Монета без цены — «без цены»,
в сумму не входит, отчёт помечен неполным. Ничего не торгует.
"""
from __future__ import annotations

import asyncio
import time

from bytx import create_exchange
from bytx.portfolio import exchange_module

from . import market, vault
from .market import proxy_for

UNIFIED = {"bybit", "okx"}  # спот и деривативы — один счёт
STABLE = {"USDT", "USDC", "USD", "BUSD", "FDUSD", "DAI", "USDE", "VST"}  # VST — виртуальные USDT demo BingX
TTL = 20.0
CALL_TIMEOUT = 30.0  # первый запрос тянет список рынков: Gate testnet и Binance demo — 10–20 с

_clients: dict[tuple[str, str], object] = {}
WAIT = 35.0  # дольше снимок не ждёт: медленная биржа досчитывается в фоне и попадает в следующий
_cache: dict = {"ts": 0.0, "view": None}
_tasks: dict[tuple[str, str], asyncio.Task] = {}  # запросы к биржам, не успевшие к прошлому снимку
_last: dict[tuple[str, str], dict] = {}  # последний ответ счёта — на случай, если сейчас биржа отвечает долго
_lock = asyncio.Lock()


def _prices() -> tuple[dict, dict, dict, dict]:
    """(биржа, монета) → цена и монета → цена: спот к USDT/USDC важнее перпа; то же для изменения за 24 ч, %."""
    by_venue: dict[tuple[str, str], tuple[int, float]] = {}
    anyv: dict[str, tuple[int, float]] = {}
    chg_v: dict[tuple[str, str], tuple[int, float]] = {}
    chg_a: dict[str, tuple[int, float]] = {}
    for q in list(market.quotes.values()):
        if q.get("quote") not in ("USDT", "USDC"):
            continue
        px = (q["bid"] + q["ask"]) / 2 if q.get("bid") and q.get("ask") else q.get("last")
        if not px:
            continue
        rank = 0 if q.get("kind") == "spot" else 1
        for d, k in ((by_venue, (q["venue"], q["base"])), (anyv, q["base"])):
            if k not in d or rank < d[k][0]:
                d[k] = (rank, float(px))
        if q.get("pct") is not None:
            for d, k in ((chg_v, (q["venue"], q["base"])), (chg_a, q["base"])):
                if k not in d or rank < d[k][0]:
                    d[k] = (rank, float(q["pct"]))
    return tuple({k: v[1] for k, v in d.items()} for d in (by_venue, anyv, chg_v, chg_a))


def price(coin: str, venue: str, px: tuple[dict, dict]) -> float | None:
    if coin in STABLE:
        return 1.0
    hit = px[0].get((venue, coin))
    return hit if hit is not None else px[1].get(coin)


def change(coin: str, venue: str, px: tuple) -> float | None:
    """Изменение за 24 ч, % (стейблкоин и монета без котировки — None)."""
    if coin in STABLE or len(px) < 4:
        return None
    hit = px[2].get((venue, coin))
    return hit if hit is not None else px[3].get(coin)


def _client(key_id: str, venue: str, creds: dict, demo: bool, mkt: str):
    ex = _clients.get((key_id, mkt))
    if ex is None:
        ex = create_exchange(venue, **vault.auth(venue, creds, mkt),
                             demo=demo, market=mkt, proxy=proxy_for(venue), timeout=CALL_TIMEOUT, retries=1)
        _clients[(key_id, mkt)] = ex
    return ex


async def _account(key_id: str, venue: str, creds: dict, demo: bool, mkt: str) -> dict:
    out = {"market": mkt, "coins": {}, "equity": None, "upl": None, "positions": 0, "error": None, "skip": False}
    try:
        ex = _client(key_id, venue, creds, demo, mkt)
    except Exception as exc:  # NotSupported: у биржи нет demo этого рынка (BingX спот)
        out["skip"], out["error"] = True, str(exc).split("\n")[0][:160]
        return out
    async def eq():
        try:
            return await exchange_module(ex, "portfolio").equity(ex)
        except Exception:
            return None  # без equity — монеты по цене + PnL позиций

    try:
        # таймаут — у bytx (CALL_TIMEOUT); asyncio.wait_for отменял бы общую загрузку рынков ccxt
        if mkt == "swap":
            bal, out["equity"], ps = await asyncio.gather(ex.balance(), eq(), ex.positions())
            if venue == "hyperliquid":  # единый счёт HL: USDC спота — залог перпов, уже в equity
                from bytx.exchanges.hyperliquid.ccxt_fixes import spot_collateral
                out["spotIsCollateral"] = await spot_collateral(ex.ccxt)
            if venue == "gate":  # единый счёт Gate: ccxt читает спот и фьючерсы из одного /unified/accounts
                try:
                    out["unified"] = bool(await ex.ccxt.load_unified_status())
                except Exception:
                    out["unified"] = None  # не прочитан — считаем раздельно, как раньше (только отображение)
            out["upl"] = sum(float(p.unrealized_pnl or 0) for p in ps)
            out["positions"] = len(ps)
            out["pos"] = [{"symbol": p.symbol, "side": p.side, "size": p.size, "entry": p.entry_price,
                           "mark": getattr(p, "mark_price", None), "upl": p.unrealized_pnl, "leverage": p.leverage,
                           "liq": liq_price(p)} for p in ps if p.size]
        else:
            bal = await ex.balance()
        out["coins"] = {c: float(i.total or 0) for c, i in bal.items.items() if float(i.total or 0)}
        out["free"] = {c: float(bal.items[c].free or 0) for c in out["coins"]}
        out["used"] = {c: float(bal.items[c].used or 0) for c in out["coins"]}
    except Exception as exc:
        out["error"] = (str(exc).split("\n")[0] or type(exc).__name__)[:160]
        if not getattr(ex.ccxt, "markets", None):  # рынки не загрузились — в следующий раз новый клиент
            _clients.pop((key_id, mkt), None)
            try:
                await ex.close()
            except Exception:
                pass
    return out


def liq_price(p) -> float | None:
    """Цена ликвидации позиции; 0 и минус (Gate, Bitget — при низком плече ликвидации нет) — None, не цифра."""
    v = getattr(p, "liquidation_price", None)
    return v if v and v > 0 else None


def liq_pct(side: str | None, mark: float | None, liq: float | None) -> float | None:
    """Сколько процентов цены до ликвидации; None — биржа не дала цену ликвидации или марк."""
    if not mark or not liq or liq <= 0 or side not in ("long", "short"):
        return None
    return ((mark - liq) if side == "long" else (liq - mark)) / mark * 100


def exposure(venues: list[dict]) -> list[dict]:
    """Сводный риск по монете на всех биржах: монеты на счетах (без стейблов) + лонги − шорты перпов, в USD,
    и ближайшая ликвидация. complete=False — у части позиций/монет нет цены (сумма занижена)."""
    out: dict[str, dict] = {}

    def row(coin: str) -> dict:
        return out.setdefault(coin, {"coin": coin, "holdUsd": 0.0, "longUsd": 0.0, "shortUsd": 0.0, "venues": [],
                                     "liqPct": None, "liqAt": "", "complete": True})
    for v in venues:
        for c in v["coins"]:
            if c["coin"] in STABLE or not c["amount"]:
                continue
            r = row(c["coin"])
            if c["usd"] is None:
                r["complete"] = False
            else:
                r["holdUsd"] += c["usd"]
            if v["venue"] not in r["venues"]:
                r["venues"].append(v["venue"])
        for q in v["posRows"]:
            r = row(q["symbol"].split("/")[0])
            px = q.get("mark") or q.get("entry")
            if not px:
                r["complete"] = False
            else:
                r["longUsd" if q["side"] == "long" else "shortUsd"] += abs(q["size"]) * px
            if v["venue"] not in r["venues"]:
                r["venues"].append(v["venue"])
            d = liq_pct(q["side"], q.get("mark"), q.get("liq"))
            if d is not None and (r["liqPct"] is None or d < r["liqPct"]):
                r["liqPct"], r["liqAt"] = d, f"{v['venue']} {q['symbol']} {q['side']}"
    for r in out.values():
        r["netUsd"] = r["holdUsd"] + r["longUsd"] - r["shortUsd"]
        r["grossUsd"] = r["holdUsd"] + r["longUsd"] + r["shortUsd"]
    return sorted(out.values(), key=lambda r: -r["grossUsd"])


def build(keys: list[dict], accounts: dict[tuple[str, str], dict], px: tuple[dict, dict]) -> dict:
    """Чистый расчёт вида по ответам бирж (тестируется без сети)."""
    venues, coins_all, unpriced = [], {}, set()
    for k in keys:
        venue, kid = k["venue"], k["id"]
        fut = accounts.get((kid, "swap")) or {}
        spot = accounts.get((kid, "spot")) or {}
        unified = venue in UNIFIED or fut.get("unified") is True
        if unified:
            spot = {}
        if fut.get("spotIsCollateral") and spot.get("coins"):  # не считать залог дважды (и когда equity не ответил)
            held = set(fut.get("equity") or {}) | set(fut.get("coins") or {})
            spot = {**spot, "coins": {c: a for c, a in spot["coins"].items() if c not in held}}
        issues = [f"{a['market']}: {a.get('stale') or a['error']}" for a in (fut, spot)
                  if a.get("stale") or (a.get("error") and not a.get("skip"))]
        coins: dict[str, dict] = {}
        for acc, side in ((fut, "fut"), (spot, "spot")):
            for c, amt in (acc.get("coins") or {}).items():
                row = coins.setdefault(c, {"coin": c, "spot": 0.0, "fut": 0.0, "free": None, "used": None})
                row[side] += amt
                for part in ("free", "used"):  # нет у счёта (старый ответ) — None, а не 0
                    if c in (acc.get(part) or {}):
                        row[part] = (row[part] or 0.0) + acc[part][c]
                        row[side + part.title()] = acc[part][c]  # spotFree / futUsed … — для фильтра по рынку
        fut_usd = None
        if fut.get("coins") is not None and not fut.get("error"):
            eq = fut.get("equity") or {}
            fut_usd, covered = 0.0, set()
            if "USD" in eq:
                fut_usd, covered = eq["USD"], set(fut["coins"]) | {"USD"}
            else:
                for cur, val in eq.items():
                    p = price(cur, venue, px)
                    if p is not None:
                        fut_usd += val * p
                        covered.add(cur)
            for c, amt in fut["coins"].items():
                if c in covered:
                    continue
                p = price(c, venue, px)
                if p is None:
                    unpriced.add(c)
                else:
                    fut_usd += amt * p
            if not eq:
                fut_usd += fut.get("upl") or 0.0
        spot_usd = None
        if spot.get("coins") is not None and not spot.get("error") and not spot.get("skip"):
            spot_usd = 0.0
            for c, amt in spot["coins"].items():
                p = price(c, venue, px)
                if p is None:
                    unpriced.add(c)
                else:
                    spot_usd += amt * p
        rows = []
        for c, r in coins.items():
            p = price(c, venue, px)
            amt = r["spot"] + r["fut"]
            rows.append({**r, "amount": amt, "usd": None if p is None else amt * p, "price": p,
                         "chg24": change(c, venue, px)})
            agg = coins_all.setdefault(c, {"coin": c, "amount": 0.0, "usd": 0.0, "priced": True, "venues": []})
            agg["amount"] += amt
            if p is None:
                agg["priced"] = False
            else:
                agg["usd"] += amt * p
            agg["venues"].append({"venue": venue, "amount": amt, "usd": None if p is None else amt * p})
        rows.sort(key=lambda r: -(r["usd"] or 0))
        total = None if fut_usd is None and spot_usd is None else (fut_usd or 0.0) + (spot_usd or 0.0)
        venues.append({"keyId": kid, "venue": venue, "demo": bool(k.get("demo")), "unified": unified, "totalUsd": total,
                       "futUsd": fut_usd, "spotUsd": spot_usd, "uplUsd": fut.get("upl"),
                       "positions": fut.get("positions") or 0, "coins": rows, "issues": issues,
                       "posRows": [{**q, "liqPct": liq_pct(q["side"], q.get("mark"), q.get("liq"))} for q in fut.get("pos") or []]})
    venues.sort(key=lambda v: -(v["totalUsd"] or 0))
    coins = sorted(coins_all.values(), key=lambda r: -r["usd"])
    for r in coins:
        if not r["priced"]:
            r["usd"] = None
    priced = [v["totalUsd"] for v in venues if v["totalUsd"] is not None]
    return {
        "type": "portfolio",
        "ts": int(time.time() * 1000),
        "totalUsd": sum(priced) if priced else None,
        "uplUsd": sum(v["uplUsd"] or 0 for v in venues),
        "venues": venues,
        "coins": coins,
        "exposure": exposure(venues),
        "unpriced": sorted(unpriced),
        "complete": not unpriced and all(v["totalUsd"] is not None and not v["issues"] for v in venues),
    }


def cached() -> dict | None:
    return _cache["view"]


async def snapshot(force: bool = False) -> dict:
    async with _lock:
        if not force and _cache["view"] is not None and time.time() - _cache["ts"] < TTL:
            return _cache["view"]
        keys = vault.opened()
        live = {r["id"] for r in keys}
        for k in [k for k in _clients if k[0] not in live]:
            ex = _clients.pop(k)
            try:
                await ex.close()
            except Exception:
                pass
        for r in keys:
            creds = {k: r.get(k) or "" for k in ("apiKey", "secret", "password", "spotApiKey", "spotSecret")}
            for mkt in ("swap",) if r["venue"] in UNIFIED else ("swap", "spot"):
                if (r["id"], mkt) not in _tasks:  # не отменяем: отмена ломает общую загрузку рынков ccxt
                    _tasks[(r["id"], mkt)] = asyncio.create_task(_account(r["id"], r["venue"], creds, bool(r.get("demo")), mkt))
        wanted = {k: t for k, t in _tasks.items() if k[0] in live}
        if wanted:
            await asyncio.wait(wanted.values(), timeout=WAIT)
        accounts = {}
        for k, t in wanted.items():
            if t.done():
                _tasks.pop(k, None)
                accounts[k] = _last[k] = t.result()
            else:
                old = _last.get(k)
                accounts[k] = ({**old, "stale": "биржа отвечает долго — значение прошлого обновления"} if old else
                               {"market": k[1], "coins": None, "error": "биржа отвечает долго — досчитаем в фоне"})
        view = build([{k: r[k] for k in ("id", "venue", "demo")} for r in keys], accounts, _prices())
        _cache.update(ts=time.time(), view=view)
        return view


COST_TTL = 300.0  # средняя цена по своим сделкам — кэш 5 мин: история меняется только с новыми сделками
COST_COINS = 20    # не больше монет за запрос: по сделке-запросу на монету, биржи ограничивают частоту
_cost_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def avg_cost(trades) -> tuple[float | None, float]:
    """Средняя цена текущего остатка по своим сделкам: покупка добавляет количество и стоимость (с комиссией в USDT),
    продажа уменьшает остаток по средней; комиссия в монете уменьшает количество. Всё продано — (None, 0)."""
    qty = cost = 0.0
    for t in sorted(trades, key=lambda t: t.timestamp or 0):
        size, px = t.size or 0.0, t.price or 0.0
        fee_coin = (t.fee or 0.0) if t.fee_currency and t.fee_currency not in STABLE else 0.0
        fee_usd = (t.fee or 0.0) if t.fee_currency in STABLE else 0.0
        if t.side == "buy":
            qty += size - fee_coin
            cost += size * px + fee_usd
        elif qty > 0:
            part = min(size, qty) / qty
            cost -= cost * part
            qty -= min(size, qty)
    return (cost / qty, qty) if qty > 1e-12 else (None, 0.0)


async def cost_rows(ex, key_id: str, coins: dict[str, float]) -> list[dict]:
    """Средняя цена покупки монет спота (к USDT) и полнота: история покрывает остаток — complete; часть пришла
    переводом или куплена давно (за пределами истории биржи) — complete=False, средняя только по видимым сделкам."""
    out = []
    for coin, amount in list(coins.items())[:COST_COINS]:
        hit = _cost_cache.get((key_id, coin))
        if hit and time.time() - hit[0] < COST_TTL:
            out.append(hit[1])
            continue
        try:
            avg, qty = avg_cost(await ex.my_trades(f"{coin}/USDT", limit=1000))
            row = {"coin": coin, "avg": avg, "complete": avg is not None and qty >= amount * 0.99}
        except Exception:
            row = {"coin": coin, "avg": None, "complete": False}
        _cost_cache[(key_id, coin)] = (time.time(), row)
        out.append(row)
    return out


async def cost(key_id: str, coins: dict[str, float]) -> dict:
    """Ответ окну/вебу «pf_cost»: средняя цена покупки по спот-счёту ключа. Только чтение."""
    row = next((r for r in vault.opened() if r["id"] == key_id), None)
    if row is None:
        return {"type": "pf_cost", "keyId": key_id, "rows": [], "error": "ключ не открыт"}
    ex = _client(key_id, row["venue"], row, bool(row.get("demo")), "spot")
    coins = {c: a for c, a in coins.items() if c not in STABLE and a > 0}
    return {"type": "pf_cost", "keyId": key_id, "rows": await cost_rows(ex, key_id, coins)}


async def close() -> None:
    for ex in list(_clients.values()):
        try:
            await ex.close()
        except Exception:
            pass
    _clients.clear()
