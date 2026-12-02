from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import uuid
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes

from bytx import create_exchange

from . import settings
from .market import proxy_for
from .settings import DATA_DIR

FILE = DATA_DIR / "vault.json"
STABLES = ("USDT", "USDC", "USD", "BUSD", "VST")  # VST — виртуальные USDT демо-счёта BingX
# S2: PBKDF2-SHA256 по OWASP 2023; vault.json без поля "iter" — прежние 120k, пересохраняется при открытии
ITER = 600_000
LEGACY_ITER = 120_000

_rows: list[dict] = []
_salt: bytes = b""
_iter: int = ITER
_tg: str = ""  # S2: токен Telegram, зашифрован ключом хранилища
_k: bytes | None = None  # ключ шифрования после открытия хранилища (сам секрет не храним)
_open: dict[str, dict] = {}
_usdt: dict[str, float] = {}
_withdraw: dict[str, bool | None] = {}  # S5: право вывода по ответу биржи; None — биржа не сказала


def _path() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return FILE


def load() -> None:
    global _rows, _salt, _iter, _tg
    path = _path()
    if not path.exists():
        _rows, _salt, _iter, _tg = [], os.urandom(16), ITER, ""
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    _salt = base64.b64decode(raw.get("salt") or "")
    if len(_salt) < 16:
        _salt = os.urandom(16)
    _rows = list(raw.get("keys") or [])
    _iter = int(raw.get("iter") or LEGACY_ITER)
    _tg = str(raw.get("telegram") or "")


def _save() -> None:
    data = {"salt": base64.b64encode(_salt).decode(), "iter": _iter, "keys": _rows}
    if _tg:
        data["telegram"] = _tg
    path = _path()
    tmp = path.with_suffix(".tmp")  # пересохранение всех записей (миграция) не должно оставить полфайла
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def _derive(secret: str) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=_salt, iterations=_iter)
    return kdf.derive(secret.encode())


def _seal(key: bytes, payload: dict) -> str:
    nonce = os.urandom(12)
    blob = AESGCM(key).encrypt(nonce, json.dumps(payload).encode(), None)
    return base64.b64encode(nonce + blob).decode()


def _open_blob(key: bytes, packed: str) -> dict:
    raw = base64.b64decode(packed)
    plain = AESGCM(key).decrypt(raw[:12], raw[12:], None)
    return json.loads(plain.decode())


def _take_secret(secret: str) -> dict[str, dict]:
    """Секрет хранилища → открытые записи (неверный — исключение). Старый vault (120k) пересохраняется на ITER."""
    global _k, _salt, _iter, _tg
    key = _derive(secret)
    opened = {row["id"]: _open_blob(key, row["blob"]) for row in _rows}
    token = _open_blob(key, _tg)["token"] if _tg else None
    if _iter != ITER:
        _salt, _iter = os.urandom(16), ITER
        key = _derive(secret)
        for row in _rows:
            row["blob"] = _seal(key, opened[row["id"]])
        if token is not None:
            _tg = _seal(key, {"token": token})
        _save()
    _k = key
    return opened


def _sig(creds: dict, row_id: str, venue: str, demo: bool) -> str:
    """S1 (R6): флаг demo/live подписан секретом API-ключа — он есть только в памяти ядра после открытия хранилища.
    Правка "demo" в vault.json без пароля хранилища подпись не проходит."""
    return hmac.new(str(creds["secret"]).encode(), f"{row_id}|{venue}|{int(bool(demo))}".encode(),
                    hashlib.sha256).hexdigest()


def _signed(row: dict) -> bool | None:
    """Подписанный флаг demo; None — подписи нет или она не сходится (ключ закрыт, старая запись, правка файла)."""
    creds, sig = _open.get(row["id"]), str(row.get("demo_sig") or "")
    if not creds or not sig:
        return None
    for flag in (True, False):
        if hmac.compare_digest(sig, _sig(creds, row["id"], row["venue"], flag)):
            return flag
    return None


def _demo(row: dict) -> tuple[bool, bool]:
    """(demo, verified): подписанный флаг сильнее записанного в файле."""
    signed = _signed(row)
    return (bool(row.get("demo")), False) if signed is None else (signed, True)


def _sync_telegram() -> None:
    """S2: хранилище открыто — токен из settings.json (старая версия или задан при закрытом хранилище) переносится
    в vault.json, иначе токен из vault.json — в память настроек."""
    if settings.token_plain():
        keep_telegram(settings.get()["telegramToken"])
    elif _tg and _k is not None:
        settings.put_token(_open_blob(_k, _tg)["token"])


def telegram_locked() -> bool:
    return bool(_tg) and _k is None


def keep_telegram(token: str) -> bool:
    """Сохранить токен Telegram в хранилище. False — хранилище не открыто (токен остаётся в settings.json)."""
    global _tg
    if _k is None:
        return False
    _tg = _seal(_k, {"token": token}) if token else ""
    _save()
    settings.token_sealed()
    return True


def auth(venue: str, creds: dict, market: str = "swap") -> dict:
    """Ключ → параметры create_exchange. Hyperliquid подписывает кошельком: «ключ» — адрес, «секрет» — приватный ключ.
    Свой ключ спота (spotApiKey/spotSecret) — для спота, если задан: demo-спот Binance — отдельный стенд со своим ключом."""
    if venue == "hyperliquid":
        return {"wallet_address": creds["apiKey"], "private_key": creds["secret"]}
    if market == "spot" and creds.get("spotApiKey"):
        return {"api_key": creds["spotApiKey"], "secret": creds["spotSecret"], "password": creds.get("password") or None}
    return {"api_key": creds["apiKey"], "secret": creds["secret"], "password": creds.get("password") or None}


