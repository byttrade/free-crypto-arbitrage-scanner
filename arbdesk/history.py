"""J1: история сделок с бирж по API → дневник трейдера.

По каждому открытому ключу, деривативы (perp), за период [since, until]:
1. журнал движения средств счёта (bytx.portfolio.account_report, по докам биржи): какие символы торговались,
   фандинг по ним; плюс символы открытых позиций;
2. свои сделки по каждому символу (Exchange.my_trades с until — окно читается целиком или ошибка, не часть);
3. сделки собираются в позиции «от нуля до нуля» (хедж — по стороне позиции сделки, односторонний режим — по знаку
   нетто-позиции, переворот делится): вход/выход — средние цены, объём, комиссии сделок (в валюте котировки),
   фандинг журнала за время позиции. PnL считает дневник: (выход − вход) × объём − комиссии + фандинг.

Позиция, открытая до начала периода (первые сделки — закрытие без открытия), не выдумывается: пропускается и
считается в «обрезано». Комиссия не в валюте котировки (BNB и т.п.) в сумму не входит — отмечается в заметке.
Спот не загружается: у спота нет журнала по символам, по которому видно, чем торговали. Ничего не торгует.
"""
from __future__ import annotations

import asyncio
import hashlib
import time

from bytx import create_exchange
from bytx.portfolio import account_report

from . import diary, vault
from .market import proxy_for

EPS = 1e-12
CONCURRENCY = 4  # запросов сделок по символам одного ключа одновременно
SERIAL = {"bingx"}  # fillHistory BingX при пачке запросов закрывается на минуты — по одному
BUDGET = 300.0  # с на ключ: медленная или зависшая биржа не держит всю загрузку — что не успели, в «не загружено»


def _base_quote(symbol: str) -> tuple[str, str]:
    pair = symbol.split(":")[0]
    base, _, quote = pair.partition("/")
    return base.upper(), (quote or "USDT").upper()


def trade_id(key_id: str, symbol: str, side: str, opened: int) -> str:
    """Постоянный id позиции (повторная загрузка обновляет её же); дневник хранит id до 40 символов."""
    h = hashlib.sha1(f"{symbol}|{side}|{opened}".encode()).hexdigest()[:16]
    return f"api:{key_id[:12]}:{h}"


