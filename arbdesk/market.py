"""Котировки через bytx — как live.py и examples/03_arbitrage_scanner.py."""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from bytx import create_exchange, errors
from bytx.testing import EXCHANGES
from ccxt.base.decimal_to_precision import TICK_SIZE
from ccxt.base.errors import NotSupported
import importlib

# orjson — только для пакетов ядра (jsonx). ccxt с ним разбирал бы ВСЕ ответы бирж во float в обход quoteJsonNumbers
# (балансы, исполнения, цены ордеров); здесь — до создания любых бирж ядра и сервера: ccxt остаётся на json, как без orjson.
for _m in ("ccxt.base.exchange", "ccxt.async_support.base.ws.aiohttp_client"):  # import … as: имя затенено пакетом ccxt
    importlib.import_module(_m).orjson = None

from . import flow, settings

VENUE_LABEL = {
    "binance": "Binance",
    "bybit": "Bybit",
    "okx": "OKX",
    "bingx": "BingX",
    "kucoin": "KuCoin",
    "hyperliquid": "Hyperliquid",
    "bitget": "Bitget",
    "gate": "Gate",
    "mexc": "MEXC",
    "htx": "HTX",
    "blofin": "BloFin",
}

perp: dict[str, Any] = {}
spot: dict[str, Any] = {}
fund_ex: dict[str, Any] = {}
quotes: dict[str, dict] = {}
funding: dict[str, dict] = {}
status: dict[str, str | None] = {}


def proxy_for(venue: str) -> str | None:
    """Прокси биржи из env: BLOFIN_PROXY=http://host:port (BloFin режется частью провайдеров)."""
    return os.environ.get(f"{venue.upper()}_PROXY") or None


def _key(venue: str, kind: str, symbol: str) -> str:
    return f"{venue}|{kind}|{symbol}"


def _interval_hours(raw: dict) -> float | None:
    """Период фандинга в часах из ответа bytx. Нет поля — None, не выдумываем 8ч."""
    if not isinstance(raw, dict):
        return None
    found = _parse_hours(raw.get("interval"))
    if found:
        return found
    info = raw.get("info")
    if isinstance(info, dict):
        for key in (
            "fundingIntervalHours", "fundingIntervalHour", "fundingRateInterval",
            "fundingInterval", "collectCycle", "ratePeriod",
        ):
            found = _parse_hours(info.get(key))
            if found:
                return found
    return None


def _parse_hours(value: object) -> float | None:
    if value is None or value is False:
        return None
    text = str(value).strip().lower()
    if text.endswith("h"):
        text = text[:-1]
    try:
        hours = float(text)
    except ValueError:
        return None
    if hours >= 3_600_000:
        hours /= 3_600_000
    elif hours > 24:
        hours /= 60
    if hours < 0.5 or hours > 24:
        return None
    return hours


def _parts(symbol: str) -> tuple[str, str]:
    base, rest = symbol.split("/", 1)
    return base, rest.split(":")[0]


def _kind(symbol: str) -> str:
    return "perp" if ":" in symbol else "spot"


def _num(v) -> float:
    try:
        n = float(v)
        return n if n == n else 0.0
    except (TypeError, ValueError):
        return 0.0


def all_quotes() -> list[dict]:
    return list(quotes.values())


def funding_map() -> dict[str, dict]:
    return funding


def adapter_status() -> list[dict]:
    rows = []
    for name in EXCHANGES:
        for kind in ("perp", "spot"):
            tag = f"{name}:{kind}"
            if kind == "spot" and name not in spot and tag not in status:
                continue
            ok = _last_ok.get(tag)
            rows.append({"venue": name, "kind": kind, "error": status.get(tag),
                         "ageSec": round(time.time() - ok[0]) if ok else None, "count": ok[1] if ok else 0})
    return rows


def client(venue: str, kind: str):
    return (spot if kind == "spot" else perp).get(venue)


def _lean(ex):
    """ccxt держит текст последнего ответа на каждом клиенте (тикеры всех монет — мегабайты × 33 клиента). Не нужен."""
    try:
        ex.ccxt.enableLastHttpResponse = False
    except AttributeError:
        pass
    return ex


# Рынки клиентов сканера — только свой тип: ccxt у многих бирж грузит в любой клиент и спот, и деривативы
# (Binance спот — ещё и фьючерсы, OKX и Bybit спот — опционы). Метка arbdesk в fetchMarkets — свой ключ кэша рынков bytx:
# клиенты ключей (торговля, портфель) не получают урезанные рынки сканера, а грузят свои полные.
SCAN_OPTIONS = {
    "binance": {"perp": {"fetchMarkets": ["linear"]}, "spot": {"fetchMarkets": ["spot"]}},
    "bybit": {"perp": {"fetchMarkets": ["linear"]}, "spot": {"fetchMarkets": ["spot"]}},
    "okx": {"perp": {"fetchMarkets": ["swap"]}, "spot": {"fetchMarkets": ["spot"]}},  # список: метку OKX не прочтёт
    "bitget": {"perp": {"fetchMarkets": ["swap"]}, "spot": {"fetchMarkets": ["spot"]}},
    "htx": {"perp": {"fetchMarkets": {"types": {"spot": False, "linear": True, "inverse": False}}},
            "spot": {"fetchMarkets": {"types": {"spot": True, "linear": False, "inverse": False}}}},
}
MARKET_TYPE = {"perp": "swap", "spot": "spot"}


def _scan_options(name: str, kind: str) -> dict:
    opts = SCAN_OPTIONS.get(name, {}).get(kind)
    return opts if opts is not None else {"fetchMarkets": {"arbdesk": kind}}  # ccxt этих бирж список типов не читает


