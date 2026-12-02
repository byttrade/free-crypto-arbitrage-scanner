"""Сколько комиссий вернулось кэшбэком по своим сделкам. Ставки даёт владелец (rates.json)."""
import json
import time
from pathlib import Path

STABLE = {"USDT", "USDC", "USD", "BUSD", "FDUSD"}


def saved(fills: list[dict], rates: dict, since: float = 0.0, until: float | None = None) -> dict[str, float]:
    """fills — как в trade.py: {venue, fee, feeCur, ts(мс), px?}; rates[venue] = {rate, confirmed, ...}.
    Возвращает {venue: usdt}; биржи без confirmed:true и без ставки не участвуют."""
    out: dict[str, float] = {}
    for f in fills:
        r = rates.get(f.get("venue"))
        if not r or r.get("confirmed") is not True:
            continue
        ts = f.get("ts") or 0
        if ts < since or (until is not None and ts > until):
            continue
        fee, cur = f.get("fee") or 0.0, f.get("feeCur")
        if cur not in STABLE:  # комиссия в монете: нужен курс сделки, иначе пропуск
            fee = fee * f["px"] if f.get("px") else 0.0
        if fee > 0:
            out[f["venue"]] = out.get(f["venue"], 0.0) + fee * float(r["rate"])
    return out


RATES_FILE = Path(__file__).with_name("rates.json")
DAY_MS = 86_400_000


def load_rates(path: Path = RATES_FILE) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}  # нет файла или битый — ставок нет, окно пишет «нет данных»


def cards(trades: list[dict], rates: dict, now_ms: float) -> dict[str, dict]:
    """Для ключей (G2): {venue: {rate %, link, saved30 usdt}} — только confirmed; demo-сделки дневника не считаются."""
    fills = [{"venue": t.get("venue"), "fee": t.get("fees"), "feeCur": t.get("quote"), "ts": t.get("closedAt") or t.get("openedAt")}
             for t in trades if "demo" not in (t.get("tags") or [])]
    got = saved(fills, rates, since=now_ms - 30 * DAY_MS, until=now_ms)
    out = {}
    for v, r in rates.items():
        if not isinstance(r, dict) or r.get("confirmed") is not True or r.get("rate") is None:
            continue
        link = str(r.get("link") or "")
        out[v] = {"rate": round(float(r["rate"]) * 100, 2), "link": link if link.startswith("https://") else "",
                  "saved30": round(got.get(v, 0.0), 2)}
    return out


def snapshot() -> dict[str, dict]:
    from . import diary
    return cards(diary.trades(), load_rates(), time.time() * 1000)
