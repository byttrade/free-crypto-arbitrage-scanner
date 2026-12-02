from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import alerts, hub, jsonx, research, settings, trade, vault
from . import arb_exec, diary, integrity, pro, rebate, transfers, update

libs, webhook, taxexport = pro("libs"), pro("webhook"), pro("taxexport")  # Pro: в публичной сборке их нет
from . import __version__
from . import auth
from .guard import Gate, local_host
from .market import adapter_status, live_info
from .spreads import build_cross, build_funding

WEB = Path(__file__).resolve().parent / "web"  # собранный интерфейс (npm run build:web)



@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _updater
    hub.load()
    if vault.restore(update.take_handoff()):  # перезапуск после обновления: ключи остались открытыми
        trade.kick()
    _updater = update.Updater(settings.DATA_DIR, mode=settings.get()["autoUpdate"])
    hub.start(extra=(_update_loop,))
    yield
    await hub.stop()


app = FastAPI(title="BYTtrade Arb Terminal", lifespan=lifespan)
# CORS не нужен: UI отдаётся с того же адреса. Чужие Origin и Host — 403.
app.add_middleware(Gate)
if webhook:
    app.include_router(webhook.router)  # POST /api/hook/<id> (G5): Gate пускает без входа только этот путь; до SPA /{path:path}