def _shared_strings(rows: list) -> list:
    """Одинаковые строки рынков — один объект. В info каждого рынка Binance спота свой список permissionSets из
    одних и тех же строк: 46 МБ копий на одного клиента."""
    memo: dict[str, str] = {}
    stack: list = [rows]
    while stack:
        x = stack.pop()
        for k, v in (x.items() if isinstance(x, dict) else enumerate(x)):
            if isinstance(v, str):
                x[k] = memo.setdefault(v, v)
            elif isinstance(v, (dict, list)):
                stack.append(v)
    return rows


def _scan_client(name: str, kind: str, **kw):
    """Клиент сканера: рынки только своего типа, общие строки, без валют (Bitget — 23 МБ на клиента; переводы
    спрашивают валюты сами, transfers.py). То же при ежечасной перезагрузке рынков."""
    ex = _lean(create_exchange(name, proxy=proxy_for(name), options=_scan_options(name, kind),
                               **({"market": "spot"} if kind == "spot" else {}), **kw))
    raw = ex.ccxt
    raw.has = {**raw.has, "fetchCurrencies": False}
    fetch, want = raw.fetch_markets, MARKET_TYPE[kind]

    async def fetch_markets(params={}):
        # ccxt Gate грузит спот, контракты и опционы разом: медленные futures/usdt/contracts валят и спот
        rows = await (raw.fetch_spot_markets(params) if name == "gate" and kind == "spot" else fetch(params))
        return _shared_strings([m for m in rows if m.get("type") == want])

    raw.fetch_markets = fetch_markets
    return ex


def open_clients() -> None:
    for name in EXCHANGES:
        perp[name] = _scan_client(name, "perp")
        # Полный список ставок у Gate занимает больше 10 с, общий клиент котировок такой вызов обрезает.
        # Рынки у него те же, что у perp (общий кэш bytx), второй копии нет.
        fund_ex[name] = _scan_client(name, "perp", timeout=45, retries=0)
        status[f"{name}:perp"] = None
        try:
            spot[name] = _scan_client(name, "spot")
            status[f"{name}:spot"] = None
        except Exception as e:
            status[f"{name}:spot"] = str(e)[:200]


async def close_clients() -> None:
    tasks = [*_pollers, *_live.values(), *_watch_tasks.values()]
    for t in tasks:
        t.cancel()
    if tasks:  # отменённый цикл не должен обратиться к бирже после close() — ccxt открыл бы новую сессию
        await asyncio.wait(tasks, timeout=5)
    clients = list(perp.values()) + list(spot.values()) + list(fund_ex.values())
    await asyncio.gather(*(ex.close() for ex in clients), return_exceptions=True)


async def _list_tickers(ex) -> list:
    rows = await ex.tickers()
    if isinstance(rows, dict):
        return list(rows.values())
    return list(rows or [])


_active: dict[str, tuple[float, set[str]]] = {}
_taker: dict[str, float] = {}
_maker: dict[str, float] = {}  # maker-ставка рынка, если биржа её дала; нет — None (не выдумываем)
listed: dict[str, int] = {}  # дата листинга рынка, мс (created у ccxt); нет у биржи — ключа нет, не выдумываем
# Базовые taker-комиссии, если биржа не дала свою для рынка (доли, не проценты).
TAKER_DEFAULT = {"perp": 0.0006, "spot": 0.001}


def taker(venue: str, kind: str, symbol: str) -> float:
    return _taker.get(_key(venue, kind, symbol), TAKER_DEFAULT.get(kind, 0.001))


def maker(venue: str, kind: str, symbol: str) -> float | None:
    return _maker.get(_key(venue, kind, symbol))


def post_only_mode(venue: str, kind: str) -> str | None:
    """Что биржа делает с post-only, который забрал бы ликвидность (по докам, bytx): reject — отклоняет при постановке,
    cancel — принимает и сразу снимает. Нет клиента или данных — None: так и показываем, не угадываем."""
    from bytx.exchanges import post_only_cross

    ex = client(venue, kind)
    ccxt_id = getattr(getattr(ex, "_ex", None), "id", None)
    if not ccxt_id:
        return None
    mode, _, _, note = post_only_cross(ccxt_id)
    return None if note == "no data" else mode
ACTIVE_TTL = 3600


async def _active_symbols(tag: str, ex) -> set[str] | None:
    """Активные рынки биржи раз в час. Нет списка — не фильтруем (лучше лишняя строка, чем пустая таблица)."""
    hit = _active.get(tag)
    if hit and time.time() - hit[0] < ACTIVE_TTL:
        return hit[1]
    try:
        if hit:  # список рынков у ccxt кэшируется при подключении — делистинг виден только после перезагрузки
            await ex.reload_markets()
        rows = await ex.markets(active_only=True)
    except Exception:
        return hit[1] if hit else None
    found = {m.symbol for m in rows}
    _active[tag] = (time.time(), found)
    name, kind = tag.split(":", 1)
    for m in rows:
        fee = getattr(m, "taker_fee", None)
        if fee is not None:
            _taker[_key(name, kind, m.symbol)] = float(fee)
        if (mk := getattr(m, "maker_fee", None)) is not None:
            _maker[_key(name, kind, m.symbol)] = float(mk)
        if created := (getattr(m, "raw", None) or {}).get("created"):
            listed[_key(name, kind, m.symbol)] = int(created)
    return found


_ID_KEYS = ("symbol", "instId", "currency_pair", "s")  # где биржи кладут id рынка в сыром тикере
_STUB = dict.fromkeys(("timestamp", "datetime", "bid", "ask", "last", "baseVolume", "quoteVolume", "percentage"))


