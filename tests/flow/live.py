"""Живые потоки для FLOW — запускать ПОСЛЕ soak (сеть к биржам, публичные данные, без ключей и ордеров).

  record — записать стакан (глубина 50) и ленту в tests/flow/data/<venue>_<монета>.jsonl.gz (формат flowgen;
  потолок файла --mb, все записи вместе ≤ 5 МБ):
      python tests/flow/live.py record binance BTC/USDT:USDT --min 20 --mb 1.6
  bench — замер ПФ на ядре headless (отдельный процесс, свой DATA_DIR, сокет по токену ядра): база без подписок,
  затем подписки flow.sub, затем снятие; CPU % и RSS ядра раз в 10 с:
      python tests/flow/live.py bench BTC/USDT:USDT@binance ETH/USDT:USDT@bybit DOGE/USDT:USDT@okx --base 5 --min 30 --out x.json
  Критерий: CPU +≤ 10 % на подписку к базе, RSS +≤ 150 МБ, рост RSS за время подписок ≤ 5 %, после снятия — 0 сообщений.
  RSS ядра на macOS гуляет ±200 МБ и без FLOW: параллельно гонять контроль `bench none …` и сравнивать медианы.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from arbdesk import market  # noqa: E402

DATA = Path(__file__).parent / "data"


def _now() -> int:
    return int(time.time() * 1000)


async def _feed(ex, symbol: str, on_book, on_trades) -> None:
    async def books():
        async for b in ex.stream.order_book(symbol, depth=50):
            on_book([[float(p), float(q)] for p, q in b.bids[:50]], [[float(p), float(q)] for p, q in b.asks[:50]])

    async def trades():
        async for t in ex.stream.trades(symbol):
            on_trades([{"ts": int(t.timestamp or _now()), "price": float(t.price), "size": float(t.size),
                        "side": t.side or "buy", **({"id": str(t.id)} if t.id else {})}])

    await asyncio.gather(books(), trades())


class _Full(Exception):
    pass


async def record(venue: str, symbol: str, minutes: float, max_mb: float) -> None:
    ex = market._scan_client(venue, "perp")
    path = DATA / f"{venue}_{symbol.split('/')[0].lower()}.jsonl.gz"
    raw = open(path, "wb")  # сжатый размер — по файлу под gzip (у TextIOWrapper нет fileobj)
    f = gzip.open(raw, "wt")

    def put(e: dict) -> None:
        f.write(json.dumps(e, separators=(",", ":")) + "\n")
        if raw.tell() > max_mb * 1024 * 1024 * 0.95:
            raise _Full

    try:
        await asyncio.wait_for(_feed(ex, symbol, lambda b, a: put({"k": "book", "t": _now(), "bids": b, "asks": a}),
                                     lambda tr: put({"k": "trades", "t": _now(), "trades": tr})), minutes * 60)
    except (asyncio.TimeoutError, _Full):
        pass
    finally:
        f.close()
        raw.close()
        await ex.close()
    print(json.dumps({"file": str(path), "bytes": path.stat().st_size}))


def _ps(pid: int) -> dict:
    """CPU (с, всего) и RSS (МБ, текущий) чужого процесса — ядра."""
    rss, cpu = os.popen(f"ps -o rss=,time= -p {pid}").read().split()
    sec = 0.0
    for part in cpu.split(":"):
        sec = sec * 60 + float(part)
    return {"t": time.time(), "cpu": sec, "rss": int(rss) // 1024}


async def bench(specs: list[str], base_min: float, minutes: float, after_min: float, out: Path, root: Path) -> None:
    """Ядро headless (`python -m arbdesk run`, свой DATA_DIR, токен ядра в заголовке) + клиент сокета:
    база без подписок → подписки flow.sub → снятие (возврат к базе = «без подписок 0 работы»).
    `none` вместо подписок — контрольное ядро (параллельно с замером: RSS ядра на macOS гуляет ±200 МБ сам по себе)."""
    import secrets
    import socket
    import tempfile
    import urllib.request

    import websockets

    token = secrets.token_urlsafe(24)
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        port = so.getsockname()[1]
    data = tempfile.mkdtemp(prefix="flowlive-")
    env = {**os.environ, "DATA_DIR": data, "ARBDESK_TOKEN": token, "PYTHONPATH": str(root),
           "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}
    log = open(out.with_suffix(".core.log"), "w")
    core = await asyncio.create_subprocess_exec(sys.executable, "-m", "arbdesk", "run", "--http", "--no-browser",
                                                "--port", str(port), cwd=str(root), env=env, stdout=log, stderr=log)
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/health",
                                                              headers={"X-ArbDesk-Token": token}), timeout=2)
                break
            except Exception:
                await asyncio.sleep(1)
        ws = await websockets.connect(f"ws://127.0.0.1:{port}/ws", additional_headers={"X-ArbDesk-Token": token},
                                      max_size=None)
        cnt: dict[str, int] = {}
        nbytes = [0]
        errs: list = []

        async def reader():
            async for raw in ws:
                m = json.loads(raw)
                typ = m.get("type", "")
                if typ.startswith("flow."):
                    cnt[typ] = cnt.get(typ, 0) + 1
                    nbytes[0] += len(raw)
                    if typ == "flow.err":
                        errs.append(m)

        rd = asyncio.create_task(reader())
        samples: list[dict] = []

        async def phase(name: str, mins: float) -> None:
            end = time.time() + mins * 60
            while time.time() < end:
                samples.append({**_ps(core.pid), "phase": name, "flowMsgs": sum(cnt.values())})
                out.with_suffix(".samples.json").write_text(json.dumps(samples))
                await asyncio.sleep(10)

        await phase("base", base_min)
        specs = [x for x in specs if x != "none"]
        for i, spec in enumerate(specs):
            sym, _, venue = spec.partition("@")
            await ws.send(json.dumps({"type": "flow.sub", "sid": f"b{i}", "venue": venue or "binance",
                                      "kind": "perp", "symbol": sym}))
        await phase("subs", minutes)
        for i in range(len(specs)):
            await ws.send(json.dumps({"type": "flow.unsub", "sid": f"b{i}"}))
        await asyncio.sleep(5)
        msgs_at_unsub = sum(cnt.values())
        await phase("after", after_min)
        rd.cancel()
        await ws.close()
    finally:
        core.terminate()
        await core.wait()
        log.close()
        import shutil
        shutil.rmtree(data, ignore_errors=True)

    def med(rows):
        return sorted(r["rss"] for r in rows)[len(rows) // 2]

    def cpu_pct(rows):
        return 100 * (rows[-1]["cpu"] - rows[0]["cpu"]) / max(1e-9, rows[-1]["t"] - rows[0]["t"])

    base = [r for r in samples if r["phase"] == "base"]
    base = base[len(base) // 3:]  # старт ядра (каталоги рынков) — не база
    subs = [r for r in samples if r["phase"] == "subs"]
    warm = subs[len(subs) // 10:]  # первые 10 % — предыстория и прогрев
    after = [r for r in samples if r["phase"] == "after"]
    res = {"specs": specs, "minutes": minutes, "cpuBase": round(cpu_pct(base), 1), "cpuSubs": round(cpu_pct(warm), 1),
           "cpuPerSub": round((cpu_pct(warm) - cpu_pct(base)) / max(1, len(specs)), 1),
           "cpuAfter": round(cpu_pct(after), 1) if len(after) > 1 else None,
           # RSS — медианы (точечные замеры шумят): база, подписки; рост — последняя треть к первой
           "rssBase": med(base), "rssSubs": med(warm), "rssSubsMax": max(r["rss"] for r in subs),
           "rssAfter": med(after) if after else None,
           "rssGrowthPct": round(100 * (med(warm[-len(warm) // 3:]) - med(warm[:len(warm) // 3])) / max(1, med(warm[:len(warm) // 3])), 1),
           "flowMsgs": cnt, "flowMB": round(nbytes[0] / 2**20, 1), "flowErr": errs[:5],
           "msgsAfterUnsub": sum(cnt.values()) - msgs_at_unsub}
    res["ok"] = (res["cpuPerSub"] <= 10 and res["rssSubs"] - res["rssBase"] <= 150 and res["rssGrowthPct"] <= 5
                 and res["msgsAfterUnsub"] == 0)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["record", "bench"])
    ap.add_argument("venue", help="record: биржа; bench: первая подписка СИМВОЛ@биржа")
    ap.add_argument("symbols", nargs="*")
    ap.add_argument("--min", type=float, default=10)
    ap.add_argument("--base", type=float, default=5)
    ap.add_argument("--after", type=float, default=3, help="bench: минут после снятия подписок")
    ap.add_argument("--out", default="bench.json", help="bench: итог JSON (рядом .samples.json и .core.log)")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]),
                    help="bench: откуда запускать ядро (копия с правкой — сравнить вариант)")
    ap.add_argument("--mb", type=float, default=1.6, help="record: потолок файла, МБ (все записи вместе ≤ 5 МБ)")
    a = ap.parse_args()
    if a.mode == "record":
        asyncio.run(record(a.venue, a.symbols[0], a.min, a.mb))
    else:
        asyncio.run(bench([a.venue, *a.symbols], a.base, a.min, a.after, Path(a.out), Path(a.root)))