def build_trades(fills: list[dict], funding: list[dict], *, key_id: str, venue: str, demo: bool) -> tuple[list[dict], int]:
    """Сделки биржи одного символа → позиции дневника. fills: {ts, side buy/sell, price, size, fee, feeCur, pos}
    (pos — long/short в хедже, None в одностороннем режиме); funding: {ts, amount, side}. → (сделки, обрезано)."""
    if not fills:
        return [], 0
    symbol = fills[0]["symbol"]
    base, quote = _base_quote(symbol)
    out, cut = [], 0
    books: dict[str, dict] = {}

    def finish(b: dict, closed_at: int | None) -> None:
        qty = b["open_qty"] if closed_at is not None else b["open_qty"] - b["close_qty"]
        t_end = closed_at
        fund = sum(f["amount"] for f in funding
                   if b["opened"] <= f["ts"] <= (t_end if t_end is not None else f["ts"]) and f.get("side") in (None, b["side"]))
        notes = ["комиссия не в " + quote + " не учтена"] if b["foreign_fee"] else []
        out.append({
            "id": trade_id(key_id, symbol, b["side"], b["opened"]), "openedAt": b["opened"], "closedAt": closed_at,
            "venue": venue, "base": base, "quote": quote, "market": "perp", "side": b["side"], "qty": qty,
            "entry": b["open_cost"] / b["open_qty"],
            "exit": b["close_value"] / b["close_qty"] if closed_at is not None else None,
            "fees": b["fees"], "funding": fund, "tags": ["demo"] if demo else [], "note": "; ".join(notes), "source": "api",
        })

    def add(pos_side: str, opening: bool, f: dict, size: float, fee: float) -> None:
        nonlocal cut
        b = books.get(pos_side)
        if opening:
            if b is None:
                b = books[pos_side] = {"side": pos_side, "opened": f["ts"], "open_qty": 0.0, "open_cost": 0.0,
                                       "close_qty": 0.0, "close_value": 0.0, "fees": 0.0, "foreign_fee": False}
            b["open_qty"] += size
            b["open_cost"] += size * f["price"]
        else:
            if b is None:  # закрытие позиции, открытой до начала периода
                cut += 1
                return
            take = min(size, b["open_qty"] - b["close_qty"])
            b["close_qty"] += take
            b["close_value"] += take * f["price"]
        if f.get("feeCur") in (None, quote):
            b["fees"] += fee
        elif fee:
            b["foreign_fee"] = True
        if b["open_qty"] - b["close_qty"] <= EPS * max(1.0, b["open_qty"]):
            finish(b, f["ts"])
            del books[pos_side]

    net = 0.0
    for f in sorted(fills, key=lambda x: x["ts"]):
        size, fee = float(f["size"]), float(f.get("fee") or 0)
        if size <= 0:
            continue
        sign = 1 if f["side"] == "buy" else -1
        if f.get("pos") in ("long", "short"):  # хедж: сторона позиции из сделки
            add(f["pos"], (sign > 0) == (f["pos"] == "long"), f, size, fee)
            continue
        # односторонний режим: по знаку нетто-позиции; переворот — закрытие и открытие одной сделкой
        if net == 0 or (net > 0) == (sign > 0):
            add("long" if sign > 0 else "short", True, f, size, fee)
            net += sign * size
            continue
        close = min(size, abs(net))
        add("long" if net > 0 else "short", False, f, close, fee * close / size)
        net += sign * close
        if abs(net) <= EPS:
            net = 0.0
        rest = size - close
        if rest > EPS:
            add("long" if sign > 0 else "short", True, f, rest, fee * rest / size)
            net += sign * rest
    for b in books.values():  # позиция ещё открыта — открытая сделка дневника
        finish(b, None)
    return out, cut


async def _key(key: dict, since: int, until: int, prog: list[int] | None = None) -> dict:
    prog = prog if prog is not None else [0, 0]  # символов готово, всего — общий счётчик хода для окна
    res = {"keyId": key["id"], "venue": key["venue"], "trades": [], "cut": 0, "symbols": 0, "issues": []}
    try:
        ex = create_exchange(key["venue"], **vault.auth(key["venue"], key), demo=bool(key["demo"]), market="swap",
                             proxy=proxy_for(key["venue"]), timeout=30, retries=1)
    except Exception as exc:
        res["issues"].append(str(exc).split("\n")[0][:160])
        return res
    end = time.monotonic() + BUDGET
    try:
        rep = await asyncio.wait_for(account_report(ex, since=since, until=until, keep_items=True), BUDGET)
        res["issues"] += [str(x)[:160] for x in rep.issues]
        funding: dict[str, list[dict]] = {}
        for i in rep.items:
            if i.kind == "funding" and i.symbol:
                funding.setdefault(i.symbol, []).append({"ts": int(i.ts), "amount": float(i.amount), "side": i.side})
        symbols = sorted({i.symbol for i in rep.items if i.symbol and "/" in i.symbol}
                         | {p.symbol for p in rep.positions or []})
        res["symbols"] = len(symbols)
        prog[1] += len(symbols)
        gate = asyncio.Semaphore(1 if key["venue"] in SERIAL else CONCURRENCY)
        limited: list[str] = []
        late: list[str] = []

        async def one(s: str) -> None:
            try:
                await _one(s)
            finally:
                prog[0] += 1

        async def _one(s: str) -> None:
            async with gate:
                if limited:  # биржа ограничила частоту: не ждём разблокировки на каждом символе
                    limited.append(s)
                    return
                left = end - time.monotonic()
                if left <= 0:
                    late.append(s)
                    return
                try:
                    try:
                        fills = await asyncio.wait_for(ex.my_trades(s, since=since, until=until), left)
                    except asyncio.TimeoutError:
                        raise
                    except Exception as exc:
                        if "not verified" not in str(exc):
                            raise
                        # окно сделок этой биржи bytx не сверял с доками: читаем от начала периода, отмечаем
                        fills = [f for f in await asyncio.wait_for(ex.my_trades(s, since=since), max(end - time.monotonic(), 0.01))
                                 if (f.timestamp or 0) <= until]
                        note = "окно сделок не сверено с доками биржи — история может быть неполной"
                        if note not in res["issues"]:
                            res["issues"].append(note)
                except asyncio.TimeoutError:
                    late.append(s)
                    return
                except Exception as exc:
                    if type(exc).__name__ == "RateLimited":
                        limited.append(s)
                        return
                    res["issues"].append(f"{s}: {str(exc).split(chr(10))[0][:140]}")
                    return
            rows = [{"symbol": s, "ts": int(f.timestamp or 0), "side": f.side, "price": float(f.price), "size": float(f.size),
                     "fee": f.fee, "feeCur": f.fee_currency, "pos": f.position_side} for f in fills if f.side]
            trades, cut = build_trades(rows, funding.get(s, []), key_id=key["id"], venue=key["venue"], demo=bool(key["demo"]))
            res["trades"] += trades
            res["cut"] += cut

        await asyncio.gather(*(one(s) for s in symbols))
        if limited:
            res["issues"].append(f"биржа ограничила частоту запросов — не загружено символов: {len(limited)}; повторите позже")
        if late:
            res["issues"].append(f"биржа отвечает медленно — не успели загрузить символов: {len(late)}; выберите период короче")
    except asyncio.TimeoutError:
        res["issues"].append("биржа не ответила за отведённое время — ключ пропущен; повторите позже")
    except Exception as exc:
        res["issues"].append(str(exc).split("\n")[0][:160])
    finally:
        try:
            await ex.close()
        except Exception:
            pass
    return res


