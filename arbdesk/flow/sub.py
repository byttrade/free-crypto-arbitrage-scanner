"""Подписки формы «Скальпинг»: общий рынок (стакан, лента, лог сделок) и агрегаты на подписку. Контракт scalp.md §3, §5.

Данные — только из потока ядра (`market._run_watch` зовёт on_book/on_trades); своих подключений к бирже нет,
кроме разовой загрузки предыстории сделок (§11 п.6). Нет подписок — нет рынков, нет задачи такта.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque

from . import cfg
from .clusters import TF, WIN, Clusters, Profile
from .density import Density, auto_tier
from .tape import Dedup, Speed, TapeFilter, norm, px10

TICK_SEC = 0.1  # ≤ 10 Гц на подписку
SLOW_MS = 500  # profile и speed ≤ 2 Гц
BOOK_FULL_MS = 5000
STALE_MS, NO_KEY_MS = 10_000, 30_000
PER_SOCKET, TOTAL = 6, 12
TAPE_MAX = 200
# shortcut: предыстория и лог сделок рынка — не глубже часа (BTC — сотни тысяч сделок); углублять после замера ПФ
HIST_MAX_MS = 3_600_000
DEPTH_MAX = 50


def _now() -> int:
    return int(time.time() * 1000)


class Market:
    """Один стакан и одна лента на рынок, сколько бы форм его ни смотрели."""

    def __init__(self, key: str, spec: dict) -> None:
        self.key, self.spec = key, spec
        self.dedup = Dedup()
        self.log: deque = deque()  # (t, p, q, buy) — для новых подписок и предыстории
        self.bids: list = []
        self.asks: list = []
        self.book_t = 0
        self.tick: float | None = None
        self.src = ""
        self.live_from: int | None = None  # с этого времени ленту ведёт поток ядра, раньше — предыстория
        self.full_from: int | None = None  # с этого времени данные полные (для partial)
        self.last_data = 0
        self.subs: set = set()
        self.hist: asyncio.Task | None = None


class Sub:
    def __init__(self, client, sid: str, spec: dict, m: Market) -> None:
        self.client, self.sid, self.spec, self.m = client, sid, spec, m
        self.seq = 0
        self.created = _now()
        self.ready = False  # агрегатам нужен шаг цены — ждём первый стакан
        self.need_full = True
        self.book_sent: dict[str, dict] = {"bids": {}, "asks": {}}
        self.book_dirty = False
        self.book_full_t = 0
        self.slow_t = 0
        self.tape_out: list = []
        self.dropped = 0
        self.flags: set[str] = set()  # отправленные flow.err (stale, no_key) — по разу
        self.rule = rule_for(spec)
        self.depth = int(spec["depth"])
        self.clusters = self.profile = self.dens = None
        big = self.rule.pop("_big")
        tp = spec["tape"]
        self.tapef = TapeFilter(tp["minUsdt"], tp["side"], tp["mergeMs"], big if tp["bigUsdt"] is None else tp["bigUsdt"])
        self.speed = Speed()

    def build(self) -> None:
        """Агрегаты по шагу рынка + проигрывание лога (предыстория и сделки до первого стакана)."""
        row = px10(self.spec["rowTicks"] * self.m.tick)
        self.clusters = Clusters(self.spec["tfCluster"], row, self.spec["keepCols"])
        self.profile = Profile(self.spec["profile"]["win"], row)
        self.dens = Density(self.rule, self.depth)
        self.clusters.full_from = self.m.full_from or self.created
        for t, p, q, buy in self.m.log:
            self.ingest(t, p, q, buy, t)
        self.tapef.flush(1 << 62, self.tape_out)
        self.tape_out, self.dropped = self.tape_out[-TAPE_MAX:], 0
        if self.m.bids or self.m.asks:
            self.dens.book(self.m.bids, self.m.asks, self.m.book_t)
        self.ready = True
        self.need_full = True

    def ingest(self, t: int, p: float, q: float, buy: bool, now: int) -> None:
        self.clusters.add(t, p, q, buy)
        self.profile.add(t, p, q, buy)
        self.speed.add(now, p * q, buy)
        self.dens.trade(t, p, q, buy)
        self.tapef.push(t, p, q, buy, now, self.tape_out)
        if len(self.tape_out) > TAPE_MAX * 2:
            cut = len(self.tape_out) - TAPE_MAX
            self.dropped += cut
            del self.tape_out[:cut]

    def messages(self, now: int) -> list[dict]:
        out: list[dict] = []
        if not self.ready:
            return out
        full = self.need_full
        self.need_full = False
        book = self._book(full or now - self.book_full_t >= BOOK_FULL_MS)
        if book:
            out.append({"type": "flow.book", **book})
        cl = self.clusters.msg(full)
        if cl:
            out.append({"type": "flow.clusters", **cl})
        self.tapef.flush(now, self.tape_out)
        if self.tape_out:
            tape = {"type": "flow.tape", "trades": self.tape_out[-TAPE_MAX:]}
            drop = self.dropped + max(0, len(self.tape_out) - TAPE_MAX)
            if drop:
                tape["dropped"] = drop
            out.append(tape)
            self.tape_out, self.dropped = [], 0
        d = self.dens.msg(full, now)
        if d:
            out.append({"type": "flow.dens", **d})
        if full or now - self.slow_t >= SLOW_MS:
            self.slow_t = now
            pr = self.profile.msg(full, now)
            if pr:
                out.append({"type": "flow.profile", **pr})
            out.append({"type": "flow.speed", **self.speed.get(now)})
        return out

    def _book(self, full: bool) -> dict | None:
        m = self.m
        cur = {"bids": dict(m.bids[: self.depth]), "asks": dict(m.asks[: self.depth])}
        if not full and not self.book_dirty:
            return None
        self.book_dirty = False
        diff = {}
        if not full:
            for side in ("bids", "asks"):
                old, new = self.book_sent[side], cur[side]
                ch = [[p, q] for p, q in new.items() if old.get(p) != q] + [[p, 0] for p in old if p not in new]
                if len(ch) > self.depth:
                    full = True
                    break
                diff[side] = ch
        self.book_sent = cur
        if full:
            self.book_full_t = _now()
            return {"full": True, "tick": m.tick, "depthGot": min(self.depth, max(len(m.bids), len(m.asks))),
                    "bids": [[p, q] for p, q in m.bids[: self.depth]], "asks": [[p, q] for p, q in m.asks[: self.depth]]}
        if not diff["bids"] and not diff["asks"]:
            return None
        return {"full": False, **diff}


# --- состояние модуля ---
_markets: dict[str, Market] = {}
_subs: dict[tuple[int, str], Sub] = {}
_sending: dict[int, asyncio.Task] = {}
_loop_task: asyncio.Task | None = None
fetch_history = None  # async (spec, since_ms) -> (сделки, полные_с_мс); None — через клиента ядра (_default_history)


def mkey(venue: str, kind: str, symbol: str) -> str:
    return f"{venue}|{kind}|{symbol}"  # как market._key: тот же ключ, что у _run_watch


def _turnover(key: str) -> float | None:
    try:
        from arbdesk import market
        return (market.quotes.get(key) or {}).get("volumeUsd")
    except Exception:
        return None


def rule_for(spec: dict) -> dict:
    """Действующий порог плотности: форма > монета > автомат по обороту (§6.1, §11 п.1). `_big` — порог ленты."""
    s = cfg.get()
    key = mkey(spec["venue"], spec["kind"], spec["symbol"])
    coin = s["coins"].get(key) or {}
    tier_dens, tier_big = auto_tier(_turnover(key))
    form = spec.get("dens") or {}
    if coin.get("minUsdt") is not None:
        src, min_usdt = "coin", coin["minUsdt"]
    else:
        src, min_usdt = "auto", tier_dens if s["dens"]["auto"] else 0
    rule = {"minUsdt": min_usdt, "mult": s["dens"]["mult"], "minAgeMs": s["dens"]["minAgeMs"], "src": src}
    for k in ("minUsdt", "mult", "minAgeMs"):
        if form.get(k) is not None:
            rule[k], rule["src"] = form[k], "form"
    rule["_big"] = coin.get("bigUsdt", tier_big)
    return rule


def _num(v, lo: float, hi: float, default):
    v = default if v is None else v
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ValueError
    return v


def parse(msg: dict) -> dict:
    """Параметры flow.sub с умолчаниями; вне диапазона — ValueError(имя поля)."""
    def field(name, fn):
        try:
            return fn()
        except (ValueError, TypeError, AttributeError):
            raise ValueError(name) from None

    sid = msg.get("sid")
    if not isinstance(sid, str) or not 0 < len(sid) <= 40:
        raise ValueError("sid")
    for k in ("venue", "symbol"):
        if not isinstance(msg.get(k), str) or not msg[k]:
            raise ValueError(k)
    tape, prof, dens = msg.get("tape") or {}, msg.get("profile") or {}, msg.get("dens") or {}
    inf = float("inf")
    spec = {
        "sid": sid, "venue": msg["venue"], "kind": msg.get("kind") or "perp", "symbol": msg["symbol"],
        "demo": bool(msg.get("demo")), "keyId": str(msg.get("keyId") or ""),
        "depth": int(field("depth", lambda: _num(msg.get("depth"), 10, DEPTH_MAX, DEPTH_MAX))),
        "tfCluster": field("tfCluster", lambda: msg.get("tfCluster") or "1m"),
        "rowTicks": int(field("rowTicks", lambda: _num(msg.get("rowTicks"), 1, 1000, 1))),
        "keepCols": int(field("keepCols", lambda: _num(msg.get("keepCols"), 10, 200, 60))),
        "profile": {"win": field("profile.win", lambda: prof.get("win") or "4h")},
        "tape": {
            "minUsdt": field("tape.minUsdt", lambda: _num(tape.get("minUsdt"), 0, inf, 0)),
            "side": field("tape.side", lambda: tape.get("side") or "all"),
            "mergeMs": int(field("tape.mergeMs", lambda: _num(tape.get("mergeMs"), 0, 1000, 0))),
            "bigUsdt": field("tape.bigUsdt", lambda: None if tape.get("bigUsdt") is None else _num(tape["bigUsdt"], 0, inf, 0)),
        },
        "dens": {
            "minUsdt": field("dens.minUsdt", lambda: None if dens.get("minUsdt") is None else _num(dens["minUsdt"], 0, inf, 0)),
            "mult": field("dens.mult", lambda: None if dens.get("mult") is None else _num(dens["mult"], 0.1, 1000, 5)),
            "minAgeMs": field("dens.minAgeMs", lambda: None if dens.get("minAgeMs") is None else _num(dens["minAgeMs"], 0, 600_000, 0)),
        },
    }
    if spec["tfCluster"] not in TF:
        raise ValueError("tfCluster")
    if spec["profile"]["win"] not in WIN:
        raise ValueError("profile.win")
    if spec["tape"]["side"] not in ("all", "buy", "sell"):
        raise ValueError("tape.side")
    return spec


# --- вход от хаба (INT) ---
async def handle(client, msg: dict) -> None:
    """flow.sub / flow.unsub / flow.resync."""
    typ, sid = msg.get("type"), msg.get("sid")
    if typ == "flow.unsub":
        _remove((id(client), str(sid)))
        return
    if typ == "flow.resync":
        s = _subs.get((id(client), str(sid)))
        if s:
            s.need_full = True
        return
    if typ != "flow.sub":
        return
    try:
        spec = parse(msg)
    except ValueError as e:
        await _err(client, sid, "bad", str(e))
        return
    k = (id(client), spec["sid"])
    if k not in _subs:
        if sum(1 for c, _ in _subs if c == id(client)) >= PER_SOCKET or len(_subs) >= TOTAL:
            await _err(client, spec["sid"], "limit", f"≤ {PER_SOCKET} на окно, ≤ {TOTAL} на ядро")
            return
    _remove(k)
    key = mkey(spec["venue"], spec["kind"], spec["symbol"])
    m = _markets.get(key)
    if m is None:
        m = _markets[key] = Market(key, spec)
        m.hist = asyncio.create_task(_history(m))
    s = _subs[k] = Sub(client, spec["sid"], spec, m)
    m.subs.add(s)
    if m.tick:
        s.build()
    _ensure_loop()


def drop(client) -> None:
    """Сокет закрыт — все его подписки сняты."""
    for k in [k for k in _subs if k[0] == id(client)]:
        _remove(k)
    _sending.pop(id(client), None)


def wanted() -> list[dict]:
    """Рынки активных подписок — в hub.wanted_books(), чтобы _run_watch держал поток."""
    return [{"venue": m.spec["venue"], "kind": m.spec["kind"], "symbol": m.spec["symbol"],
             "demo": m.spec["demo"], "keyId": m.spec["keyId"]} for m in _markets.values()]


def active() -> bool:
    return bool(_subs)


def on_book(key: str, bids, asks, t: int | None = None, tick: float | None = None, src: str = "ws") -> None:
    """Хук _run_watch до levels(): сырые уровни ([цена, размер] или {"price","size"}), глубже 24 уровней."""
    m = _markets.get(key)
    if m is None:
        return
    m.bids, m.asks = _levels(bids), _levels(asks)
    m.book_t = t or _now()
    m.last_data = _now()
    if tick:
        m.tick = tick
    elif not m.tick:
        m.tick = _guess_tick(m.bids, m.asks)
    switched = bool(m.src) and m.src != src  # WS ↔ REST — клиенту полный снимок
    m.src = src
    for s in list(m.subs):
        if not s.ready and m.tick:
            s.build()
        if not s.ready:
            continue
        s.book_dirty = True
        if switched:
            s.need_full = True
        s.dens.book(m.bids, m.asks, m.book_t)
        s.flags.discard("stale")


def on_trades(key: str, trades) -> None:
    """Хук _run_watch: сделки WS и REST-запаса (с id, если он есть у bytx). Повторы REST отсекаются."""
    m = _markets.get(key)
    if m is None:
        return
    fresh = m.dedup.fresh(trades)
    if not fresh:
        return
    now = _now()
    m.last_data = now
    if m.live_from is None:
        m.live_from = min(t for t, *_ in fresh)
    for t, p, q, buy, _ in fresh:
        if t < m.live_from:
            continue  # старше начала живой ленты — это область предыстории, иначе двойной счёт
        m.log.append((t, p, q, buy))
        for s in m.subs:
            if s.ready:
                s.ingest(t, p, q, buy, now)
                s.flags.discard("stale")
    _trim_log(m, now)


def _trim_log(m: Market, now: int) -> None:
    while m.log and m.log[0][0] < now - HIST_MAX_MS:
        m.log.popleft()


def _levels(side) -> list[tuple[float, float]]:
    out = []
    for lv in (side or [])[:DEPTH_MAX]:
        p, q = (lv.get("price"), lv.get("size")) if isinstance(lv, dict) else (lv[0], lv[1])
        if p and q:
            out.append((px10(float(p)), float(q)))
    return out


def _guess_tick(bids, asks) -> float | None:
    """Без шага биржи — как ladder.bookTick: минимальная дыра между уровнями, 6 значащих."""
    gap = min((abs(a[0] - b[0]) for lv in (bids, asks) for a, b in zip(lv, lv[1:]) if a[0] != b[0]), default=None)
    return float(f"{gap:.6g}") if gap else None


def _remove(k: tuple[int, str]) -> None:
    s = _subs.pop(k, None)
    if s is None:
        return
    m = s.m
    m.subs.discard(s)
    if not m.subs:
        _markets.pop(m.key, None)
        if m.hist and not m.hist.done():
            m.hist.cancel()


async def _err(client, sid, code: str, text: str) -> None:
    try:
        await client.send({"type": "flow.err", "sid": sid, "code": code, "text": text})
    except Exception:
        pass


# --- предыстория (§11 п.6): архив сделок биржи, где он есть; иначе последние сделки REST ---
async def _default_history(spec: dict, since: int) -> tuple[list, int]:
    from arbdesk import market
    ex = market.watch_client(spec)
    if not ex:
        return [], _now()
    try:
        h = await ex.history.trades(spec["symbol"], since=since)
        return h.rows, since
    except Exception:
        pass
    try:
        rows = await ex.trades(spec["symbol"])
    except Exception:
        return [], _now()
    return rows, min((norm(r)[0] for r in rows), default=_now())


def _span(spec: dict) -> int:
    win = spec["profile"]["win"]
    prof = 86_400_000 if win == "day" else WIN[win]
    return min(HIST_MAX_MS, max(TF[spec["tfCluster"]] * spec["keepCols"], prof))


async def _history(m: Market) -> None:
    since = _now() - _span(m.spec)
    try:
        rows, full_from = await (fetch_history or _default_history)(m.spec, since)
    except asyncio.CancelledError:
        raise
    except Exception:
        rows, full_from = [], _now()
    edge = m.live_from if m.live_from is not None else 1 << 62
    old = sorted(t for t in (norm(r)[:4] for r in rows) if since <= t[0] < edge and t[2] > 0)
    m.full_from = max(full_from, since)
    m.log.extendleft(reversed(old))
    if old and m.live_from is None:
        m.live_from = old[-1][0] + 1  # первый REST-снимок ленты повторит хвост архива — его не считаем
    for s in list(m.subs):
        if s.ready:
            s.clusters.full_from = m.full_from
            for t, p, q, buy in old:  # «спидометру» прошлое не нужно — только агрегатам
                s.clusters.add(t, p, q, buy)
                s.profile.add(t, p, q, buy)
            s.need_full = True


# --- такт отправки ---
def _ensure_loop() -> None:
    global _loop_task
    if _loop_task is None or _loop_task.done():
        _loop_task = asyncio.create_task(_loop())


async def _loop() -> None:
    while _subs:
        tick()
        await asyncio.sleep(TICK_SEC)


def tick(now: int | None = None) -> None:
    """Один такт: сообщения подписок по сокетам; сокет не успел отправить прошлый такт — пропуск и full потом."""
    now = now or _now()
    by_client: dict[int, list[Sub]] = {}
    for s in _subs.values():
        by_client.setdefault(id(s.client), []).append(s)
    for cid, subs in by_client.items():
        prev = _sending.get(cid)
        if prev and not prev.done():
            for s in subs:
                s.need_full = True
            continue
        batch = []
        for s in subs:
            for msg in _status(s, now) + s.messages(now):
                s.seq += 1
                batch.append({**msg, "sid": s.sid, "seq": s.seq, "t": now})
        if batch:
            _sending[cid] = asyncio.create_task(_send(subs[0].client, batch))


def _status(s: Sub, now: int) -> list[dict]:
    m = s.m
    if s.spec["demo"] and not m.last_data and now - s.created > NO_KEY_MS and "no_key" not in s.flags:
        s.flags.add("no_key")
        return [{"type": "flow.err", "code": "no_key", "text": "demo-ключ не подключён"}]
    since = m.last_data or s.created
    # поток ещё подключается (WS-стакан со снимком — 10–24 с на живом BTC): до первых данных ждём как no_key
    if now - since > (STALE_MS if m.last_data else NO_KEY_MS) and "stale" not in s.flags and "no_key" not in s.flags:
        s.flags.add("stale")
        return [{"type": "flow.err", "code": "stale", "text": f"нет данных {round((now - since) / 1000)} с"}]
    return []


async def _send(client, batch: list[dict]) -> None:
    for msg in batch:
        try:
            await client.send(msg)
        except Exception:
            return  # сокет закрыт — хаб позовёт drop()


def info() -> dict:
    """Для замера ПФ и self-check: сколько подписок, рынков, сделок в логах."""
    return {"subs": len(_subs), "markets": len(_markets), "log": sum(len(m.log) for m in _markets.values()),
            "loop": bool(_loop_task and not _loop_task.done())}