def _spot_keep() -> set[str] | None:
    """M7: спот-монеты с парой на другой бирже (по спискам рынков; у биржи без списка — по её котировкам)
    + «Избранное». Ни одного списка — None: разбираем всё (лучше лишний разбор, чем потерянная связка)."""
    per = []
    for name in spot:
        hit = _active.get(f"{name}:spot")
        if hit:
            per.append({_parts(x)[0] for x in hit[1] if "/" in x and _parts(x)[1] in ("USDT", "USDC")})
        else:  # список рынков не загрузился (Gate отвечает минутами) — монеты биржи по её котировкам
            per.append({q["base"] for q in list(quotes.values()) if q["venue"] == name and q["kind"] == "spot"})
    if not any(_active.get(f"{n}:spot") for n in spot):
        return None
    seen: dict[str, int] = {}
    for bases in per:
        for b in bases:
            seen[b] = seen.get(b, 0) + 1
    return {b for b, n in seen.items() if n >= 2} | {str(w).upper() for w in settings.get().get("watch") or []}


def _lean_spot(cx, keep: set[str] | None) -> None:
    """M7: сырой тикер спот-монеты без пары ccxt не разбирает (это ~половина ЦП ядра) — отдаём заглушку без цены,
    _poll_one её пропускает. Неизвестный id рынка — разбор как обычно."""
    cx._arb_keep = keep
    if getattr(cx, "_arb_lean", False):
        return
    orig = cx.parse_ticker

    def parse_ticker(raw, market=None, *a, **kw):
        keep = cx._arb_keep
        if keep is not None and isinstance(raw, dict):
            ms = [market] if market else (cx.markets_by_id or {}).get(next((raw[k] for k in _ID_KEYS if isinstance(raw.get(k), str)), None)) or []
            if ms and all(m.get("spot") and m.get("base") not in keep for m in ms):
                return {**_STUB, "symbol": ms[0]["symbol"], "info": {}}
        return orig(raw, market, *a, **kw)
    cx.parse_ticker = parse_ticker
    cx._arb_lean = True


async def _poll_one(name: str, kind: str, ex) -> None:
    tag = f"{name}:{kind}"
    try:
        active = await _active_symbols(tag, ex)
        if kind == "spot" and (cx := getattr(ex, "_ex", None)) is not None:
            # своего списка нет — разбираем всё: иначе её котировок не будет, и пары с ней не сосчитать
            _lean_spot(cx, _spot_keep() if active is not None else None)
        tickers = await _list_tickers(ex)
        seen = time.time()
        n = 0
        for t in tickers:
            symbol = getattr(t, "symbol", "") or ""
            if "/" not in symbol:
                continue
            k = _kind(symbol)
            if k != kind:
                continue
            if k == "perp" and not (symbol.endswith(":USDT") or symbol.endswith(":USDC")):
                continue
            base, quote = _parts(symbol)
            if quote not in ("USDT", "USDC"):
                continue
            if active is not None and symbol not in active:
                continue
            last = _num(t.last) or ((_num(t.bid) + _num(t.ask)) / 2 if t.bid and t.ask else 0)
            if last <= 0:
                continue
            bid = _num(t.bid) or last
            ask = _num(t.ask) or last
            vol = _num(t.quote_volume) or _num(t.base_volume) * last
            key = _key(name, kind, symbol)
            prev = quotes.get(key)
            if prev and prev.get("ws") and seen - prev["seen"] < 5:
                prev.update(last=last, volumeUsd=_num(t.quote_volume) or _num(t.base_volume) * last, pct=getattr(t, "change_pct", None))
                n += 1
                continue
            quotes[key] = {
                "venue": name,
                "kind": kind,
                "symbol": symbol,
                "base": base,
                "quote": quote,
                "bid": bid,
                "ask": ask,
                "last": last,
                "volumeUsd": vol,
                "pct": getattr(t, "change_pct", None),  # изменение за 24 ч, % (нет у биржи — None)
                # Не все биржи ставят время в тикер: тогда время получения.
                "ts": int(t.timestamp or 0) or int(seen * 1000),
                "seen": seen,
            }
            n += 1
        if n:
            status[tag] = None
            _last_ok[tag] = (seen, n)
    except errors.BytxError as e:
        status[tag] = str(e)[:200]
    except Exception as e:
        status[tag] = str(e)[:200]


_last_ok: dict[str, tuple[float, int]] = {}
_pollers: list[asyncio.Task] = []
# Пауза между снимками тикеров. Binance (вес 40/80 за весь рынок) и Hyperliquid (вес 20) — реже, чтобы не упереться в лимиты.
POLL_GAP = {"binance": 3.0, "hyperliquid": 3.0}
POLL_GAP_DEFAULT = 1.5
# Спот-связки — перевод между биржами, минуты; разбор тикеров всех монет — главная нагрузка ядра (3 с: −8 п. п. CPU).
POLL_GAP_SPOT = 3.0
FIRST_POLL_SEC = 90  # первое подключение грузит рынки: у Gate это до ~40 с
# M7: часто — пока «Спреды» или «Фандинг» видны хоть в одном клиенте (hub.set_seen), иначе раз в RARE_GAP.
# Позиции, связки и линии с сигналом живут по WS (hub.hot_legs), стакан и график — свои потоки.
RARE_GAP = 12.0
# F-08: сканер не виден, но алертам спредов есть кому уйти (трей окна, уведомления веба, Telegram) — ноги не старше ~3 с
ALERT_GAP = 3.0
scan_fast = False
scan_alerts = False
_wake = 0  # счётчик возвратов на вкладку: спящий опросчик просыпается сразу


def set_scan(on: bool, alerts: bool = False) -> None:
    global scan_fast, scan_alerts, _wake
    if (on and not scan_fast) or (alerts and not scan_alerts and not scan_fast):
        _wake += 1
    scan_fast, scan_alerts = on, alerts