async def sync(since: int, until: int, prog: list[int] | None = None) -> dict:
    """Загрузить историю всех открытых ключей в дневник. Повторная загрузка обновляет те же позиции (id), а не дублирует."""
    if until <= since:
        raise ValueError("конец периода раньше начала")
    keys = vault.opened()
    if not keys:
        raise ValueError("нет открытых ключей")
    prog = prog if prog is not None else [0, 0]
    got = await asyncio.gather(*(_key(k, since, until, prog) for k in keys))
    added, updated = diary.merge_api([t for r in got for t in r["trades"]])
    return {"added": added, "updated": updated, "since": since, "until": until,
            "keys": [{k: r[k] for k in ("keyId", "venue", "symbols", "cut", "issues")} | {"trades": len(r["trades"])}
                     for r in got]}


# ---------- B2: дисковый кэш свечей для лаборатории, бэктеста и ботов правил ----------
DAY_MS = 86_400_000
CANDLE_LIMIT = 2 * 1024**3  # решение владельца §14.10: кэш истории ≤ 2 ГБ


def candle_depth_ms(tf: str) -> int:
    """Глубина истории по умолчанию (BOT_BUILDER §11.3, §14.10): 1m — 60 дн, 5–15m — 1 год, 1h и старше — 3 года."""
    from .series import TF_MS

    ms = TF_MS[tf]
    return 60 * DAY_MS if ms < 300_000 else 365 * DAY_MS if ms < 3_600_000 else 3 * 365 * DAY_MS


