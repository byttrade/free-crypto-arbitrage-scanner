// Форма «Скальпинг» в вебе (C5, часть C7): своё окно браузера /scalp?venue&symbol&kind[&key].
// Данные — подписка flow.sub ядра (docs/contracts/scalp.md), свой веб-сокет страницы; рисование — canvas по кадру.
// Ордера — существующие place / cancel / cancel_all / close / amend с ключом формы, подтверждения — как «Торговля».
import { useEffect, useMemo, useRef, useState, type MouseEvent, type WheelEvent } from "react";
import { ConfirmHost, ask, head as cardHead, orderCard } from "../Confirm";
import { decimals, recenter, rungAct, wheelRows } from "../ladder";
import { pickKey } from "../mine";
import { bigUsd, parseVols, quickGate, setBig } from "../preview";
import { cssVar, sideColor, useTheme } from "../theme";
import type { KeyRow } from "../Keys";
import type { LiveOrder, LivePos } from "../types";
import { VENUE_LABEL, type VenueId } from "../types";
import { useI18n } from "../i18n";
import { drawClusters, drawLadder, drawProfile, drawTape, fit, ladderCols, type Pal, type View } from "./draw";
import { apply, best, empty, fade, type FlowState, type Speed } from "./flow";
import { CMDS, RESERVED, SOUNDS, cmdOf, keyName, ladderMouse, soundGate, type ScalpSettings, type SoundId } from "./keys";
import { COL_HEAD, ROWT, ROW_H, layout, rowAt, rowIdx } from "./layout";
import { scalpParams, type ScalpTarget } from "./open";
import { useSc, type ScText } from "./text";
import { TipHost } from "../Tip";
import "./scalp.css";

type Form = { tf: string; rowTicks: number; win: string; side: "all" | "buy" | "sell"; minUsdt: number; mergeMs: number };
const FORM0: Form = { tf: "1m", rowTicks: 1, win: "4h", side: "all", minUsdt: 0, mergeMs: 0 };
const TFS = ["15s", "30s", "1m", "5m", "15m", "1h"];
const WINS = ["30m", "1h", "4h", "1d", "day"];
const MERGE = [0, 10, 50, 100, 250, 500, 1000];
const KEEP = 60;
const FORM_KEY = "arb.scalp.form";

const load = (): Form => {
  try { return { ...FORM0, ...JSON.parse(localStorage.getItem(FORM_KEY) || "{}") }; } catch { return FORM0; }
};
const muted = () => { try { return localStorage.getItem("arb.sound") === "0"; } catch { return false; } }; // общий выключатель главного окна

// --- звук: синтез тона (§7.3), один AudioContext на страницу ---
let audio: AudioContext | null = null;
function tone(hz: number, ms: number, vol: number) {
  try {
    audio ??= new AudioContext();
    const osc = audio.createOscillator(), gain = audio.createGain(), t0 = audio.currentTime;
    osc.frequency.value = hz;
    gain.gain.setValueAtTime(Math.max(0.0001, vol * 0.2), t0);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + ms / 1000);
    osc.connect(gain).connect(audio.destination);
    osc.start();
    osc.stop(t0 + ms / 1000 + 0.02);
  } catch { /* звук недоступен */ }
}

const replaceSlice = <R extends { keyId: string; kind: string }>(prev: R[], keyId: string, kind: string, rows: R[]) =>
  [...prev.filter((r) => r.keyId !== keyId || r.kind !== kind), ...rows];

/** Кадр — замер для ПФ: window.__scalpPerf(n) — n полных кадров (все 4 панели) и { n, p50, p95, max } мс по последним кадрам. */
const frames: number[] = [];
let fullFrame: (() => void) | null = null;
let probe: (() => object) | null = null; // лучшие цены и последняя сделка — сверка с ядром при замере
(window as unknown as { __scalpPerf: (n?: number) => object }).__scalpPerf = (n = 0) => {
  for (let k = 0; k < n; k++) fullFrame?.();
  const a = [...frames].sort((x, y) => x - y), q = (k: number) => +(a[Math.min(a.length - 1, Math.floor(a.length * k))] ?? 0).toFixed(2);
  return { n: a.length, p50: q(0.5), p95: q(0.95), max: q(1), ...probe?.() };
};

