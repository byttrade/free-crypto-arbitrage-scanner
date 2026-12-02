"""Клавиши, звуки и пороги формы «Скальпинг» (`scalp.settings`) — в ядре, одни на окно и веб. Контракт scalp.md §7, §11."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULTS = {
    "ver": 1,
    "keys": {
        "buyMarket": "B", "sellMarket": "S", "closePos": "Shift+X", "closeHalf": "Shift+H",
        "cancelAll": "C", "cancelBuys": "Shift+C", "cancelSells": "Alt+C", "reverse": "",
        "buyLimit": "Shift+B", "sellLimit": "Shift+S",  # §11 п.3: лимитка по лучшей цене
        "vol1": "1", "vol2": "2", "vol3": "3", "vol4": "4", "vol5": "5",
        "center": "Space", "rowsUp": "=", "rowsDown": "-", "moveUp": "Up", "moveDown": "Down",
    },
    "volumes": [10, 25, 50, 100, 250],  # §11 п.4: USDT
    "sounds": {  # §11 п.5
        "fill": {"on": True, "vol": 0.6, "hz": 880, "ms": 180},
        "placed": {"on": True, "vol": 0.4, "hz": 740, "ms": 70},
        "bigTrade": {"on": True, "vol": 0.4, "hz": 660, "ms": 90},
        "densEaten": {"on": True, "vol": 0.6, "hz": 520, "ms": 250},
        "densPulled": {"on": False, "vol": 0.4, "hz": 400, "ms": 120},
        "alert": {"on": True, "vol": 0.7, "hz": 1040, "ms": 300},
    },
    "dens": {"mult": 5, "minAgeMs": 3000, "auto": True},
    "coins": {},
}
RESERVED = {"Ctrl+K", "Ctrl+W", "Ctrl+Q"}
MODS = ("Ctrl", "Alt", "Shift", "Meta")
NAMED = {"Space", "Up", "Down", "Left", "Right", "Tab", "Return", "Enter", "Esc", "Backspace", "Del", "Ins",
         "Home", "End", "PgUp", "PgDown", *(f"F{i}" for i in range(1, 13))}

_cur: dict | None = None


def _file() -> Path:
    return Path(os.environ.get("DATA_DIR", "data")) / "scalp.json"


def get() -> dict:
    global _cur
    if _cur is None:
        _cur = copy.deepcopy(DEFAULTS)
        try:
            saved = json.loads(_file().read_text(encoding="utf-8"))
            for k in ("keys", "sounds", "dens", "coins"):
                _cur[k].update(saved.get(k) or {})
            if isinstance(saved.get("volumes"), list) and len(saved["volumes"]) == 5:
                _cur["volumes"] = saved["volumes"]
        except (OSError, ValueError, AttributeError):
            pass
    return _cur


def norm_key(s: str) -> str | None:
    """Запись QKeySequence.toString(); Meta (Cmd на macOS) = Ctrl, как в окне. Не клавиша — None."""
    if s == "":
        return ""
    parts = s.split("+") if s != "+" else ["+"]
    if s.endswith("++"):
        parts = parts[:-2] + ["+"]
    *mods, key = parts
    mods = [m.capitalize() for m in mods]
    mods = ["Ctrl" if m == "Meta" else m for m in mods]
    if any(m not in MODS for m in mods) or len(set(mods)) != len(mods):
        return None
    if len(key) == 1 and key.isprintable() and key != " ":
        key = key.upper()
    elif key not in NAMED:
        return None
    return "+".join([m for m in MODS if m in mods] + [key])


def _check(new: dict, patched=()) -> dict | None:
    """Ошибка как в §7.2 или None. busy: `with` — команда, у которой клавиша уже есть (изменённые — последними)."""
    seen: dict[str, str] = {}
    for cmd in sorted(new["keys"], key=lambda c: c in patched):
        val = new["keys"][cmd]
        if cmd not in DEFAULTS["keys"] or not isinstance(val, str):
            return {"err": "bad", "key": val, "with": cmd}
        k = norm_key(val)
        if k is None:
            return {"err": "bad", "key": val, "with": cmd}
        if k in RESERVED:
            return {"err": "reserved", "key": val, "with": cmd}
        if k and k in seen:
            return {"err": "busy", "key": val, "with": seen[k]}
        new["keys"][cmd] = k
        if k:
            seen[k] = cmd
    v = new["volumes"]
    if not (isinstance(v, list) and len(v) == 5 and all(isinstance(x, (int, float)) and x > 0 for x in v)):
        return {"err": "bad", "key": "volumes"}
    for name, s in new["sounds"].items():
        ok = name in DEFAULTS["sounds"] and isinstance(s, dict) and isinstance(s.get("on"), bool) \
            and 0 <= float(s.get("vol", -1)) <= 1 and 50 <= float(s.get("hz", 0)) <= 5000 and 10 <= float(s.get("ms", 0)) <= 2000
        if not ok:
            return {"err": "bad", "key": f"sounds.{name}"}
    d = new["dens"]
    if not (float(d.get("mult", 0)) > 0 and float(d.get("minAgeMs", -1)) >= 0 and isinstance(d.get("auto"), bool)):
        return {"err": "bad", "key": "dens"}
    for coin, c in new["coins"].items():
        if not isinstance(c, dict) or any(not isinstance(x, (int, float)) or x < 0 for x in c.values()):
            return {"err": "bad", "key": f"coins.{coin}"}
    return None


def set_(patch: dict) -> dict:
    """Ответ `scalp.settings` (без type). Ошибка — ничего не сохраняется."""
    global _cur
    cur = get()
    new = copy.deepcopy(cur)
    try:
        for k in ("keys", "sounds", "dens"):
            for name, val in (patch.get(k) or {}).items():
                new[k][name] = {**new[k][name], **val} if k == "sounds" and name in new[k] and isinstance(val, dict) else val
        for coin, val in (patch.get("coins") or {}).items():
            if val is None:
                new["coins"].pop(coin, None)  # null — вернуть монету к автопорогу
            else:
                new["coins"][coin] = val
        if "volumes" in patch:
            new["volumes"] = patch["volumes"]
        err = _check(new, set(patch.get("keys") or {}))
    except (TypeError, ValueError, AttributeError):
        err = {"err": "bad"}
    if err:
        return {"ok": False, **err, "settings": {}}
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)
    _cur = new
    return {"ok": True, "settings": new}


def reset() -> None:
    """Для тестов: перечитать файл при следующем get()."""
    global _cur
    _cur = None