class _HideLinkToken(logging.Filter):
    """Лог доступа uvicorn: одноразовая ссылка входа — без токена (args: адрес, метод, путь, HTTP, код)."""

    def filter(self, record: logging.LogRecord) -> bool:
        a = record.args
        if isinstance(a, tuple) and len(a) > 2 and isinstance(a[2], str) and "token=" in a[2]:
            record.args = (*a[:2], a[2].split("?", 1)[0] + "?token=***", *a[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(_HideLinkToken())


@app.get("/api/health")
async def health():
    return {"ok": True, "product": "BYTtrade Arb Terminal", "quotes": adapter_status(), "research": research.info(),
            "loops": {k: v for k, v in hub.loops.items()}, "live": live_info(),
            "transfers": transfers.info()}


_updater: update.Updater | None = None
_update_wake = asyncio.Event()


async def _update_loop():
    """Раз в 10 минут (или по кнопке): проверка и установка обновлений в тихом окне, затем перезапуск."""
    while True:
        try:
            await asyncio.wait_for(_update_wake.wait(), 600)
        except asyncio.TimeoutError:
            pass
        _update_wake.clear()
        _updater.mode = settings.get()["autoUpdate"] if update.can_restart() else "notify"
        if await asyncio.to_thread(_updater.run) == "restart":
            for _ in range(update.DRAIN_SEC):  # ордера в полёте дописываются до конца
                if not update.busy:
                    break
                await asyncio.sleep(1)
            update.request_restart()
            return


@app.get("/api/update")
async def get_update():
    st = _updater.status() if _updater else {}
    return {**st, "mode": settings.get()["autoUpdate"], "version": __version__, "canRestart": update.can_restart(), "updating": update.updating,
            "blocked": integrity.blocked, "wait": update.safe_window(),
            "libs": libs.versions(settings.DATA_DIR) if libs else []}  # Н-14: встроенные библиотеки и слой — как в меню окна


@app.post("/api/update")
async def post_update(req: Request):
    body = await req.json()
    if body.get("mode") in ("on", "notify", "off"):
        settings.save({"autoUpdate": body["mode"]})
    if body.get("now"):
        _updater.force = True
        _update_wake.set()
    return await get_update()


def _secure(req: Request) -> bool:
    return req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https"


def _with_cookie(req: Request, body: dict) -> JSONResponse:
    resp = JSONResponse(body)
    resp.set_cookie(auth.COOKIE, auth.make_cookie(), max_age=auth.TTL, httponly=True, samesite="strict",
                    secure=_secure(req), path="/")
    return resp


@app.get("/api/auth/status")
async def auth_status(req: Request):
    acc = auth.account()
    user = auth.session_user(req.cookies.get(auth.COOKIE))
    local = not auth.public and local_host(req.headers.get("host", ""))
    access = local and auth.access_ok(req.cookies.get(auth.ACCESS_COOKIE))
    return {"account": bool(acc), "user": user, "authed": bool(user) or (not acc and access),
            "public": auth.public, "setup": not acc and (access or auth.public), "needToken": auth.public and not acc,
            "needLink": not acc and local and not access}


@app.get("/api/auth/link")
async def auth_link(req: Request, token: str = ""):
    """Одноразовая ссылка входа → cookie доступа и сразу чистый адрес без токена."""
    resp = RedirectResponse("/", status_code=303)
    if auth.redeem_link(token):
        resp.set_cookie(auth.ACCESS_COOKIE, auth.make_access(), max_age=auth.ACCESS_TTL, httponly=True,
                        samesite="strict", secure=_secure(req), path="/")
    return resp


@app.post("/api/auth/setup")
async def auth_setup(req: Request):
    body = await req.json()
    local = local_host(req.headers.get("host", "")) and auth.access_ok(req.cookies.get(auth.ACCESS_COOKIE))
    if not auth.setup_allowed(body.get("token"), local):
        raise HTTPException(403, "учётная запись уже есть или ссылка устарела — возьмите новую в терминале сервера")
    if body.get("password") != body.get("password2"):
        raise HTTPException(400, "пароли не совпадают")
    try:
        auth.save_account(str(body.get("user") or "").strip(), str(body.get("password") or ""))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return _with_cookie(req, {"ok": True})


@app.post("/api/auth/login")
async def auth_login(req: Request):
    ip = req.client.host if req.client else "?"
    if wait := auth.throttled(ip):
        raise HTTPException(429, f"слишком много попыток, подождите {wait} с")
    body = await req.json()
    if not auth.check_password(str(body.get("user") or "").strip(), str(body.get("password") or "")):
        auth.failed(ip)
        raise HTTPException(401, "неверный логин или пароль")
    auth.succeeded(ip)
    return _with_cookie(req, {"ok": True})


@app.post("/api/auth/logout")
async def auth_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/settings")
async def get_settings():
    return settings.public()


@app.post("/api/settings")
async def post_settings(req: Request):
    patch = await req.json()
    if err := settings.bot_limit_error(patch):
        raise HTTPException(400, err)
    settings.save(patch)
    return settings.public()


@app.get("/api/keys")
async def get_keys():
    return {"rows": hub.key_rows()}


@app.get("/api/rebate")
async def get_rebate():
    return rebate.snapshot()


@app.post("/api/keys")
async def post_key(req: Request):
    try:
        row, rows = await hub.add_key(await req.json())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"row": row, "rows": rows}


@app.post("/api/keys/paper")
async def post_paper(req: Request):
    body = await req.json()
    try:
        return {"rows": hub.paper_open(body.get("venue"), body.get("balance"))}  # без Pro — ValueError → 400
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/keys/unlock")
async def unlock_keys(req: Request):
    body = await req.json()
    try:
        rows = await hub.unlock_keys(str(body.get("vaultSecret") or ""))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"rows": rows}


@app.delete("/api/keys/{key_id}")
async def delete_key(key_id: str):
    return {"rows": hub.delete_key(key_id)}


@app.post("/api/telegram/link")
async def telegram_link():
    return hub.telegram_link()


@app.post("/api/telegram/test")
async def telegram_test():
    return await hub.telegram_test()


@app.get("/api/candles")
async def candles(
    venue: str,
    symbol: str,
    kind: str = "perp",
    tf: str = "5m",
    limit: int = 160,
    since: int = 0,
    until: int = 0,
):
    try:
        rows = await hub.candles(venue, symbol, kind, tf, limit, until, since)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"candles": rows}