def _rare_gap() -> float:
    """Не реже половины maxQuoteAgeSec: иначе котировки устаревают и таблица/алерты пустеют."""
    try:
        return min(RARE_GAP, float(settings.get()["maxQuoteAgeSec"]) / 2)
    except (TypeError, ValueError):
        return RARE_GAP


async def _nap(sec: float) -> None:
    woke, end = _wake, time.monotonic() + sec
    while _wake == woke and (left := end - time.monotonic()) > 0:
        await asyncio.sleep(min(0.5, left))


async def _within(coro, seconds: float = 8) -> bool:
    try:
        await asyncio.wait_for(coro, seconds)
        return True
    except asyncio.CancelledError:
        # ccxt/aiohttp отменяют свои запросы изнутри — это сбой одной биржи, а не остановка сервера.
        if asyncio.current_task().cancelling():
            raise
    except Exception:
        pass
    return False


async def _poller(name: str, kind: str, ex) -> None:
    """Свой цикл на каждую биржу: медленная биржа не задерживает остальные."""
    tag = f"{name}:{kind}"
    first = True
    while True:
        limit = FIRST_POLL_SEC if first or tag not in _last_ok else 10
        if not await _within(_poll_one(name, kind, ex), limit) and status.get(tag) is None:
            status[tag] = f"нет ответа, с: {limit}"  # число в конце — перевод по фразе (srv.json)
        first = False
        gap = max(POLL_GAP.get(name, POLL_GAP_DEFAULT), POLL_GAP_SPOT if kind == "spot" else 0)
        if status.get(tag) is not None:
            gap = max(gap, 15)
        elif not scan_fast:
            gap = max(gap, min(ALERT_GAP, _rare_gap()) if scan_alerts else _rare_gap())
        await _nap(gap)


def start_pollers() -> None:
    for name, ex in perp.items():
        _pollers.append(asyncio.create_task(_poller(name, "perp", ex)))
    for name, ex in spot.items():
        _pollers.append(asyncio.create_task(_poller(name, "spot", ex)))


_rate_cursor: dict[str, int] = {}
_interval_mode: dict[str, str] = {}
_interval_fail: dict[str, int] = {}
_batch_ok: set[str] = set()
RATE_CHUNK = 40
INTERVAL_CHUNK = 40


def _quote_symbol(name: str, symbol: str) -> str:
    if _key(name, "perp", symbol) in quotes:
        return symbol
    if ":" not in symbol:
        for settle in (":USDT", ":USDC"):
            if _key(name, "perp", symbol + settle) in quotes:
                return symbol + settle
    return symbol


def _save_rate(name: str, row) -> None:
    symbol = _quote_symbol(name, getattr(row, "symbol", "") or "")
    if not symbol:
        return
    key = _key(name, "perp", symbol)
    prev = funding.get(key) or {}
    hours = _interval_hours(getattr(row, "raw", None) or {})
    funding[key] = {
        "rate": _num(row.rate) * 100,
        "intervalH": hours if hours is not None else prev.get("intervalH"),
        "mark": _num(row.mark_price) or prev.get("mark") or 0,
        "index": _num(row.index_price) or prev.get("index"),
        "ts": int(row.timestamp or 0),
        "next": int(getattr(row, "next_funding_time", 0) or 0) or prev.get("next"),
    }


def _perp_symbols(name: str) -> list[str]:
    return [q["symbol"] for q in quotes.values() if q["venue"] == name and q["kind"] == "perp"]


def _chunk(name: str, symbols: list[str], size: int) -> list[str]:
    if not symbols:
        return []
    start = _rate_cursor.get(name, 0) % len(symbols)
    picked = [symbols[(start + i) % len(symbols)] for i in range(min(size, len(symbols)))]
    _rate_cursor[name] = (start + len(picked)) % len(symbols)
    return picked


async def _rates(ex, symbols: list[str]):
    async def one(symbol: str):
        try:
            return await ex.funding_rate(symbol)
        except (errors.BytxError, Exception):
            return None

    rows = await asyncio.gather(*(one(symbol) for symbol in symbols))
    return [row for row in rows if row]


async def _fill_intervals(name: str, ex) -> None:
    """Один запрос пачки периодов. Binance отдаёт их отдельно от ставки, без этого в таблице тире.
    У остальных бирж период приходит со ставкой: повторный запрос ставок ничего не добавит."""
    if name != "binance":
        return
    try:
        intervals = await ex.funding_intervals()
    except (errors.BytxError, Exception):
        return
    for raw_symbol, hours in intervals.items():
        symbol = _quote_symbol(name, raw_symbol)
        key = _key(name, "perp", symbol)
        if hours and key in funding and not funding[key].get("intervalH"):
            funding[key]["intervalH"] = hours


async def _history_hours(ex, symbol: str) -> float | None:
    try:
        rows = await ex.funding_history(symbol, limit=3)
    except (errors.BytxError, Exception):
        return None
    stamps = sorted({int(row.timestamp) for row in rows if getattr(row, "timestamp", None)})
    if len(stamps) < 2:
        return None
    return _parse_hours((stamps[-1] - stamps[-2]) / 3_600_000)


