"""Индикаторы графика для веб-панели: каталог реестра и расчёт рядов в ядре (команды hub studies_catalog / studies).

Расчёт — тот же реестр studies.py, что у окна программы (эталон — TradingView), второй копии формул нет.
Свечи — те же, что у /api/candles (hub.candles), с кэшем: повторный запрос тянет с биржи только хвост.
Свои индикаторы на Python (userind) считает отдельный процесс без ключей в окружении, по одному расчёту, с таймаутом.
Свои индикаторы на языке конструктора (`arbdesk.study/2`, I2) — файлы `.ind` (текст RU/EN) и `.json` (модель) в той же папке:
белый список функций без кода, поэтому считаются в процессе, как реестр, и не требуют режима разработчика.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import shutil
import time
from pathlib import Path

import numpy as np

from . import pro
from . import studies as st

ui = pro("userind")  # свои индикаторы — Pro; без него в меню только реестр studies
from .series import Bars

log = logging.getLogger(__name__)

MAX_BARS = 1000      # столько отдаёт hub.candles за раз; дальше в историю индикаторы веба не считаются
FRESH_SEC = 2.0      # несколько графиков одной монеты — одна загрузка с биржи
CACHE = 32
WEB_SKIP = ("vp",)   # профиль объёма считает вид окна по видимому диапазону — у веба его нет

_bars: dict[tuple, tuple[float, Bars]] = {}
_lock = asyncio.Lock()
_proc: asyncio.subprocess.Process | None = None
_tmp: str | None = None  # рабочая папка процесса индикаторов
_hung: dict[str, float] = {}  # путь → mtime, на котором свой индикатор завис (до правки файла не запускаем)
_req = 0


def catalog() -> dict:
    """Реестр для меню: id, имя, группа, панель, параметры, выходы (цвет, стиль), уровни, диапазон; папка своих."""
    if ui:
        ui.scan(st.STUDIES)  # папка своих индикаторов — заново при каждом открытии меню
    return {"rows": [{"id": k, "name": s["name"], "group": s["group"], "pane": s["pane"], "p": s["p"], "o": s["o"],
                      "levels": s["levels"], "rng": s["rng"]} for k, s in st.STUDIES.items() if k not in WEB_SKIP],
            "folder": str(ui.folder()) if ui else ""}


async def _load(key: tuple, limit: int, candles) -> Bars:
    now = time.monotonic()
    hit = _bars.get(key)
    if hit and len(hit[1]) >= limit and now - hit[0] < FRESH_SEC:
        return hit[1]
    if hit and len(hit[1]) >= limit:
        fresh = await candles(*key, 30)
        if fresh and fresh[0]["t"] <= hit[1].t[-1]:  # хвост стыкуется с кэшем — без перезагрузки истории
            hit[1].merge(fresh)
            _bars[key] = (now, hit[1])
            return hit[1]
    b = Bars()
    b.set(await candles(*key, limit))
    _bars.pop(key, None)
    _bars[key] = (now, b)
    while len(_bars) > CACHE:
        _bars.pop(next(iter(_bars)))
    return b


def _num(a) -> list:
    return [None if not math.isfinite(x) else x for x in np.asarray(a, dtype=float).tolist()]


async def compute(msg: dict, candles) -> dict:
    """{venue, symbol, kind, tf, limit, items: [{id, p, c, lv}]} → {t: [мс], items: [{…, out: [{k, c, s, v}]}]}.
    candles(venue, symbol, kind, tf, limit) — загрузчик hub.candles (ValueError — неверный запрос)."""
    key = (str(msg.get("venue") or ""), str(msg.get("symbol") or ""), str(msg.get("kind") or "perp"), str(msg.get("tf") or "5m"))
    limit = max(30, min(int(msg.get("limit") or 500), MAX_BARS))
    raw = [x for x in (msg.get("items") or [])[:st.MAX_ITEMS] if isinstance(x, dict)]
    if ui and any(str(x.get("id", "")).startswith(("user:", "lang:")) and x.get("id") not in st.STUDIES for x in raw):
        ui.scan(st.STUDIES)  # веб открыт раньше, чем ядро видело папку
    items = [it for x in raw if x.get("id") not in WEB_SKIP and (it := st.norm(x))]
    bars = await _load(key, limit, candles)
    if not len(bars):
        return {"t": [], "items": []}
    calc = st.Calc(items)
    calc.full(bars)
    t = [int(x) for x in bars.t.tolist()]  # до await своих индикаторов: кэш свечей могут дописать параллельно
    errs: dict[int, str] = {}
    for j, it in enumerate(items):
        if st.STUDIES[it["id"]].get("user"):
            err = await _user(j, it, bars, calc)
            if err:
                errs[j] = err
    out = []
    for j, it in enumerate(items):
        s = st.STUDIES[it["id"]]
        row = {"id": it["id"], "p": it["p"], "label": st.label(it), "pane": s["pane"], "lv": it["lv"], "rng": s["rng"],
               "out": [{"k": o["k"], "c": c, "s": o["s"], "v": _num(calc.get(f"{j}.{o['k']}"))} for o, c in zip(s["o"], it["c"])]}
        if j in errs:
            row["err"] = errs[j]
        out.append(row)
    return {"t": t, "items": out}


async def _user(j: int, it: dict, bars: Bars, calc: st.Calc) -> str | None:
    """Свой индикатор в отдельном процессе (протокол userind.pack/unpack). Ошибка — текст, процесс ядра живёт."""
    global _proc, _req, _tmp
    spec = st.STUDIES[it["id"]]
    path = spec["user"]
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return "файл индикатора не найден"
    if _hung.get(path) == mt:
        return f"дольше {ui.TIMEOUT_MS // 1000} с — исправьте файл"
    if not ui.allowed():
        return ui.OFF
    n = len(bars)
    off = max(0, n - ui.LIMIT)
    cols = {k: np.array(getattr(bars, k)[off:n]) for k in "tohlcv"}
    async with _lock:
        if _proc is None or _proc.returncode is not None:
            _kill()
            _tmp = ui.workdir()
            _proc = await asyncio.create_subprocess_exec(
                *ui.worker_cmd(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=ui.clean_env(), cwd=_tmp)
        _req += 1
        buf = bytearray()
        try:
            _proc.stdin.write(ui.pack({"req": _req, "path": path, "params": it["p"], "outs": [o["k"] for o in spec["o"]]}, cols))
            await _proc.stdin.drain()
            async with asyncio.timeout(ui.TIMEOUT_MS / 1000):
                while (got := ui.unpack(buf)) is None:
                    chunk = await _proc.stdout.read(1 << 20)
                    if not chunk:
                        raise ConnectionError("процесс индикаторов завершился")
                    buf += chunk
        except TimeoutError:
            _hung[path] = mt
            _kill()
            return f"дольше {ui.TIMEOUT_MS // 1000} с — остановлен"
        except (OSError, ConnectionError, ValueError) as exc:
            _kill()
            return str(exc)[:200]
    head, arrays, _ = got
    if head.get("err"):
        return head["err"]
    calc.put(j, arrays, off)
    return None


def _kill() -> None:
    global _proc, _tmp
    if _proc is not None and _proc.returncode is None:
        _proc.kill()
    _proc = None
    if _tmp is not None:
        shutil.rmtree(_tmp, ignore_errors=True)
        _tmp = None


# --- I2: свои индикаторы на языке конструктора ---
LANG_EXT = (".ind", ".json")
_STYLE = {"line": "line", "histogram": "hist", "dots": "dots", "dashed": "dash"}
_COLORS = (st.LIME, st.ORANGE, st.BLUE, st.PINK, st.CYAN, st.VIOLET, st.GREY)


def lang_spec(path: Path) -> dict | None:
    """Файл индикатора на языке (`.ind` — текст, `.json` — модель arbdesk.study/2) → элемент реестра studies или None
    (не индикатор, ошибки модели, нечего рисовать)."""
    E, M = pro("rules.eval"), pro("rules.model")  # зовёт только userind (Pro), с ним есть и rules

    try:
        raw = path.read_text(encoding="utf-8")
        if path.suffix == ".json":
            doc = json.loads(raw)
        else:
            doc = pro("rules.lang.parser").parse(raw).model
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("format") != "arbdesk.study/2" or not doc.get("plots"):
        return None
    errs = M.check(doc)
    if errs:
        log.info("свой индикатор %s не принят: %s", path.name, errs[0].get("ru", errs[0].get("code")))
        return None
    mp = doc.get("params") or {}
    ps = [{"k": k, "d": int(p["v"]) if p.get("int") else p["v"], "min": p.get("min", -1e9), "max": p.get("max", 1e9)}
          for k, p in mp.items() if isinstance(p.get("v"), (int, float)) and not isinstance(p["v"], bool)]
    outs = [{"k": p["ref"], "c": p.get("color") or _COLORS[j % len(_COLORS)], "s": _STYLE.get(p.get("style"), "line")}
            for j, p in enumerate(doc["plots"])]
    lv = []
    for x in doc.get("levels") or []:
        v = mp.get(x.get("v"), {}).get("v") if isinstance(x, dict) else x
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lv.append(float(v))
    keys = [p["k"] for p in ps]
    defs = E.def_table(doc)
    state = any(E.has_state(d["e"], defs) for d in doc["defs"])

    def fn(b, *vals):
        n = len(b["c"])
        try:
            calc = E.Program(doc, dict(zip(keys, vals)), checked=True).series(b)
            return {o["k"]: np.asarray(calc.line(o["k"]), dtype=float) for o in outs}
        except Exception as exc:  # noqa: BLE001 — чужая модель не должна ронять график; линия пустая, причина — в журнал
            log.warning("свой индикатор %s: %s", path.name, str(exc)[:200])
            return {o["k"]: np.full(n, np.nan) for o in outs}

    rng = doc.get("range")
    # shortcut: индикатор с состоянием (var/prev) пересчитывается целиком на каждой сделке (back — вся история);
    # медленно на длинной истории — тогда хранить состояние, как у накопительных реестра.
    return {"name": str(doc["name"])[:40], "group": "user", "pane": "main" if doc.get("pane") == "chart" else "sub", "fn": fn,
            "lang": str(path), "p": ps, "o": outs[:8], "levels": lv[:4], "rng": tuple(rng) if rng else None,
            "back": 10 ** 9 if state else 0, "cum": False, "day": False}
