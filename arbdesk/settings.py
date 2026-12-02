from __future__ import annotations

import json
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "data"))
FILE = DATA_DIR / "settings.json"

DEFAULTS = {
    "telegramToken": "",
    "telegramChatId": "",
    "minSpreadPct": 0.35,
    "velocityPct": 0.12,
    "velocityWindowSec": 20,
    "cooldownSec": 180,
    "minVolumeUsd": 500_000,
    "minFundingPct": 0.08,
    "slippagePct": 0.05,  # запас на проскальзывание сверх комиссий бирж, на всю связку
    "sizeUsd": 1000,  # объём для «спреда на объём» по стакану
    "corrMin": 0.75,
    "zEntry": 2.0,
    "zExit": 0.5,
    "tgMaxPerMin": 12,
    "maxQuoteAgeSec": 60,
    "watch": [],  # избранные монеты: алерт по ним с порогом watchNetPct, без фильтра объёма
    "watchNetPct": 0.1,
    "liqAlertPct": 10,  # оповещение, когда до ликвидации позиции меньше стольких % цены; 0 — выключено
    "autoUpdate": "on",  # bytx и сама панель: on | notify | off
    "libsUpdate": "auto",  # библиотеки собранной программы: auto (с live-ключом — спросить) | ask | off
    "robotsDev": False,  # R1: свои роботы на Python (код с правами пользователя) — только в режиме разработчика
    "botMinVolumeUsd": 5_000_000,  # R9: монета бота — с оборотом за 24 ч не ниже (USDT)
    "botPriceBandPct": 5,  # R9: лимитная цена робота — не дальше ±N % от mid
}
# R9: пороги защиты ботов — только в этих пределах (ниже — уже не защита от перекачки через неликвид)
BOT_LIMITS = {"botMinVolumeUsd": (1_000_000, 1e12), "botPriceBandPct": (0.1, 20)}
_BOT_LIMIT_NAMES = {"botMinVolumeUsd": ("оборот монеты для бота", "USDT"), "botPriceBandPct": ("коридор цены бота", "%")}


def _num(x: float) -> str:
    return format(x, "f").rstrip("0").rstrip(".")


def bot_limit_error(patch: dict) -> str:
    """Текст отказа для порогов ботов вне BOT_LIMITS ("" — всё в пределах); клиенты показывают его как есть."""
    for k, (lo, hi) in BOT_LIMITS.items():
        v = patch.get(k)
        if k in patch and not (isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi):
            name, unit = _BOT_LIMIT_NAMES[k]
            return f"{name}: допустимо от {_num(lo)} до {_num(hi)} {unit}"
    return ""

MASK = "••••"

_current = dict(DEFAULTS)
# S2: токен Telegram живёт в vault.json (ключом хранилища); в settings.json — только пока хранилище не открыто
# (старая версия или токен задан при закрытых ключах): при открытии vault переносит его к себе
_plain = False


def get() -> dict:
    return dict(_current)


def public() -> dict:
    """Для браузера: токен бота не отдаём, только хвост."""
    out = get()
    token = out["telegramToken"]
    out["telegramToken"] = MASK + token[-4:] if token else ""
    if not token:
        from . import vault
        if vault.telegram_locked():  # токен в закрытом хранилище: маска, иначе сохранение формы его сотрёт
            out["telegramToken"] = MASK
    out["botLimits"] = {k: list(v) for k, v in BOT_LIMITS.items()}
    return out


def load() -> dict:
    global _current, _plain
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if FILE.exists():
        raw = json.loads(FILE.read_text(encoding="utf-8"))
        _plain = "telegramToken" in raw
        _current = {**DEFAULTS, **raw}
    return get()


def _write() -> None:
    out = dict(_current)
    if not _plain:
        out.pop("telegramToken")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=2), encoding="utf-8")
    tmp.replace(FILE)


def token_plain() -> bool:
    return _plain


def token_sealed() -> None:
    """vault сохранил токен у себя — убрать его из settings.json."""
    global _plain
    _plain = False
    _write()


def put_token(token: str) -> None:
    """Токен из vault — только в память."""
    _current["telegramToken"] = str(token)


def save(patch: dict) -> dict:
    global _current, _plain
    patch = {k: v for k, v in patch.items() if k in DEFAULTS}
    if str(patch.get("telegramToken", "")).startswith(MASK):
        patch.pop("telegramToken")  # из UI вернулась маска — токен не менялся
    if "watch" in patch:
        w = patch["watch"] if isinstance(patch["watch"], list) else []
        patch["watch"] = list(dict.fromkeys(str(x).strip().upper() for x in w if isinstance(x, str) and 0 < len(x.strip()) <= 24))[:200]
    if patch.get("autoUpdate") not in (None, "on", "notify", "off"):
        patch.pop("autoUpdate")
    if patch.get("libsUpdate") not in (None, "auto", "ask", "off"):
        patch.pop("libsUpdate")
    for k, (lo, hi) in BOT_LIMITS.items():
        if k in patch and not (isinstance(patch[k], (int, float)) and not isinstance(patch[k], bool) and lo <= patch[k] <= hi):
            patch.pop(k)
    if "robotsDev" in patch:
        patch["robotsDev"] = patch["robotsDev"] is True
    if "telegramToken" in patch:
        patch["telegramToken"] = str(patch["telegramToken"] or "")
    _current = {**_current, **patch}
    if "telegramToken" in patch:
        from . import vault  # vault импортирует settings
        _plain = not vault.keep_telegram(_current["telegramToken"])
    _write()
    return get()