async def poll_funding() -> None:
    """Сначала общая пачка. Если биржа просит список символов — берём свои перпы порциями.
    Период, которого нет в пачке, добираем точечно: из funding_rate, иначе из истории выплат."""

    async def one(name, ex):
        symbols = _perp_symbols(name)
        try:
            batch = await ex.funding_rates()
        except errors.NotSupported:
            batch = None
        except (errors.BytxError, Exception):
            batch = None
        if batch:
            _batch_ok.add(name)
            rows = batch.values() if isinstance(batch, dict) else batch
            for row in rows or []:
                _save_rate(name, row)
        elif symbols and name not in _batch_ok:
            for row in await _rates(ex, _chunk(name, symbols, RATE_CHUNK)):
                _save_rate(name, row)
        # Пачка часто неполная: KuCoin и OKX не отдают все перпы. Добираем пропуски.
        if symbols:
            absent = [symbol for symbol in symbols if _key(name, "perp", symbol) not in funding]
            if absent:
                for row in await _rates(ex, _chunk(name + ":gap", absent, RATE_CHUNK)):
                    _save_rate(name, row)

        if symbols and any(not (funding.get(_key(name, "perp", symbol)) or {}).get("intervalH") for symbol in symbols):
            await _fill_intervals(name, ex)

        missing = []
        for symbol in symbols:
            key = _key(name, "perp", symbol)
            row = funding.get(key)
            if not row or row.get("intervalH"):
                continue
            missing.append(symbol)
        # Сначала крупные ставки: их видно на вкладке. Редкая ошибка не прячет их в конец очереди.
        missing.sort(key=lambda symbol: (
            -abs(funding[_key(name, "perp", symbol)]["rate"]),
            _interval_fail.get(_key(name, "perp", symbol), 0),
        ))
        if not missing:
            return
        chunk = missing[:INTERVAL_CHUNK]
        if _interval_mode.get(name) != "history":
            rows = await _rates(ex, chunk)
            found = False
            for row in rows:
                symbol = _quote_symbol(name, row.symbol)
                before = (funding.get(_key(name, "perp", symbol)) or {}).get("intervalH")
                _save_rate(name, row)
                if not before and (funding.get(_key(name, "perp", symbol)) or {}).get("intervalH"):
                    found = True
            # Пустой ответ — биржа не ответила, повторим. Ответ без периода — только история выплат.
            if rows and not found:
                _interval_mode[name] = "history"
        if _interval_mode.get(name) == "history":
            hours = await asyncio.gather(*(_history_hours(ex, symbol) for symbol in chunk))
            for symbol, value in zip(chunk, hours):
                key = _key(name, "perp", symbol)
                if value and key in funding:
                    funding[key]["intervalH"] = value
                elif key in funding:
                    _interval_fail[key] = _interval_fail.get(key, 0) + 1

    await asyncio.gather(*(one(n, ex) for n, ex in fund_ex.items()), return_exceptions=True)


def levels(book) -> tuple[list[dict], list[dict]]:
    def take(side):
        out = []
        for px, sz in (side or [])[:24]:
            if px and sz:
                out.append({"price": float(px), "size": float(sz)})
        return out

    return take(book.bids), take(book.asks)


_steps: dict[tuple[str, str, str], float] = {}


async def price_step(venue: str, symbol: str, kind: str) -> float | None:
    """Шаг цены рынка (кэш на процесс). Только для бирж с шагом в тиках: у Hyperliquid цена — значащие цифры."""
    k = (venue, kind, symbol)
    if k in _steps:
        return _steps[k]
    ex = client(venue, kind)
    if not ex:
        return None
    try:
        m = await ex.market(symbol)
    except Exception:
        return None  # не кэшируем: следующий стакан спросит снова
    raw = getattr(ex, "_ex", None)
    step = m.price_step if getattr(raw, "precisionMode", TICK_SIZE) == TICK_SIZE else None
    if step and step > 0:
        _steps[k] = step
    return _steps.get(k)


DEMO_FIELDS = {"priceStep": "price_step", "amountStep": "amount_step", "minAmount": "min_amount", "minCost": "min_cost",
               "maxLeverage": "max_leverage", "contractSize": "contract_size", "makerFee": "maker_fee", "takerFee": "taker_fee"}


def watch_rows(items: list) -> list[dict]:
    """Обзор рынка: котировки выбранных монет из общего опроса бирж (без своих запросов). Нет котировки — строки нет."""
    out = []
    for it in items[:200]:
        if not isinstance(it, dict):
            continue
        q = quotes.get(_key(str(it.get("venue")), str(it.get("kind")), str(it.get("symbol"))))
        if q is None:
            continue
        mid = (q["bid"] + q["ask"]) / 2
        out.append({k: q[k] for k in ("venue", "kind", "symbol", "base", "bid", "ask", "last", "volumeUsd", "ts")}
                   | {"pct": q.get("pct"),  # bid = ask = last — биржа не дала стакан в тикере (Binance perp): спреда не знаем
                      "spreadPct": (q["ask"] - q["bid"]) / mid * 100 if mid and not q["bid"] == q["ask"] == q["last"] else None})
    return out