@app.get("/api/spreads")
async def spreads(search: str = "", kind: str = "", limit: int = 250):
    rows = build_cross()
    if kind:
        rows = [r for r in rows if r["kind"] == kind]
    if search:
        s = search.upper()
        rows = [r for r in rows if s in r["base"] or s in r["quote"]]
    return {"rows": rows[: min(limit, 1000)], "total": len(rows)}


@app.get("/api/coin")
async def coin(base: str, quote: str = "USDT", kind: str = "perp"):
    if kind not in ("perp", "spot"):
        raise HTTPException(400, "bad kind")
    return {"rows": hub.coin(base, quote, kind), "maxAgeSec": settings.get()["maxQuoteAgeSec"]}


@app.get("/api/funding")
async def funding():
    return {"rows": build_funding()[:300]}


@app.get("/api/pairs")
async def pairs():
    return {"rows": research.rows(), "research": research.info()}


@app.get("/api/pairs/{pid}")
async def pair_one(pid: str, until: int = 0):
    return await research.history(pid, until or None)


@app.get("/api/journal")
async def get_journal():
    return {"rows": arb_exec.public_rows()}


def _diary_filter(req: Request) -> dict:
    return diary.parse_filter(dict(req.query_params))


@app.get("/api/diary")
async def get_diary(req: Request):
    return diary.view(_diary_filter(req))


@app.post("/api/diary")
async def save_trade(req: Request):
    try:
        return {"trade": diary.upsert(await req.json())}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/diary/{tid}")
async def delete_trade(tid: str):
    return {"ok": diary.delete(tid)}


@app.post("/api/diary/import")
async def import_trades(req: Request):
    body = await req.body()
    if len(body) > 5_000_000:
        raise HTTPException(413, "файл больше 5 МБ")
    return diary.import_csv(body.decode("utf-8", errors="replace"))


@app.get("/api/diary/export.csv")
async def export_trades(req: Request):
    rows = diary.select(diary.all_trades(), _diary_filter(req))
    rows.sort(key=lambda t: t["openedAt"])
    return Response(diary.export_csv(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="arbdesk-trades.csv"'})


async def export_koinly(req: Request):
    rows = diary.select(diary.all_trades(), _diary_filter(req))
    return Response(taxexport.koinly_csv(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="arbdesk-koinly.csv"'})


def export_ndfl(req: Request):  # не async: курсы ЦБ запрашиваются синхронно, FastAPI унесёт в поток
    rows = diary.select(diary.all_trades(), _diary_filter(req))
    rate = taxexport.cbr_rate if req.query_params.get("rub") == "1" else None
    return Response(taxexport.ndfl_csv(rows, rate, usdt_usd=req.query_params.get("usdt_usd") == "1",
                                      fees_apart=req.query_params.get("fees_apart") != "0"),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="arbdesk-3ndfl.csv"'})


if taxexport:  # Koinly и 3-НДФЛ — Pro
    app.get("/api/diary/koinly.csv")(export_koinly)
    app.get("/api/diary/ndfl.csv")(export_ndfl)


@app.get("/api/alerts")
async def get_alerts():
    return {"rows": alerts.log()}


@app.get("/api/status")
async def get_status():
    return {"adapters": adapter_status(), "research": research.info()}


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()

    async def send(obj: dict) -> None:
        await socket.send_text(jsonx.dumps(obj))

    client = hub.subscribe(send)
    try:
        for msg in hub.snapshot():
            await send(msg)
        while True:
            await hub.command(client, json.loads(await socket.receive_text()))
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(client)


if WEB.exists():
    assets = WEB / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    @app.get("/{path:path}")
    async def spa(path: str):
        if path.startswith("api") or path == "ws":
            return JSONResponse({"error": "not found"}, status_code=404)
        file = (WEB / path).resolve()
        if file.is_relative_to(WEB.resolve()) and file.is_file():  # F-01: только файлы собранного веба — не //etc/hosts и не ../DATA_DIR
            return FileResponse(file)
        return FileResponse(WEB / "index.html")