class CandleCache:
    """Закрытые свечи на диске: `<root>/<биржа>/<рынок>/<символ>/<тф>.npy` (колонки t, o, h, l, c, v, float64).

    Хранит только глубину `candle_depth_ms(tf)` от последней свечи; общий размер ≤ `limit` байт — сверх него удаляются
    файлы, к которым дольше всего не обращались (время обращения — mtime, его обновляет чтение). Незакрытая свеча
    в кэш не пишется: иначе бэктест увидел бы её «будущие» high/low.
    """

    COLS = ("t", "o", "h", "l", "c", "v")

    def __init__(self, root=None, limit: int = CANDLE_LIMIT):
        from pathlib import Path

        from . import settings

        self.root = Path(root) if root is not None else settings.DATA_DIR / "candles"
        self.limit = int(limit)

    def path(self, venue: str, kind: str, symbol: str, tf: str):
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in symbol)
        return self.root / venue / kind / safe / f"{tf}.npy"

    def _read(self, p):
        import numpy as np

        try:
            return np.load(p)
        except (OSError, ValueError):  # нет файла или он битый — как пустой кэш
            return np.empty((0, 6))

    def read(self, venue: str, kind: str, symbol: str, tf: str, since: int = 0, until: int | None = None) -> dict:
        import os

        p = self.path(venue, kind, symbol, tf)
        a = self._read(p)
        if len(a):
            os.utime(p)  # LRU: обращение
        return self._cut(a, since, until)

    def _cut(self, a, since, until) -> dict:
        import numpy as np

        a = a[(a[:, 0] >= since) & (a[:, 0] <= (np.inf if until is None else until))]
        return {k: (a[:, j].astype(np.int64) if k == "t" else a[:, j].copy()) for j, k in enumerate(self.COLS)}

    def write(self, venue: str, kind: str, symbol: str, tf: str, rows, now_ms: int | None = None):
        """Слить свечи [{t,o,h,l,c,v}] с кэшем: без дублей, только закрытые, только глубина ТФ; затем предел размера."""
        import os

        import numpy as np

        from .series import TF_MS

        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        p = self.path(venue, kind, symbol, tf)
        new = np.array([[float(r[k]) for k in self.COLS] for r in rows], dtype=float).reshape(-1, 6)
        new = new[new[:, 0] + TF_MS[tf] <= now_ms]
        a = np.concatenate([self._read(p), new])
        if not len(a):
            return a
        _, idx = np.unique(a[::-1, 0], return_index=True)  # при дубле — новая строка
        a = a[::-1][idx]
        a = a[a[:, 0] >= a[-1, 0] - candle_depth_ms(tf)]
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        with open(tmp, "wb") as f:
            np.save(f, a)
        os.replace(tmp, p)
        self.evict()
        return a  # слитое — даже если файл тут же вытеснен пределом размера

    def files(self) -> list:
        return [p for p in self.root.rglob("*.npy")] if self.root.exists() else []

    def size(self) -> int:
        return sum(p.stat().st_size for p in self.files())

    def evict(self) -> None:
        files = sorted(self.files(), key=lambda p: p.stat().st_mtime_ns)
        total = sum(p.stat().st_size for p in files)
        for p in files:
            if total <= self.limit:
                break
            total -= p.stat().st_size
            p.unlink(missing_ok=True)

    async def load(self, venue: str, kind: str, symbol: str, tf: str, since: int, until: int, fetch,
                   now_ms: int | None = None) -> dict:
        """Свечи [since, until] из кэша; недостающее — догрузка страницами назад: `await fetch(until_ms)` → до 1000
        свечей [{t,o,h,l,c,v}] с t ≤ until_ms (обёртка над hub.candles). Начало — не глубже глубины ТФ."""
        import os

        import numpy as np

        from .series import TF_MS

        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        step = TF_MS[tf]
        until = min(until, now_ms - step)  # последняя закрытая
        since = max(since, until - candle_depth_ms(tf))
        p = self.path(venue, kind, symbol, tf)
        a = self._read(p)
        if len(a):
            os.utime(p)
        # shortcut: у монеты моложе глубины ТФ начало догружается при каждом load (одна страница) — хранить дату листинга, если станет заметно
        gaps = [(since, until)] if not len(a) else [
            g for g in ((since, int(a[0, 0]) - 1), (int(a[-1, 0]) + step, until)) if g[1] >= g[0]]
        for lo, hi in gaps:
            got, cur = [], hi
            while cur >= lo:
                rows = [r for r in (await fetch(cur) or []) if r["t"] <= cur]
                if not rows:
                    break
                got += rows
                first = min(r["t"] for r in rows)
                if first >= cur:  # биржа не листает назад — дальше не продвинуться
                    break
                cur = first - 1
            if got:
                a = self.write(venue, kind, symbol, tf, got, now_ms)
        return self._cut(a if len(a) else np.empty((0, 6)), since, until)