async def symbol_spec(venue: str, kind: str, symbol: str) -> dict:
    """Окно символа: спецификация рынка биржи + комиссия + фандинг. ValueError — нет такого рынка."""
    ex = client(venue, kind)
    if not ex:
        raise ValueError(f"биржа {venue} {kind} не подключена")
    try:
        m = await ex.market(symbol)
    except errors.BytxError as exc:
        raise ValueError(f"рынок {symbol} на {venue}: {str(exc)[:200]}") from None
    raw = getattr(ex, "_ex", None)
    tick = getattr(raw, "precisionMode", TICK_SIZE) == TICK_SIZE
    q = quotes.get(_key(venue, kind, symbol)) or {}
    # у demo-счёта биржи свои рынки (OKX LINK: лот 0.01 вместо 0.1, Binance: минимум 5 USDT вместо 20) — показать отличия
    from . import trade
    demo, account = {}, None
    mine = [x for x in trade._sessions.values() if x.venue == venue and (kind == "spot") == (x.kind == "spot")]
    for x in sorted(mine, key=lambda x: x.demo):  # комиссия счёта (уровень VIP) — с ключа, live важнее demo
        try:
            f = await x.ex.trading_fee(symbol)
        except errors.BytxError:
            continue
        if f.taker is not None:
            account = {"maker": f.maker, "taker": f.taker, "demo": x.demo}
            break
    ses = next((x for x in mine if x.demo), None)
    if ses is not None:
        try:
            d = await ses.ex.market(symbol)
            for k, a in DEMO_FIELDS.items():
                if getattr(d, a) != getattr(m, a):
                    demo[k] = getattr(d, a)
        except errors.BytxError:
            pass
    return {"venue": venue, "kind": kind, "symbol": symbol, "id": m.id, "base": m.base, "quote": m.quote, "settle": m.settle,
            "type": m.type, "contractSize": m.contract_size, "priceStep": m.price_step if tick else None,
            "priceDigits": None if tick else m.price_step, "amountStep": m.amount_step, "minAmount": m.min_amount,
            "minCost": m.min_cost, "maxLeverage": m.max_leverage, "makerFee": m.maker_fee, "takerFee": m.taker_fee,
            "active": m.active, "funding": funding.get(_key(venue, kind, symbol)) if kind == "perp" else None,
            "last": q.get("last"), "pct": q.get("pct"), "volumeUsd": q.get("volumeUsd"), "demo": demo,
            "accountFee": account}


async def load_book(venue: str, symbol: str, kind: str, ex=None, demo: bool = False) -> dict | None:
    ex = ex or client(venue, kind)
    if not ex:
        return None
    try:
        # Binance фьючерсы берут только 5/10/20/50/100/500/1000 (40 → -4021, стакан ноги без REST не грузился)
        book = await ex.order_book(symbol, 50 if venue == "binance" else 40)
        bids, asks = levels(book)
        return {"venue": venue, "symbol": symbol, "bids": bids, "asks": asks, "ts": book.timestamp or 0,
                "tick": _steps.get((venue, kind, symbol)), "demo": demo}
    except Exception:  # REST-снимок — запасной путь: любой сбой биржи = нет снимка, а не падение потока стакана
        return None


async def load_tape(venue: str, symbol: str, kind: str, ex=None, demo: bool = False) -> list[dict]:
    ex = ex or client(venue, kind)
    if not ex:
        return []
    try:
        trades = await ex.trades(symbol)
        out = []
        for t in trades or []:
            out.append({
                "venue": venue,
                "symbol": symbol,
                "ts": t.timestamp or 0,
                "price": float(t.price),
                "size": float(t.size),
                "side": t.side or "buy",
                "demo": demo,
            })
        return out
    except Exception:
        return []


_feed: asyncio.Queue = asyncio.Queue(maxsize=400)
_watch_tasks: dict[str, asyncio.Task] = {}
_watch_mode: dict[str, tuple] = {}  # ключ → (только лента, demo-ключ)


def book_feed() -> asyncio.Queue:
    return _feed


async def _put(item: dict) -> None:
    if _feed.full():
        try:
            _feed.get_nowait()
        except asyncio.QueueEmpty:
            pass
    await _feed.put(item)


def _trade(t, venue: str, symbol: str, demo: bool = False) -> dict:
    return {
        "venue": venue,
        "symbol": symbol,
        "ts": int(getattr(t, "timestamp", 0) or 0) or int(__import__("time").time() * 1000),
        "price": float(t.price),
        "size": float(t.size),
        "side": t.side or "buy",
        "demo": demo,
    }


async def _push_rest(venue: str, symbol: str, kind: str, ex=None, demo: bool = False, flow_key=None, tick=None) -> None:
    book = await load_book(venue, symbol, kind, ex, demo)
    if book:
        book["ts"] = int(__import__("time").time() * 1000)
        if flow_key:
            flow.on_book(flow_key, book["bids"], book["asks"], book["ts"], tick, src="rest")
        await _put({"type": "book", "book": book})
    tape = await load_tape(venue, symbol, kind, ex, demo)
    if tape:
        if flow_key:
            flow.on_trades(flow_key, tape)
        await _put({"type": "tape", "venue": venue, "symbol": symbol, "trades": tape, "demo": demo})


def watch_client(spec: dict):
    """Клиент потока стакана: на demo-ключе — demo-биржа этого ключа (свой стакан и лента), иначе живой рынок.
    Ключ ещё не подключён — None: поток подождёт, живой стакан вместо demo не показывается."""
    venue, kind = spec["venue"], spec.get("kind") or "perp"
    if not spec.get("demo"):
        return client(venue, kind)
    from . import trade
    ses, _ = trade._find(venue, kind, spec.get("keyId") or "")
    return ses.ex if ses is not None and ses.demo else None


WS_STALE_SEC = 3.0