def opened() -> list[dict]:
    """Открытые ключи. Нужны торговому сокету, в браузер не отдаются."""
    out = []
    for row in _rows:
        creds = _open.get(row["id"])
        if not creds:
            continue
        demo, verified = _demo(row)
        out.append({
            "id": row["id"],
            "venue": row["venue"],
            "demo": demo,
            "verified": verified,  # S1: False — флаг не подтверждён, ядро считает ключ live (Python-роботы не стартуют)
            "apiKey": creds["apiKey"],
            "secret": creds["secret"],
            "password": creds.get("password") or "",
            "spotApiKey": creds.get("spotApiKey") or "",
            "spotSecret": creds.get("spotSecret") or "",
        })
    return out


def public() -> list[dict]:
    out = []
    for row in _rows:
        demo, verified = _demo(row)
        out.append({
            "id": row["id"],
            "venue": row["venue"],
            "demo": demo,
            "verified": verified,
            "withdraw": _withdraw.get(row["id"]),
            "locked": row["id"] not in _open,
            "spotKey": bool((_open.get(row["id"]) or {}).get("spotApiKey")),
            "usdt": _usdt.get(row["id"]),
        })
    return out


def add(venue: str, api_key: str, api_secret: str, password: str, vault_secret: str, demo: bool,
        spot_api_key: str = "", spot_secret: str = "") -> dict:
    if not vault_secret or not api_key or not api_secret:
        raise ValueError("нужны ключ, секрет биржи и секрет шифрования")
    if bool(spot_api_key) != bool(spot_secret):
        raise ValueError("для ключа спота нужны и ключ, и секрет")
    global _k, _iter
    if _rows or _tg:
        try:
            _open.update(_take_secret(vault_secret))
        except Exception as exc:
            raise ValueError("секрет не подходит к уже сохранённым ключам") from exc
    else:
        _iter = ITER
        _k = _derive(vault_secret)
    row = {
        "id": uuid.uuid4().hex[:12],
        "venue": venue,
        "demo": bool(demo),
    }
    creds = {"apiKey": api_key, "secret": api_secret, "password": password or ""}
    if spot_api_key:
        creds |= {"spotApiKey": spot_api_key, "spotSecret": spot_secret}
    row["blob"] = _seal(_k, creds)  # demo_sig — после сверки с биржей (refresh)
    _rows.append(row)
    _save()
    _open[row["id"]] = creds
    _sync_telegram()
    return {"id": row["id"], "venue": venue, "demo": bool(demo), "verified": False, "withdraw": None, "locked": False,
            "spotKey": bool(spot_api_key), "usdt": None}


def remove(key_id: str) -> None:
    global _rows
    _rows = [r for r in _rows if r["id"] != key_id]
    _open.pop(key_id, None)
    _usdt.pop(key_id, None)
    _withdraw.pop(key_id, None)
    _save()


def handoff() -> dict:
    """Открытые ключи для нового процесса после самообновления (передаются через pipe, не через диск)."""
    return {"open": _open, "key": base64.b64encode(_k).decode() if _k else ""}


def restore(data: dict) -> bool:
    """Принять ключи от прежнего процесса; только для записей, которые есть в vault.json."""
    global _k
    known = {r["id"] for r in _rows}
    got = {k: v for k, v in (data.get("open") or {}).items() if k in known and isinstance(v, dict)}
    _open.update(got)
    blob = next((r.get("blob") for r in _rows if r.get("blob")), None) or _tg
    if data.get("key") and blob:
        try:
            key = base64.b64decode(data["key"])
            _open_blob(key, blob)  # чужой или устаревший ключ не принимаем
            _k = key
            _sync_telegram()
        except Exception:
            pass
    return bool(got)


def unlock(secret: str) -> None:
    opened = _take_secret(secret)
    _open.clear()
    _open.update(opened)
    _sync_telegram()


async def refresh() -> list[dict]:
    signed: dict[str, bool] = {}

    async def one(row: dict, creds: dict) -> None:
        demo, verified = _demo(row)
        ex = create_exchange(
            row["venue"],
            **auth(row["venue"], creds),
            demo=demo,
            proxy=proxy_for(row["venue"]),
            timeout=20,  # первый запрос тянет список рынков: Gate testnet, Binance demo — 10–20 с
            retries=0,
        )
        try:
            bal = await ex.balance()
            free = 0.0
            for code in STABLES:
                item = bal.items.get(code)
                if item:
                    free += float(item.free or 0)
            _usdt[row["id"]] = round(free, 2)
        except Exception:
            _usdt[row["id"]] = None
            await ex.close()
            return
        try:
            if not verified and creds.get("secret"):  # S1: ключ ответил на хосте своего флага (demo — на demo-хосте bytx)
                row["demo_sig"] = _sig(creds, row["id"], row["venue"], demo)
                signed[row["id"]] = demo
            try:  # S5: права ключа — где биржа их отдаёт
                _withdraw[row["id"]] = (await ex.check_key(withdraw="allow")).can_withdraw
            except Exception:
                _withdraw[row["id"]] = None
        finally:
            await ex.close()
    # параллельно: по очереди 6 ключей ждали до 20 с каждый
    await asyncio.gather(*(one(row, _open[row["id"]]) for row in _rows if _open.get(row["id"])))
    if signed:
        _save()
        from . import trade  # сессии подняты до сверки: снять с них режим «не проверен»
        for key_id, demo in signed.items():
            trade.set_demo(key_id, demo)
    return public()
