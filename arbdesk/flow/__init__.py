"""FLOW — ядро формы «Скальпинг»: кластеры, профиль, плотности, лента с фильтрами, «спидометр». Контракт docs/contracts/scalp.md."""
from __future__ import annotations

from . import cfg as _settings
from .sub import active, drop, handle, info, on_book, on_trades, wanted

__all__ = ["active", "drop", "handle", "info", "on_book", "on_trades", "settings", "wanted"]


async def settings(client, msg: dict, clients=()) -> None:
    """scalp.settings.get / scalp.settings.set: ответ клиенту; после успешного set — всем клиентам (`clients`)."""
    if msg.get("type") == "scalp.settings.set":
        reply = {"type": "scalp.settings", **_settings.set_(msg.get("patch") or {})}
    else:
        reply = {"type": "scalp.settings", "ok": True, "settings": _settings.get()}
    targets = list(clients) if reply["ok"] and msg.get("type") == "scalp.settings.set" and clients else [client]
    if client not in targets:
        targets.append(client)
    for c in targets:
        try:
            await c.send(reply)
        except Exception:
            pass