async def _run_watch(key: str, spec: dict) -> None:
    """Стакан и лента — по WS. REST только пока WS молчит (нет потока у биржи, обрыв, переподключение)."""
    venue, symbol = spec["venue"], spec["symbol"]
    kind = spec.get("kind") or "perp"
    demo = bool(spec.get("demo"))
    ex = watch_client(spec)
    for _ in range(30):  # demo-ключ только что открыт: сессия подключается
        if ex or not demo:
            break
        await asyncio.sleep(1)
        ex = watch_client(spec)
    if not ex:
        return
    last = {"book": 0.0, "tape": 0.0}
    tape_only = bool(spec.get("tape"))  # доп. график раскладки: свечи живут от ленты, стакан не нужен
    # Шаг цены нужен интерфейсу для сетки стакана; ждём недолго — без него сетку оценит браузер.
    try:
        tick = None if tape_only else await asyncio.wait_for(price_step(venue, symbol, kind), 3)
    except Exception:
        tick = None

    async def books() -> None:
        try:
            async for book in ex.stream.order_book(symbol, depth=50):
                last["book"] = time.time()
                flow.on_book(key, book.bids, book.asks, int(last["book"] * 1000), tick)  # FLOW: сырые уровни до среза levels()
                bids, asks = levels(book)
                await _put({
                    "type": "book",
                    "book": {"venue": venue, "symbol": symbol, "bids": bids, "asks": asks,
                             "ts": int(last["book"] * 1000), "tick": tick, "demo": demo},  # время получения: часы биржи и Docker могут расходиться
                })
        except Exception:
            last["book"] = 0.0  # поток упал — дальше живём на REST

    async def tapes() -> None:
        stream = getattr(ex.stream, "trades", None)
        if stream is None:
            return
        try:
            async for t in stream(symbol):
                last["tape"] = time.time()
                flow.on_trades(key, [t])
                await _put({"type": "tape", "venue": venue, "symbol": symbol, "trades": [_trade(t, venue, symbol, demo)],
                            "demo": demo})
        except Exception:
            last["tape"] = 0.0

    async def rest_fallback() -> None:
        # Первый снимок сразу (история ленты, стакан до первого WS-сообщения), дальше — только при тишине WS.
        if tape_only:
            tape = await load_tape(venue, symbol, kind, ex, demo)
            if tape:
                await _put({"type": "tape", "venue": venue, "symbol": symbol, "trades": tape, "demo": demo})
        else:
            await _push_rest(venue, symbol, kind, ex, demo, flow_key=key, tick=tick)
        while True:
            await asyncio.sleep(1)
            now = time.time()
            if not tape_only and now - last["book"] > WS_STALE_SEC:
                book = await load_book(venue, symbol, kind, ex, demo)
                if book and time.time() - last["book"] > WS_STALE_SEC:
                    book["ts"] = int(time.time() * 1000)
                    flow.on_book(key, book["bids"], book["asks"], book["ts"], tick, src="rest")
                    await _put({"type": "book", "book": book})
            if now - last["tape"] > WS_STALE_SEC * 2:
                tape = await load_tape(venue, symbol, kind, ex, demo)
                if tape and time.time() - last["tape"] > WS_STALE_SEC * 2:
                    flow.on_trades(key, tape)
                    await _put({"type": "tape", "venue": venue, "symbol": symbol, "trades": tape, "demo": demo})

    # gather не снимает соседей, если один упал: потоки стакана и ленты жили бы дальше без хозяина
    jobs = [asyncio.ensure_future(c) for c in ([] if tape_only else [books()]) + [tapes(), rest_fallback()]]
    try:
        await asyncio.gather(*jobs)
    except asyncio.CancelledError:
        return
    finally:
        for j in jobs:
            j.cancel()


# Живые лучшие цены по WS для «горячего» набора: позиции, связки, открытые стаканы и монеты, видимые строки
# каждого клиента и общий топ спредов. Остальной рынок — REST-снимки: WS всего рынка через разбор ccxt
# стоит ~4× CPU ядра (замер PERF-B 02.12: 21 % → 80 %, обрывы по ping-pong).
LIVE_MAX = 200
LIVE_ROWS = 80       # строк общего топа спредов (по 2 ноги)
LIVE_VIEW_ROWS = 40  # верхних строк в фильтре каждого клиента со сканером на экране — «видимые»
LIVE_HOLD_SEC = 60  # строка выпала из топа — держим подписку минуту, пока есть место: не дёргать биржу
# Новых подписок в час на биржу (лимит на соединение): OKX — 480 subscribe/unsubscribe в час по докам.
LIVE_SUBS_PER_HOUR = {"okx": 400}
# Где лучшие цены брать из тикера, а не из потокового bbo: тикер с bid/ask приходит не чаще ~10 раз в секунду
# (OKX tickers 100 мс вместо bbo-tbt, Bybit linear tickers 100 мс вместо orderbook.1 по 10 мс, Bitget ticker вместо books1),
# разбор ccxt — главная цена WS. У Bybit спота в WS-тикере нет bid/ask, у Binance перпа — тоже: там bbo.
LIVE_TICKER = {("okx", "perp"), ("okx", "spot"), ("bybit", "perp"), ("bitget", "perp"), ("bitget", "spot"),
               ("kucoin", "spot")}  # KuCoin спот: /market/ticker 100 мс вместо level1
_live: dict[str, asyncio.Task] = {}
_live_want: dict[str, float] = {}
_live_started: dict[str, list[float]] = {}
live_stats = {"updates": 0, "errors": 0, "lastError": None}
_live_upd: dict[str, int] = {}  # обновлений по биржам — где поток дорогой
_live_none: set[tuple[str, str]] = set()


async def _run_live(key: str, venue: str, kind: str, symbol: str) -> None:
    ex = client(venue, kind)
    if not ex:
        return
    feed = ex.stream.ticker if (venue, kind) in LIVE_TICKER else ex.stream.best_bid_ask
    try:
        async for t in feed(symbol):
            q = quotes.get(key)
            bid, ask = _num(t.bid), _num(t.ask)
            if not q or bid <= 0 or ask <= 0 or bid > ask:
                continue
            now = time.time()
            q.update(bid=bid, ask=ask, seen=now, ts=int(t.timestamp or now * 1000), ws=True)
            live_stats["updates"] += 1
            _live_upd[venue] = _live_upd.get(venue, 0) + 1
    except asyncio.CancelledError:
        raise
    except NotSupported:  # ccxt-класс: bytx.errors.NotSupported — его наследник
        _live_none.add((venue, kind))  # потока нет у биржи (MEXC перп: bookTicker только спот) — не переподписываем
    except Exception as e:  # обрыв — строка живёт на REST, sync_live поднимет поток снова
        live_stats["errors"] += 1
        live_stats["lastError"] = f"{venue}: {str(e)[:150]}"