export function ScalpPage() {
  const target = useMemo(scalpParams, []);
  const { tx } = useSc();
  if (!target) return <div className="sc-empty">/scalp?venue=binance&symbol=BTC/USDT:USDT</div>;
  return <Scalp target={target} tx={tx} />;
}

function Scalp({ target, tx }: { target: ScalpTarget; tx: ScText }) {
  const { t, lang } = useI18n();
  const theme = useTheme();
  const kind = target.kind || "perp";
  const where = { venue: target.venue, symbol: target.symbol, kind };
  const [form, setFormState] = useState<Form>(load);
  const setForm = (p: Partial<Form>) => setFormState((f) => {
    const n = { ...f, ...p };
    try { localStorage.setItem(FORM_KEY, JSON.stringify(n)); } catch { /* на сеанс */ }
    return n;
  });
  const sid = useMemo(() => `w${Math.random().toString(36).slice(2, 8)}-${target.symbol}`.slice(0, 40), [target.symbol]);
  const st = useRef<FlowState>(empty(KEEP));
  const [size, setSize] = useState({ w: window.innerWidth, h: window.innerHeight });
  const L = layout(size.w, size.h);
  const [speed, setSpeed] = useState<Speed | null>(null);
  const [err, setErr] = useState<{ code: string; text: string } | null>(null);
  const [notice, setNotice] = useState("");
  const [ok, setOk] = useState(false);
  const [settings, setSettings] = useState<ScalpSettings | null>(null);
  const [setErrText, setSetErrText] = useState("");
  const [showSet, setShowSet] = useState(false);
  const [keys, setKeys] = useState<KeyRow[]>([]);
  const [keyId, setKeyId] = useState(target.keyId || "");
  const [orders, setOrders] = useState<LiveOrder[]>([]);
  const [positions, setPositions] = useState<LivePos[]>([]);
  const [hedge, setHedge] = useState<boolean | null>(null);
  const [stopCap, setStopCap] = useState<{ how: string; triggers?: string[] } | null>(null); // стоп-вход: умеет ли биржа
  const [menu, setMenu] = useState<{ x: number; y: number; price: number; side: "bid" | "ask"; mine: LiveOrder[] } | null>(null);
  const [vol, setVol] = useState(0);
  const [sel, setSel] = useState(""); // выбранный свой ордер для переноса ↑/↓
  const [oneClick, setOneClick] = useState(() => sessionStorage.getItem("arb.scalp.oneclick") === "1");
  const [rule, setRule] = useState<FlowState["rule"]>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const placedAt = useRef(0);
  const lastSound = useRef(new Map<string, number>());
  const view = useRef({ center: null as number | null, manual: false, wheel: 0 });
  const dirty = useRef(new Set<string>(["all"]));
  const raf = useRef(0);
  const cv = { clusters: useRef<HTMLCanvasElement>(null), profile: useRef<HTMLCanvasElement>(null),
    ladder: useRef<HTMLCanvasElement>(null), tape: useRef<HTMLCanvasElement>(null) };

  const key = pickKey(keys, target.venue, keyId) as KeyRow | undefined;
  const at = (x: { keyId: string; venue: string; symbol: string; kind: string }) => !!key && x.keyId === key.id && x.venue === target.venue && x.symbol === target.symbol && x.kind === kind;
  const myOrders = orders.filter(at);
  const myPos = positions.filter((p) => at(p) && p.size > 0);
  const onePos = myPos.length === 1 ? myPos[0] : undefined;
  const notional = settings?.volumes[vol] ?? 0;

  const play = (id: SoundId) => {
    const s = settings?.sounds[id];
    if (!s?.on || muted() || !soundGate(lastSound.current, id, performance.now())) return;
    tone(s.hz, s.ms, s.vol);
  };
  const live = useRef({ play, key, myOrders, sel });
  live.current = { play, key, myOrders, sel };

  const send = (m: object) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== 1) { setNotice(tx("wsDown")); return false; }
    ws.send(JSON.stringify(m));
    return true;
  };
  const subMsg = () => ({ type: "flow.sub", sid, venue: target.venue, kind, symbol: target.symbol, demo: false, keyId: "", // данные — публичные с основной биржи; demo-ключ только для ордеров
    depth: 50, tfCluster: form.tf, rowTicks: form.rowTicks, keepCols: KEEP, profile: { win: form.win },
    tape: { minUsdt: form.minUsdt, side: form.side, mergeMs: form.mergeMs } });
  const subRef = useRef(subMsg);
  subRef.current = subMsg;

  const mark = (...what: string[]) => {
    what.forEach((w) => dirty.current.add(w));
    if (!raf.current) raf.current = requestAnimationFrame(frame);
  };

  // --- сокет страницы ---
  useEffect(() => {
    let ws: WebSocket | null = null, stop = false, retry = 0;
    const open = () => {
      if (stop) return;
      ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
      wsRef.current = ws;
      ws.onopen = () => {
        setOk(true);
        st.current = empty(KEEP);
        ws!.send(JSON.stringify(subRef.current()));
        ws!.send(JSON.stringify({ type: "scalp.settings.get" }));
      };
      ws.onclose = (ev) => {
        if (ev.code === 4401) return location.reload();
        setOk(false);
        if (!stop) retry = window.setTimeout(open, 1000);
      };
      ws.onmessage = (ev) => onMsg(JSON.parse(String(ev.data)));
    };
    open();
    void fetch("/api/keys").then((r) => r.json()).then((rows) => setKeys(rows.rows || [])).catch(() => {});
    return () => { stop = true; window.clearTimeout(retry); ws?.close(); wsRef.current = null; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // параметры формы или ключ сменились — та же подписка sid с новыми параметрами (ядро шлёт полные снимки)
  const subSig = JSON.stringify(subMsg());
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    st.current = empty(KEEP);
    view.current.center = null;
    if (wsRef.current?.readyState === 1) wsRef.current.send(subSig); // сокет ещё не открыт — подписку пошлёт onopen
    mark("all");
  }, [subSig]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (key) send({ type: "account", what: "lever", keyId: key.id, venue: target.venue, kind, symbol: target.symbol });
  }, [key?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  function onMsg(m: any) {
    const L = live.current;
    if (typeof m.type === "string" && m.type.startsWith("flow.")) {
      if (m.sid !== sid) return;
      const { gap, events } = apply(st.current, m);
      if (gap) send({ type: "flow.resync", sid });
      events.forEach((e) => L.play(e));
      const d = st.current.dirty;
      if (d.has("speed")) setSpeed(st.current.speed);
      if (d.has("err")) setErr(st.current.err);
      if (d.has("dens") && m.full) setRule(st.current.rule);
      if (d.has("book") || d.has("dens")) mark("ladder");
      if (d.has("book") && !view.current.manual) mark("clusters", "profile"); // центр мог сдвинуться
      if (d.has("clusters")) mark("clusters");
      if (d.has("profile")) mark("profile");
      if (d.has("tape")) mark("tape");
      d.clear();
      return;
    }
    switch (m.type) {
      case "hello": setBig(m.big); break;
      case "scalp.settings":
        if (m.ok) { setSettings(m.settings); setSetErrText(""); }
        else setSetErrText(m.err === "busy" ? tx("busy", { key: m.key, with: tx(`c_${m.with}` as never) || m.with })
          : m.err === "reserved" ? tx("reserved", { key: m.key }) : tx("badKey", { key: m.key ?? "" }));
        break;
      case "orders": if (m.keyId && m.kind) setOrders((p) => replaceSlice(p, m.keyId, m.kind, m.rows || [])); mark("ladder"); break;
      case "positions": if (m.keyId && m.kind) setPositions((p) => replaceSlice(p, m.keyId, m.kind, m.rows || [])); mark("ladder"); break;
      case "fill": if (L.key && m.keyId === L.key.id) L.play("fill"); break;
      case "alert": L.play("alert"); break;
      case "order_ack":
        if (m.text) setNotice(m.text);
        if (m.ok && performance.now() - placedAt.current < 5000) { placedAt.current = 0; L.play("placed"); }
        break;
      case "account":
        if (m.what === "lever" && m.symbol === target.symbol) { setHedge(m.spec?.hedge ?? null); setStopCap(m.spec?.cond?.stop_entry ?? null); }
        break;
    }
  }

  // --- рисование ---
  const pal = useMemo<Pal>(() => {
    const dens = cssVar("--warn") || "#f5a524";
    const rgb = (c: string, a: number) => {
      const h = c.replace("#", "");
      const f = h.length === 3 ? h.split("").map((x) => x + x).join("") : h;
      return `rgba(${parseInt(f.slice(0, 2), 16)},${parseInt(f.slice(2, 4), 16)},${parseInt(f.slice(4, 6), 16)},${a})`;
    };
    return { bg: cssVar("--surface"), line: cssVar("--line"), text: cssVar("--text"), muted: cssVar("--muted"), bid: sideColor(true),
      ask: sideColor(false), bidA: (a) => sideColor(true, a), askA: (a) => sideColor(false, a), dens, densA: (a) => rgb(dens, a),
      own: cssVar("--accent"), font: cssVar("--sans"), mono: cssVar("--mono") || "monospace" };
  }, [theme]);
  const drawRef = useRef<() => void>(() => {});
  drawRef.current = () => {
    const s = st.current, d = dirty.current;
    const t0 = performance.now();
    const all = d.has("all");
    const row = s.row || (s.tick ? s.tick * form.rowTicks : null);
    const { bid, ask: askP } = best(s);
    let moved = false;
    if (row && !view.current.manual) {
      const c = recenter(view.current.center, L.rows, bid != null ? rowIdx(bid, row) : null, askP != null ? rowIdx(askP, row) : null);
      moved = c !== view.current.center;
      view.current.center = c;
    }
    const v: View = { center: view.current.center ?? 0, rows: L.rows, row: row || 0, lang };
    const gone = fade(s);
    const ownRows = live.current.myOrders.filter((o) => o.price).map((o) => ({ price: o.price!, side: o.side, size: o.size }));
    const pos = onePos?.entry ? { entry: onePos.entry, side: onePos.side || "" } : null;
    const go = (k: keyof typeof cv, need: boolean, fn: (g: CanvasRenderingContext2D, w: number, h: number) => void) => {
      const c = cv[k].current, r = L[k];
      if (!c || !(need || all || moved)) return;
      fn(fit(c, r.w, r.h), r.w, r.h);
    };
    go("clusters", d.has("clusters"), (g, w, h) => drawClusters(g, w, h, s, v, pal, L.cols));
    go("profile", d.has("profile"), (g, w, h) => drawProfile(g, w, h, s, v, pal, tx));
    go("ladder", d.has("ladder") || gone || s.gone.length > 0, (g, w, h) => drawLadder(g, w, h, s, v, pal, ownRows, pos, tx, Date.now()));
    go("tape", d.has("tape"), (g, w, h) => drawTape(g, w, h, s, pal, tx, row || 0, lang));
    d.clear();
    frames.push(performance.now() - t0);
    if (frames.length > 600) frames.splice(0, frames.length - 600);
    if (s.gone.length) mark("ladder"); // плотность гаснет — ещё кадр
  };
  fullFrame = () => { dirty.current.add("all"); drawRef.current(); };
  probe = () => ({ ...best(st.current), last: st.current.tape.at(-1)?.p ?? null, seq: st.current.seq });
  function frame() {
    raf.current = 0;
    drawRef.current();
  }
  useEffect(() => mark("all"), [theme, lang, size.w, size.h, orders, positions]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const on = () => setSize({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  useEffect(() => {
    document.title = `${target.symbol.split(":")[0]} · ${tx("title")}`;
  }, [target.symbol, tx]);

  // --- ордера ---
  const rowPx = (i: number) => {
    const row = st.current.row || (st.current.tick || 0) * form.rowTicks;
    return Number((i * row).toFixed(decimals(row)));
  };
  const place = async (side: "buy" | "sell", price: number | null, once: boolean) => {
    if (!key) return setNotice(tx("noKey"));
    if (!(notional > 0)) return;
    const big = bigUsd(notional);
    const card = orderCard(t, side, where, key.demo, price ? String(price) : null, `${notional} USDT`, [], big ? t("opBigAsk") : "");
    // крупный или клавиша без «1 клика» — карточка всегда; LIVE — карточка с полосой LIVE; demo и «1 клик» — сразу
    if (quickGate(big, once, key.demo, oneClick) !== "go" && !await ask(card)) return;
    placedAt.current = performance.now();
    send({ type: "place", keyId: key.id, confirmLive: !key.demo, venue: target.venue, kind, symbol: target.symbol, side,
      orderType: price ? "limit" : "market", notional, ...(price ? { price } : {}) });
  };
  const cancel = (o: LiveOrder) => send({ type: "cancel", keyId: o.keyId, venue: o.venue, kind: o.kind, symbol: o.symbol, orderId: o.id });
  const close = async (frac: number) => {
    if (myPos.length > 1) return setNotice(tx("two"));
    const p = onePos;
    if (!p) return setNotice(tx("noPos"));
    const yes = oneClick || await ask({ tone: "close", live: !p.demo, title: `${t("tClose")} ${frac * 100} % ${p.symbol.split("/")[0]}`,
      yes: `${t("tClose")} ${frac * 100} %`, rows: [...cardHead(t, p.venue, p.demo), [t("tcKind"), `${t("tMarket")} · reduce-only`],
        [t("tAmount"), String(+(p.size * frac).toPrecision(8))]] });
    if (yes) send({ type: "close", keyId: p.keyId, confirmLive: !p.demo, fraction: frac, venue: p.venue, kind: p.kind, symbol: p.symbol, side: p.side });
  };
  const reverse = async () => {
    const p = onePos;
    if (!p || kind !== "perp" || hedge !== false || !key) return setNotice(tx("reverseNo"));
    const side = p.side === "long" ? "sell" : "buy";
    // переворот — карточка всегда (опасно, §10 п.3)
    if (!await ask(orderCard(t, side, where, key.demo, null, `${2 * p.size} ${target.symbol.split("/")[0]}`))) return;
    send({ type: "place", keyId: key.id, confirmLive: !key.demo, venue: target.venue, kind, symbol: target.symbol, side, orderType: "market", size: 2 * p.size });
  };
  const move = (dir: 1 | -1) => {
    const o = myOrders.find((x) => x.id === sel) || (myOrders.length === 1 ? myOrders[0] : undefined);
    const tick = st.current.tick;
    if (!o?.price || !tick) return;
    const px = Number((o.price + dir * tick).toFixed(decimals(tick)));
    send({ type: "amend", keyId: o.keyId, confirmLive: !o.demo, venue: o.venue, kind: o.kind, symbol: o.symbol, orderId: o.id, side: o.side, price: px });
  };
  const scroll = (n: number) => {
    if (view.current.center == null) return;
    view.current.center += n;
    view.current.manual = true;
    mark("all");
  };
  const centerNow = () => { view.current.manual = false; view.current.center = null; mark("all"); };

  // --- клавиши: только в фокусе формы (страница своя), кроме полей ввода и открытой карточки ---
  const hot = useRef<(cmd: string) => void>(() => {});
  hot.current = (cmd) => {
    const { bid, ask: a } = best(st.current);
    const once = !oneClick;
    switch (cmd) {
      case "buyMarket": return void place("buy", null, once);
      case "sellMarket": return void place("sell", null, once);
      case "buyLimit": return void (bid && place("buy", bid, once));
      case "sellLimit": return void (a && place("sell", a, once));
      case "closePos": return void close(1);
      case "closeHalf": return void close(0.5);
      case "cancelAll": return void (key && send({ type: "cancel_all", keyId: key.id, venue: target.venue, kind, symbol: target.symbol, own: true }));
      case "cancelBuys": return myOrders.filter((o) => o.side === "buy").forEach(cancel);
      case "cancelSells": return myOrders.filter((o) => o.side === "sell").forEach(cancel);
      case "reverse": return void reverse();
      case "center": return centerNow();
      case "rowsUp": return scroll(2);
      case "rowsDown": return scroll(-2);
      case "moveUp": return move(1);
      case "moveDown": return move(-1);
    }
    const v = /^vol([1-5])$/.exec(cmd);
    if (v) setVol(Number(v[1]) - 1);
  };
  const capture = useRef(false); // идёт назначение клавиши в настройках — команды не срабатывают
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (capture.current || e.repeat) return;
      if (document.querySelector(".ask-card")) return;
      if (e.target instanceof Element && e.target.closest("input, textarea, select")) return;
      const name = keyName(e);
      if (!name || RESERVED.has(name)) return;
      const cmd = cmdOf(settingsRef.current?.keys || {}, name);
      if (!cmd) return;
      e.preventDefault();
      hot.current(cmd);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  // --- мышь по стакану ---
  const ladderRow = (e: MouseEvent<HTMLCanvasElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const c = view.current.center;
    return c == null ? null : { i: rowAt(e.clientY - r.top, c, L.rows), x: e.clientX - r.left };
  };
  const onLadder = (e: MouseEvent<HTMLCanvasElement>) => {
    const h = ladderRow(e);
    const row = st.current.row;
    if (!h || h.i == null || !row) return;
    const mine = myOrders.filter((o) => o.price && rowIdx(o.price, row) === h.i);
    const { ask: a } = best(st.current);
    const side = a != null && h.i >= rowIdx(a, row) ? "ask" : "bid";
    const how = ladderMouse(e.button, { ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey });
    if (how === "menu") {
      return setMenu({ x: Math.min(e.clientX, window.innerWidth - 240), y: Math.min(e.clientY, window.innerHeight - 130), price: rowPx(h.i), side, mine });
    }
    if (how === "cancelSide") return cancelSide(side);
    if (how === "cancel") return mine.forEach(cancel);
    if (h.x < ladderCols(L.ladder.w).own && mine.length) return setSel(mine[0].id); // выбрать для ↑/↓
    const act = rungAct(false, { mine: mine.length, ctrl: false, shift: e.shiftKey, two: myPos.length > 1, entry: !!onePos?.entry });
    if (act === "cancel") return mine.forEach(cancel);
    if (act === "limit") void place(side === "ask" ? "sell" : "buy", rowPx(h.i), false);
  };
  const cancelSide = (side: "bid" | "ask") => myOrders.filter((o) => o.side === (side === "ask" ? "sell" : "buy")).forEach(cancel);
  const stopEntry = async (price: number, rowSide: "bid" | "ask") => {
    if (!key || !stopCap || stopCap.how === "none" || !(notional > 0)) return;
    const side = rowSide === "ask" ? "buy" : "sell"; // над рынком — вход в покупку на пробое, под рынком — в продажу
    const c = orderCard(t, side, where, key.demo, null, `${notional} USDT`, [[t("tcTrig"), String(price)]]);
    if (!await ask({ ...c, title: `${t("tcStop")}: ${c.title}` })) return; // висит до срабатывания — карточка всегда
    const tb = stopCap.triggers ?? [];
    send({ type: "cond_place", keyId: key.id, confirmLive: !key.demo, venue: target.venue, kind, symbol: target.symbol, cond: "stop_entry",
      side, trigger: price, price: null, triggerBy: tb.includes("last") ? "last" : tb[0] || "last", notional });
  };
  const onWheel = (e: WheelEvent<HTMLDivElement>) => {
    const [n, acc] = wheelRows(view.current.wheel, e.deltaY, e.deltaMode);
    view.current.wheel = acc;
    if (n) scroll(n);
  };

  const setPatch = (patch: object) => send({ type: "scalp.settings.set", patch });
  const posText = onePos ? `${onePos.side} ${onePos.size} @ ${onePos.entry ?? "—"}${onePos.pnl != null ? ` · ${onePos.pnl >= 0 ? "+" : ""}${onePos.pnl.toFixed(2)}` : ""}` : tx("noPos");
  const keyed = keys.filter((k) => k.venue === target.venue && !k.locked);
  const sp = speed;
  const box = (r: { x: number; y: number; w: number; h: number }) => ({ left: r.x, top: r.y, width: r.w, height: r.h });

  return (
    <div className="sc-page">
      <header className="sc-head" style={{ height: L.head.h }}>
        <b className="sc-sym">{target.symbol.split(":")[0]}</b>
        <span className="muted">{VENUE_LABEL[target.venue as VenueId] || target.venue} · {kind}</span>
        <label>{tx("key")}
          <select className="sc-keysel" value={key?.id || ""} onChange={(e) => setKeyId(e.target.value)}>
            {!key && <option value="">{keyed.length ? tx("pickKey") : tx("noKey")}</option>}
            {keyed.map((k) => <option key={k.id} value={k.id}>{k.demo ? "demo" : "LIVE"} · {k.id.slice(0, 8)}</option>)}
          </select>
        </label>
        <label>{tx("tf")}<select value={form.tf} onChange={(e) => setForm({ tf: e.target.value })}>{TFS.map((x) => <option key={x}>{x}</option>)}</select></label>
        <label>{tx("rowTicks")}<select value={form.rowTicks} onChange={(e) => setForm({ rowTicks: +e.target.value })}>{ROWT.map((x) => <option key={x}>{x}</option>)}</select></label>
        <label>{tx("prof")}<select value={form.win} onChange={(e) => setForm({ win: e.target.value })}>{WINS.map((x) => <option key={x}>{x}</option>)}</select></label>
        <select value={form.side} onChange={(e) => setForm({ side: e.target.value as Form["side"] })}>
          <option value="all">{tx("sideAll")}</option><option value="buy">{tx("sideBuy")}</option><option value="sell">{tx("sideSell")}</option>
        </select>
        <label>{tx("minUsdt")}<input className="sc-num" defaultValue={form.minUsdt || ""} placeholder="0"
          onBlur={(e) => setForm({ minUsdt: Math.max(0, Number(e.target.value) || 0) })}
          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} /></label>
        <label>{tx("merge")}<select value={form.mergeMs} onChange={(e) => setForm({ mergeMs: +e.target.value })}>{MERGE.map((x) => <option key={x}>{x}</option>)}</select></label>
        <span className="sc-speed" data-tip={sp ? `${Math.round(sp.v1)} ${tx("speed")} · ${sp.tps} ${tx("tps")}` : ""}>
          <i style={{ width: `${sp && sp.avg ? Math.min(100, (sp.v10 / (sp.avg * 3)) * 100) : 0}%` }} />
          <em>{sp ? `${Math.round(sp.v10).toLocaleString("en-US")} ${tx("speed")} · ${sp.buyPct}% ${tx("buys")}` : "—"}</em>
        </span>
        <button type="button" className={`sc-btn${oneClick ? " on" : ""}`} onClick={async () => {
          if (!oneClick && !await ask({ live: !!key && !key.demo, text: tx("oneClickAsk") })) return;
          sessionStorage.setItem("arb.scalp.oneclick", oneClick ? "0" : "1");
          setOneClick(!oneClick);
        }}>{tx("oneClick")}</button>
        <button type="button" className="sc-btn" data-tip={tx("settings")} aria-label={tx("settings")} onClick={() => setShowSet(true)}>⚙</button>
      </header>
      <div className="sc-body" onWheel={onWheel}>
        <canvas ref={cv.clusters} style={box(L.clusters)} />
        <canvas ref={cv.profile} style={box(L.profile)} />
        <canvas ref={cv.ladder} style={box(L.ladder)} onClick={onLadder} onAuxClick={(e) => e.button === 1 && onLadder(e)}
          onContextMenu={(e) => { e.preventDefault(); onLadder(e); }} onMouseDown={(e) => e.button === 1 && e.preventDefault()}
          data-tip={tx("clickHint")} className="sc-ladder" />
        <canvas ref={cv.tape} style={box(L.tape)} />
        {(err || !ok) && <div className="sc-err" style={{ left: L.ladder.x, top: L.ladder.y + COL_HEAD + ROW_H }}>
          {!ok ? tx("wsDown") : `${tx((err!.code in { stale: 1, no_key: 1, limit: 1, bad: 1, no_market: 1 } ? err!.code : "stale") as never)} · ${err!.text}`}</div>}
      </div>
      <footer className="sc-foot" style={{ height: L.foot.h }}>
        <span className="muted">{tx("vol")}</span>
        {(settings?.volumes || []).map((v, k) => (
          <button type="button" key={k} className={`sc-vol${k === vol ? " on" : ""}`} onClick={() => setVol(k)}>{v}</button>
        ))}
        <span className="sc-pos">{tx("pos")}: {posText}</span>
        {rule && <span className="muted">{tx("densRule", { mult: rule.mult, age: rule.minAgeMs / 1000, usd: Math.round(rule.minUsdt).toLocaleString("en-US") })}</span>}
        <span className="sc-note">{notice}</span>
      </footer>
      {showSet && settings && (
        <SettingsPanel s={settings} err={setErrText} tx={tx} onPatch={setPatch} capture={capture} onClose={() => { setShowSet(false); setSetErrText(""); }} />
      )}
      {menu && (
        <div className="sc-menu-dim" onClick={() => setMenu(null)} onContextMenu={(e) => { e.preventDefault(); setMenu(null); }}>
          <div className="sc-menu" style={{ left: menu.x, top: menu.y }} onClick={(e) => e.stopPropagation()}>
            {[
              { id: "lvlLimit", on: true, cls: menu.side === "ask" ? "ask" : "bid",
                text: t("lvlLimit").replace("{side}", menu.side === "ask" ? t("tSell") : t("tBuy")).replace("{px}", String(menu.price)),
                go: () => place(menu.side === "ask" ? "sell" : "buy", menu.price, false) },
              { id: "lvlStop", on: !!stopCap && stopCap.how !== "none", cls: menu.side === "ask" ? "bid" : "ask", // биржа не умеет — не изображаем
                text: t("lvlStop").replace("{side}", (menu.side === "ask" ? t("tBuy") : t("tSell")).toLowerCase()).replace("{px}", String(menu.price)),
                go: () => stopEntry(menu.price, menu.side) },
              { id: "lvlCancel", on: menu.mine.length > 0, cls: "", text: t("lvlCancel"), go: () => menu.mine.forEach(cancel) },
              { id: "lvlCancelSide", on: true, cls: "", text: t("lvlCancelSide").replace("{side}", menu.side === "ask" ? t("lvlSells") : t("lvlBuys")),
                go: () => cancelSide(menu.side) },
            ].map((it) => (
              <button type="button" key={it.id} className={`sc-menu-it ${it.cls}`} disabled={!it.on} onClick={() => { setMenu(null); void it.go(); }}>{it.text}</button>
            ))}
          </div>
        </div>
      )}
      <ConfirmHost />
      <TipHost />
    </div>
  );
}

function SettingsPanel({ s, err, tx, onPatch, capture, onClose }: { s: ScalpSettings; err: string; tx: ScText; onPatch: (p: object) => void;
  capture: { current: boolean }; onClose: () => void }) {
  const [wait, setWait] = useState("");
  const [vols, setVols] = useState(s.volumes.join(" "));
  useEffect(() => {
    capture.current = !!wait;
    if (!wait) return;
    const on = (e: KeyboardEvent) => {
      if (e.key === "Escape") { setWait(""); return; }
      const name = keyName(e);
      if (!name) return; // одиночный модификатор — ждём клавишу
      e.preventDefault();
      e.stopPropagation();
      onPatch({ keys: { [wait]: name } }); // занятая или зарезервированная — ядро откажет, ничего не сохранится
      setWait("");
    };
    window.addEventListener("keydown", on, true);
    return () => { window.removeEventListener("keydown", on, true); capture.current = false; };
  }, [wait]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="sc-set" role="dialog" aria-modal="true">
      <div className="sc-set-card">
        <div className="sc-set-top"><b>{tx("settings")}</b><button type="button" className="sc-btn" onClick={onClose}>{tx("close")}</button></div>
        {err && <p className="sc-set-err">{err}</p>}
        <div className="sc-set-grid">
          {CMDS.map((c) => (
            <div key={c} className="sc-set-row">
              <span>{tx(`c_${c}` as never)}</span>
              <button type="button" className={`sc-key${wait === c ? " on" : ""}`} onClick={() => setWait(c)}>{wait === c ? tx("pressKey") : s.keys[c] || "—"}</button>
              <button type="button" className="sc-btn" aria-label={tx("clear")} data-tip={tx("clear")} onClick={() => onPatch({ keys: { [c]: "" } })}>×</button>
            </div>
          ))}
        </div>
        <label className="sc-set-vols">{tx("vols")}
          <input value={vols} onChange={(e) => setVols(e.target.value)} onBlur={() => { const v = parseVols(vols); if (v) onPatch({ volumes: v }); else setVols(s.volumes.join(" ")); }} />
        </label>
        <b>{tx("sounds")}</b>
        {muted() && <p className="muted">{tx("muted")}</p>}
        <div className="sc-set-grid">
          {SOUNDS.map((id) => (
            <div key={id} className="sc-set-row">
              <label><input type="checkbox" checked={!!s.sounds[id]?.on} onChange={(e) => onPatch({ sounds: { [id]: { on: e.target.checked } } })} /> {tx(`s_${id}` as never)}</label>
              <button type="button" className="sc-btn" onClick={() => { const x = s.sounds[id]; if (x) tone(x.hz, x.ms, x.vol); }}>{tx("testSound")}</button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
