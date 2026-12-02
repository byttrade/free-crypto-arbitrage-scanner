"""JSON пакетов ядра (окно, браузер): orjson, если стоит, иначе json — результат тот же JSON.

Отличие orjson: NaN/±Inf пишет null (json писал NaN — браузер такой пакет не разбирал вовсе). Что orjson не умеет
(целые больше 64 бит и т.п.) — запасной путь json.
"""
from __future__ import annotations

import json

try:
    import orjson
except ImportError:  # нет колеса под платформу — json
    orjson = None

_OPT = orjson.OPT_NON_STR_KEYS if orjson else 0  # json пишет ключи-числа строками — так же


def dumps_bytes(obj) -> bytes:
    if orjson:
        try:
            return orjson.dumps(obj, default=float, option=_OPT)
        except TypeError:
            pass
    return json.dumps(obj, default=float, ensure_ascii=False).encode("utf-8")


def dumps(obj) -> str:
    return dumps_bytes(obj).decode("utf-8")


def dumps_line(obj) -> bytes:
    return dumps_bytes(obj) + b"\n"


def loads(data):
    if orjson:
        try:
            return orjson.loads(data)
        except ValueError:  # NaN от старого ядра и т.п. — json разберёт
            pass
    return json.loads(data)