def live_info() -> dict:
    by: dict[str, int] = {}
    for key, t in _live.items():
        if not t.done():
            v = key.split("|", 1)[0]
            by[v] = by.get(v, 0) + 1
    return {"subs": len(_live), "running": sum(by.values()), "byVenue": by, "updatesByVenue": dict(_live_upd),
            "noStream": sorted(f"{v}:{k}" for v, k in _live_none), **live_stats}


def row_legs(rows: list[dict], views: list[list[dict]]) -> list[tuple[str, str, str]]:
    """Ноги горячих строк: сначала видимые строки клиентов, затем общий топ спредов (rows отсортированы по спреду)."""
    legs = []
    for r in [*(r for v in views for r in v[:LIVE_VIEW_ROWS]), *rows[:LIVE_ROWS]]:
        legs += [(r["buyVenue"], r["kind"], r["buySymbol"]), (r["sellVenue"], r["kind"], r["sellSymbol"])]
    return legs


def _sub_budget(venue: str, now: float) -> bool:
    cap = LIVE_SUBS_PER_HOUR.get(venue)
    if cap is None:
        return True
    started = _live_started.setdefault(venue, [])
    started[:] = [t for t in started if now - t < 3600]
    return len(started) < cap


def sync_live(legs: list[tuple[str, str, str]]) -> None:
    """legs — по убыванию важности. Набор: нужные сейчас (первые LIVE_MAX), затем недавно нужные (гистерезис
    LIVE_HOLD_SEC) — пока есть место. Новая горячая строка вытесняет удержанную, а не ждёт её истечения."""
    now = time.time()
    rank: dict[str, int] = {}
    for venue, kind, symbol in legs:
        key = _key(venue, kind, symbol)
        if key not in rank and len(rank) < LIVE_MAX:
            rank[key] = len(rank)
            _live_want[key] = now
    for key, at in list(_live_want.items()):
        if now - at > LIVE_HOLD_SEC:
            _live_want.pop(key)
    order = sorted(_live_want, key=lambda k: (k not in rank, rank.get(k, 0), -_live_want[k], k not in _live))
    keep = set(order[:LIVE_MAX])
    for key in list(_live):
        if key not in keep or _live[key].done():
            _live.pop(key).cancel()
    for key in order[:LIVE_MAX]:
        if key not in _live and key in quotes:
            venue, kind, symbol = key.split("|", 2)
            if (venue, kind) in _live_none or not _sub_budget(venue, now):
                continue
            _live_started.setdefault(venue, []).append(now)
            _live[key] = asyncio.create_task(_run_live(key, venue, kind, symbol))


def sync_watch(items: list[dict]) -> None:
    wanted: dict[str, dict] = {}
    for b in items:
        if not b.get("venue") or not b.get("symbol"):
            continue
        kind = b.get("kind") or "perp"
        wanted[f"{b['venue']}|{kind}|{b['symbol']}"] = {**b, "kind": kind}

    def mode(spec: dict) -> tuple:
        return bool(spec.get("tape")), (spec.get("keyId") or "") if spec.get("demo") else None

    for key in list(_watch_tasks):
        if key not in wanted or _watch_mode.get(key) != mode(wanted[key]):
            _watch_tasks.pop(key).cancel()
            _watch_mode.pop(key, None)
    for key, spec in wanted.items():
        task = _watch_tasks.get(key)
        if task is None or task.done():
            _watch_mode[key] = mode(spec)
            _watch_tasks[key] = asyncio.create_task(_run_watch(key, spec))


async def load_candles(venue: str, symbol: str, kind: str, tf="4h", limit=500) -> list[tuple[int, float]]:
    rows = await load_ohlc(venue, symbol, kind, tf, limit)
    return [(row["t"], row["c"]) for row in rows]


def _bars(rows) -> list[dict]:
    out = []
    for c in rows or []:
        if not c.timestamp or not c.close:
            continue
        out.append({
            "t": int(c.timestamp),
            "o": float(c.open),
            "h": float(c.high),
            "l": float(c.low),
            "c": float(c.close),
            "v": float(c.volume or 0),
        })
    return out


async def load_ohlc(
    venue: str, symbol: str, kind: str, tf: str, limit: int,
    since: int | None = None, until: int | None = None, ex=None,
) -> list[dict]:
    ex = ex or client(venue, kind)
    if not ex:
        return []
    try:
        # Blofin и похожие биржи листают историю только через until, since даёт ту же последнюю страницу.
        rows = await ex.candles(symbol, tf, since=since, limit=limit, until=until or None)
    except asyncio.CancelledError:
        # Д-1: отменили не нас, а общую загрузку рынков ccxt (markets_loading) — это обрыв связи, не 500
        if asyncio.current_task() and asyncio.current_task().cancelling():
            raise
        return []
    except errors.BytxError:
        if until:
            return await load_ohlc(venue, symbol, kind, tf, limit, since, None, ex)
        return []
    out = _bars(rows)
    if until and (not out or out[0]["t"] > until):
        return await load_ohlc(venue, symbol, kind, tf, limit, since, None, ex)
    return out


def liquid_bases(min_volume: float, quote="USDT") -> list[dict]:
    best: dict[str, dict] = {}
    for q in quotes.values():
        if q["kind"] != "perp" or q["quote"] != quote or q["volumeUsd"] < min_volume:
            continue
        prev = best.get(q["base"])
        if not prev or q["volumeUsd"] > prev["volumeUsd"]:
            best[q["base"]] = q
    return sorted(best.values(), key=lambda x: -x["volumeUsd"])
