// «Графики» (mode chart, ChartView.qml): свечи с индикаторами, рисованием, раскладкой 1/2/4/6, билет и стакан, где клик = ордер.
// «Торговля» (mode trade, TradeView.qml): график, стакан, где клик = цена в форму, форма ордера и нижняя панель.
import { mine, pickKey } from "./mine";
import { LineStyle, type IPriceLine, type MouseEventParams, type Time } from "lightweight-charts";
import { addTrade, bestSlots, bookTick, priceGrp, clockText, fitRows, gridRows, onRung, pnlOf, qty, recenter, rungAct, tickLadder, tickText, wheelRows, type GridRow } from "./ladder";
import { emit, useWs } from "./bus";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode, type WheelEvent } from "react";
import { GroupPick, price as fmt, Tape, Venue } from "./Dom";
import { DrawLayer, DrawTools, useDraw, useDrawKeys } from "./Drawings";
import { useI18n } from "./i18n";
import { ink, sideColor, useTheme } from "./theme";
import { hit } from "./Palette";
import { ask, head } from "./Confirm";
import { legendNum, type Bar } from "./indicators";
import type { KeyRow } from "./Keys";
import { ExtraChart, LAYOUTS, ProfileMenu, STUDIES0, TF_MS, TFS, loadLayout, saveLayout, useBars, useCandleChart, useCandleData, useCoin,
  useCrossTarget, type ChartTarget, type CrossBus, type Layout, type Slot, type Tf } from "./Layouts";
import { MarketPick } from "./PairPick";
import { ScalpButton } from "./scalp/ScalpButton";
import { StudiesMenu, useStudies, useStudyItems } from "./Studies";
import { OrderForm, SessionBadge, TpSl, TradeBottom, useAccount, type BottomTab, type Ok, type QuickPlace, type Ticket, type TpslOpts } from "./Trade";
import { VOLS0 } from "./preview";
import type { LiveOrder, LivePos, MarketKind, OrderBook, TapeTrade } from "./types";
import { VENUE_LABEL, type VenueId } from "./types";


type DragLine = { line: IPriceLine; price: number; o?: LiveOrder; p?: LivePos; leg?: "tp" | "sl" };

export type { ChartTarget };


function load<T>(key: string, init: T): T {
  try {
    const v = localStorage.getItem(key);
    return v ? { ...init, ...JSON.parse(v) } : init;
  } catch {
    return init;
  }
}
function save(key: string, v: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* приватное окно — настройки на сеанс */
  }
}

/** Прежние флажки индикаторов (arb.ind) → элементы реестра ядра, как studies.legacy(). */
function legacyStudies() {
  const old = load<Record<string, unknown> | null>("arb.ind", null);
  if (!old) return STUDIES0;
  const cols = ["#c8f542", "#f5a524", "#1e90ff", "#e879f9"];
  const items = ((old.ema as number[]) || []).map((n, k) => ({ id: "ema", p: { n }, c: [cols[k % 4]] }));
  if (old.smaOn) items.push({ id: "sma", p: { n: Number(old.sma) || 50 }, c: ["#94a3b8"] });
  (["vwap", "bb", "rsi", "macd"] as const).forEach((k) => old[k] && items.push({ id: k } as never));
  return items;
}



export function Scalp({
  target, onTarget, keys, positions, orders, books, tapes, closing, send, liveOk, onClose, onCancel, onAmend,
  group, onGroup, onExtra, onLiveOneClick, onNotice, mode, onTester, onFeed, watch,
}: {
  watch?: ReactNode; // «Обзор рынка» — кнопка в панели графика (V-12)
  onFeed?: (src: { demo?: true; keyId?: string }) => void;
  mode: "chart" | "trade";
  onTester?: () => void; // нет — нет тестера (публичная сборка)
  target: ChartTarget;
  onTarget: (t: ChartTarget) => void;
  keys: KeyRow[];
  positions: LivePos[];
  orders: LiveOrder[];
  books: Record<string, OrderBook>;
  tapes: Record<string, TapeTrade[]>;
  closing: Set<string>;
  send: (body: Record<string, unknown>) => void;
  liveOk: Ok;
  onClose: (row: LivePos, fraction?: number, limitPx?: number) => void;
  onCancel: (row: LiveOrder) => void;
  onAmend: (row: LiveOrder, price: number, size?: number) => void;
  group: number;
  onGroup: (n: number) => void;
  onExtra?: (rows: { venue: string; symbol: string; kind: MarketKind }[]) => void;
  onLiveOneClick?: (on: boolean) => void; // UX-08: «1 клик» на LIVE-ключе — метка в шапке
  onNotice?: (text: string) => void;
}) {
  const { t, lang } = useI18n();
  const pick = mode === "trade"; // стакан «Торговли» только подставляет цену (V-04)
  const [tf, setTf] = useState<Tf>(() => load("arb.chart", { tf: "1m" as Tf }).tf);
  const [studies, setStudies] = useStudyItems("scalp.studies", legacyStudies());
  const [vol, setVol] = useState(() => load("arb.vol", { on: true }).on);
  const [hover, setHover] = useState<Bar | null>(null);
  const [oneClick, setOneClick] = useState(() => sessionStorage.getItem("arb.oneclick") === "1");
  const [keyId, setKeyId] = useState("");
  useEffect(() => save("arb.chart", { tf }), [tf]);
  useEffect(() => save("arb.vol", { on: vol }), [vol]);
  // билет «Графиков»: сумма USDT на сеанс (как trader.amount окна), рабочие объёмы — свои у монеты (chart.vols)
  const [tAmt, setTAmt] = useState(() => sessionStorage.getItem("arb.tamt") || "50");
  useEffect(() => sessionStorage.setItem("arb.tamt", tAmt), [tAmt]);
  const volsKey = `arb.vols.${target.base}`;
  const [vols, setVolsState] = useState<number[]>(VOLS0);
  useEffect(() => setVolsState(load(volsKey, { v: VOLS0 }).v), [volsKey]);
  const ticket: Ticket = { amount: tAmt, setAmount: setTAmt, vols, setVols: (v) => { setVolsState(v); save(volsKey, { v }); } };

  const bookKey = `${target.venue}|${target.symbol}`;
  const book = books[bookKey];
  const bestBid = book?.bids[0]?.price;
  const bestAsk = book?.asks[0]?.price;
  const myKeys = keys.filter((k) => k.venue === target.venue && !k.locked);
  const key = pickKey(keys, target.venue, keyId);
  const { pos: myPos, orders: myOrders, one: onePos } = mine(positions, orders, key?.id, target);
  const liveOne = oneClick && !!key && !key.demo;
  useEffect(() => onLiveOneClick?.(liveOne), [liveOne]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onFeed?.(key?.demo ? { demo: true, keyId: key.id } : {}), [key?.id, key?.demo]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- раскладка ----------
  const [layout, setLayoutState] = useState<Layout>(() => loadLayout({ target, tf }));
  const setLayout = (next: Layout) => {
    setLayoutState(next);
    saveLayout(next);
  };
  const bus = useRef<CrossBus>(new Map()).current;
  const n = pick ? 1 : layout.n; // у «Торговли» окна раскладки нет
  const extras = layout.charts.slice(0, n - 1);
  // общий ТФ: смена на любом графике — всем
  const pickTf = (x: Tf) => {
    setTf(x);
    if (layout.syncTf) setLayout({ ...layout, charts: layout.charts.map((c) => ({ ...c, tf: x })) });
  };
  const setSlot = (i: number, v: Slot) => {
    if (layout.syncTf && v.tf !== layout.charts[i].tf) return pickTf(v.tf);
    setLayout({ ...layout, charts: layout.charts.map((c, j) => (j === i ? v : c)) });
  };
  const swap = (i: number) => {
    const m = layout.charts[i];
    setLayout({ ...layout, charts: layout.charts.map((c, j) => (j === i ? { target, tf } : c)) });
    setTf(m.tf);
    onTarget(m.target);
  };
  // потоки ядра для доп. графиков (только лента); одна монета на двух графиках — один поток
  const extraSig = JSON.stringify(extras.map((c) => [c.target.venue, c.target.symbol, c.target.kind]));
  useEffect(() => onExtra?.(extras.map((c) => ({ venue: c.target.venue, symbol: c.target.symbol, kind: c.target.kind }))), [extraSig]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onExtra?.([]), []); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- свечи: история + живая лента ----------
  const { bars, barsRef, askOlder } = useBars(target, tf, tapes[bookKey]);
  useEffect(() => setHover(null), [target, tf]);
  // FV-14: число свечей — в строку состояния, как у окна («символ · 501 свечей»)
  useEffect(() => emit({ type: "ui_candles", n: bars.length } as { type: string }), [bars.length]);

  // ---------- график ----------
  const mainRef = useRef<HTMLDivElement>(null);
  const { chartRef, api } = useCandleChart(mainRef, lang, 0, bus, layout.syncCross, askOlder);
  useCandleData(api, bars, vol);
  useCrossTarget(api, bus, 0, barsRef, tf);
  useEffect(() => {
    if (!api) return;
    const onMove = (p: MouseEventParams<Time>) => {
      const tt = typeof p.time === "number" ? p.time * 1000 : null;
      setHover(tt === null || !p.seriesData.get(api.candle) ? null : barsRef.current.find((b) => b.t === tt) ?? null);
    };
    api.chart.subscribeCrosshairMove(onMove);
    return () => api.chart.unsubscribeCrosshairMove(onMove);
  }, [api, barsRef]);
  const q = useMemo(() => ({ venue: target.venue, symbol: target.symbol, kind: target.kind, tf }), [target, tf]);
  const times = useMemo(() => bars.map((b) => b.t / 1000), [bars]);
  const ind = useStudies(chartRef, q, studies, times);
  const draw = useDraw(target);
  useDrawKeys(draw);

  // линии позиции и лимиток; свои лимитки и TP/SL тянутся мышью (dragLines)
  const theme = useTheme();
  const priceLines = useRef<IPriceLine[]>([]);
  const dragLines = useRef<DragLine[]>([]);
  useEffect(() => {
    const c = api?.candle;
    if (!c) return;
    priceLines.current.forEach((l) => {
      try {
        c.removePriceLine(l);
      } catch {
        /* линия старого графика */
      }
    });
    priceLines.current = [];
    dragLines.current = [];
    const UP = sideColor(true), DOWN = sideColor(false);
    const pl = (p: number, color: string, title: string, style = LineStyle.Solid, drag?: Omit<DragLine, "line">) => {
      const line = c.createPriceLine({ price: p, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title });
      priceLines.current.push(line);
      if (drag) dragLines.current.push({ ...drag, line });
    };
    myPos.forEach((p) => {
      const pnl = pnlOf(p, book)?.net;
      if (p.entry) pl(p.entry, p.side === "long" ? UP : DOWN, `${t(p.side === "long" ? "lnLong" : "lnShort")} ${p.size}${pnl == null ? "" : ` ${pnl >= 0 ? "+" : ""}${pnl.toFixed(2)}`}`);
      if (p.liq && p.liq > 0) pl(p.liq, "#f5a524", t("lnLiq"), LineStyle.Dotted);
      if (p.tp) pl(p.tp, UP, "TP", LineStyle.LargeDashed, p.kind === "perp" ? { price: p.tp, leg: "tp", p } : undefined);
      if (p.sl) pl(p.sl, DOWN, "SL", LineStyle.LargeDashed, p.kind === "perp" ? { price: p.sl, leg: "sl", p } : undefined);
    });
    myOrders.forEach((o) => o.price && pl(o.price, o.side === "buy" ? UP : DOWN, `${t(o.side === "buy" ? "lnBuy" : "lnSell")} ${o.size ?? ""}`, LineStyle.Dashed, { price: o.price, o }));
  }, [myPos, myOrders, book, api, theme, lang]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- ордера ----------
  const ok: Ok = (demo, text, card) => oneClick || liveOk(demo, text, card);
  // ордер с объёмом формы: лесенка — лимитка по цене строки, горячие клавиши — по рынку
  const quickRef = useRef<QuickPlace | null>(null);
  const market = (side: "buy" | "sell", ask = false) => quickRef.current?.(side, undefined, ask);
  const limit = (side: "buy" | "sell", px: number) => quickRef.current?.(side, px);
  const priceRef = useRef<((px: number) => void) | null>(null);
  const [amtLbl, setAmtLbl] = useState({ amount: "", unit: "USDT" });
  const [bTab, setBTab] = useState<BottomTab>(() => (sessionStorage.getItem("arb.btab") as BottomTab) || "pos");
  useEffect(() => sessionStorage.setItem("arb.btab", bTab), [bTab]);
  const { acc } = useAccount(key, target, bTab);
  const toggleOneClick = async () => {
    if (!oneClick && !await ask({ live: !!key && !key.demo, text: t("oneClickAsk") })) return;
    sessionStorage.setItem("arb.oneclick", oneClick ? "0" : "1");
    setOneClick(!oneClick);
  };

  // горячие клавиши (не в поле ввода): в режиме «в один клик» — сразу, без него — через окно подтверждения
  // UX-06: карточка закрытия (оно же подтверждение LIVE — с красной полосой)
  const closeAsk = (p: LivePos, frac: number) => ask({
    tone: "close", live: !p.demo, title: `${t("tClose")} ${frac * 100} % ${p.symbol.split("/")[0]}`, yes: `${t("tClose")} ${frac * 100} %`,
    rows: [...head(t, p.venue, p.demo), [t("tcKind"), `${t("tMarket")} · reduce-only`], [t("tAmount"), String(+(p.size * frac).toPrecision(8))]],
  });
  const twoSides = () => onNotice?.(t("twoSides"));
  const hot = useRef({ market, onClose, onCancel, orders: myOrders, pos: onePos, two: myPos.length > 1, twoSides, oneClick, closeAsk, vols, pick });
  hot.current = { market, onClose, onCancel, orders: myOrders, pos: onePos, two: myPos.length > 1, twoSides, oneClick, closeAsk, vols, pick };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const h = hot.current;
      const close = async (frac: number) => (h.oneClick || await h.closeAsk(h.pos!, frac)) && h.onClose(h.pos!, frac);
      if (e.target instanceof Element && e.target.closest("input, textarea, select")) return;
      // клавиши настраиваются в палитре (Palette.tsx); по физической клавише — работает и в русской раскладке
      if (e.repeat) return;
      const d = /^Digit([1-5])$/.exec(e.code);
      if (d && !h.pick && !e.altKey && !e.ctrlKey && !e.metaKey) setTAmt(String(h.vols[Number(d[1]) - 1])); // рабочий объём: не торгует
      else if (hit(e, "trade:B")) h.market("buy", !h.oneClick);
      else if (hit(e, "trade:S")) h.market("sell", !h.oneClick);
      else if (hit(e, "trade:C")) h.orders.forEach(h.onCancel); // C — только ордера ключа билета, как в окне
      else if ((hit(e, "trade:X") || hit(e, "trade:H")) && h.two) h.twoSides();
      else if (hit(e, "trade:X") && h.pos) close(1);
      else if (hit(e, "trade:H") && h.pos) close(0.5);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // ---------- выбор монеты ----------
  const { venues } = useCoin(target, onTarget);
  // UX-19: один порядок — биржи с открытым ключом первыми, по порядку ключей, остальные в постоянном порядке и приглушены
  const keyedIds = [...new Set(keys.filter((k) => !k.locked).map((k) => k.venue))];

  const last = bars[bars.length - 1];
  const shown = hover || last;
  const ohlc = (n: number) => tickText(n, book ? bookTick(book) : null, lang) ?? priceGrp(n, lang); // LP-2: как легенда окна
  const chg = shown && shown.o ? ((shown.c - shown.o) / shown.o) * 100 : null;
  // фиксированная сетка, как chart._apply_book окна: строк — сколько помещается; колесо сдвигает её и выключает
  // автоцентровку до кнопки «центр»; без шага цены — уровни как есть
  const [rows, setRows] = useState(24);
  const [manual, setManual] = useState(false);
  const [moved, setMoved] = useState(0);
  const center = useRef<number | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const wheelAcc = useRef(0);
  useEffect(() => { center.current = null; setManual(false); }, [bookKey]);
  useEffect(() => { center.current = null; }, [group]);
  useEffect(() => { if (!manual) center.current = null; }, [rows]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const el = gridRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setRows(fitRows(el.clientHeight + 1, 19))); // строка 18 px + зазор 1 px = 19, как в окне
    ro.observe(el);
    return () => ro.disconnect();
  }, [pick]); // «Графики» и «Торговля» — один Scalp, стакан на них — разные элементы
  // FV-05: кластер — проторговано по строкам сетки с открытия монеты (chart._vol окна); снимок ленты (> 8 сделок) не считаем
  const cluster = useRef({ key: "", tick: 0, m: new Map<number, number>() });
  const [volN, setVolN] = useState(0);
  if (cluster.current.key !== bookKey) cluster.current = { key: bookKey, tick: 0, m: new Map() };
  useWs("tape", (m) => {
    const v = cluster.current;
    if (`${m.venue}|${m.symbol}` !== v.key || !v.tick || !m.trades || m.trades.length > 8) return;
    for (const x of m.trades as { price: number; size?: number }[]) addTrade(v.m, x.price, x.size || 0, v.tick);
    setVolN((n) => n + 1);
  });
  const ladder = useMemo(() => {
    if (!book) return null;
    const base = bookTick(book);
    const tick = base ? base * group : null;
    if (tick && tick !== cluster.current.tick) cluster.current = { ...cluster.current, tick, m: new Map() };
    let grid: GridRow[];
    if (tick) {
      const [bid, ask] = bestSlots(book, tick);
      if (!manual || center.current == null) center.current = recenter(center.current, rows, bid, ask);
      grid = center.current == null ? [] : gridRows(book, tick, center.current, rows);
    } else {
      const r = tickLadder(book, null, rows / 2);
      grid = [...r.asks.reverse().map((l) => ({ ...l, side: "ask" as const })), ...r.bids.map((l) => ({ ...l, side: "bid" as const }))];
    }
    const max = Math.max(...grid.map((l) => l.size), 1e-12);
    const vols = grid.map((l) => (tick && l.side !== "spread" ? cluster.current.m.get(Math.round(l.price / tick)) || 0 : 0));
    const vmax = Math.max(...vols, 1e-12);
    return { grid, max, tick, vols, vmax };
  }, [book, group, rows, manual, moved, volN]); // eslint-disable-line react-hooks/exhaustive-deps
  const onWheel = (e: WheelEvent) => {
    if (pick || center.current == null) return; // «Торговля» окна колесом стакан не крутит (BookTape.pick)
    const [n, acc] = wheelRows(wheelAcc.current, e.deltaY, e.deltaMode);
    wheelAcc.current = acc;
    if (!n) return;
    center.current += n;
    setManual(true);
    setMoved((m) => m + 1);
  };
  const centerLadder = () => { center.current = null; setManual(false); setMoved((m) => m + 1); };
  // TP/SL на позицию; на live — через подтверждение, как и ордера.
  const tpsl = async (p: LivePos, leg: "tp" | "sl", px: number | null, opts?: TpslOpts) => {
    if (!await ok(p.demo, `${t(p.side === "long" ? "lnLong" : "lnShort")} ${p.symbol}: ${leg.toUpperCase()} ${px == null ? "×" : fmt(px)}${opts?.size ? ` · ${opts.size}` : ""}`)) return;
    send({ type: "tpsl", keyId: p.keyId, confirmLive: !p.demo, venue: p.venue, kind: p.kind, symbol: p.symbol, side: p.side,
      ...(px == null ? { clear: leg } : { [leg]: px, ...(opts?.trigger ? { triggerBy: opts.trigger } : {}), ...(opts?.size ? { size: opts.size } : {}) }) });
  };
  // перетаскивание линии на графике: лимитка → правка цены, TP/SL → новая цена. Без «в один клик» — одно окно
  // (на LIVE его даёт обычное подтверждение LIVE), цена — по шагу биржи
  const sideWord = (s: string | null) => t(({ buy: "lnBuy", sell: "lnSell", long: "lnLong", short: "lnShort" } as const)[(s ?? "buy") as "buy"] ?? "lnBuy");
  const dragCtx = useRef({ api, onAmend, tpsl, oneClick, step: 0, word: sideWord });
  dragCtx.current = { api, onAmend, tpsl, oneClick, word: sideWord, step: acc.lever?.spec?.priceStep || (book && bookTick(book)) || 0 };
  useEffect(() => {
    const el = mainRef.current;
    if (!el) return;
    let cur: { d: DragLine; y0: number } | null = null;
    const yOf = (e: PointerEvent) => e.clientY - el.getBoundingClientRect().top;
    const down = (e: PointerEvent) => {
      const a = dragCtx.current.api;
      if (!a || e.button !== 0) return;
      const y = yOf(e);
      const d = dragLines.current.find((l) => Math.abs((a.candle.priceToCoordinate(l.price) ?? -99) - y) <= 5);
      if (!d) return;
      cur = { d, y0: y };
      a.chart.applyOptions({ handleScroll: false, handleScale: false });
      el.setPointerCapture(e.pointerId);
      e.stopPropagation();
    };
    const move = (e: PointerEvent) => {
      const a = dragCtx.current.api;
      const px = cur && a?.candle.coordinateToPrice(yOf(e));
      if (cur && px) cur.d.line.applyOptions({ price: px });
    };
    const up = async (e: PointerEvent) => {
      if (!cur) return;
      const { d, y0 } = cur;
      cur = null;
      const c = dragCtx.current;
      c.api?.chart.applyOptions({ handleScroll: true, handleScale: true });
      const raw = c.api?.candle.coordinateToPrice(yOf(e));
      let px: number | null = raw == null ? null : Number(raw);
      d.line.applyOptions({ price: d.price }); // до ответа биржи — на прежнем месте
      if (px == null || Math.abs(yOf(e) - y0) <= 3) return;
      if (c.step) px = Math.round(Math.round(px / c.step) * c.step * 1e12) / 1e12;
      if (!(px > 0) || px === d.price) return;
      const row = d.o ?? d.p!;
      const text = `${d.o ? `${c.word(d.o.side)} ${d.o.symbol}` : `${c.word(d.p!.side)} ${d.p!.symbol}: ${d.leg!.toUpperCase()}`} ${fmt(d.price)} → ${fmt(px)}?`;
      if (!c.oneClick && row.demo && !await ask({ live: false, text })) return;
      if (d.o) c.onAmend(d.o, px);
      else c.tpsl(d.p!, d.leg!, px);
    };
    el.addEventListener("pointerdown", down, true);
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
    return () => {
      el.removeEventListener("pointerdown", down, true);
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
    };
  }, []);
  const dragged = useRef<LiveOrder[] | null>(null);
  // Р4: правый клик по уровню — меню (лимит, стоп-вход, снять на уровне, снять сторону); Shift+правый — сразу снять сторону
  const [menu, setMenu] = useState<{ price: number; side: "ask" | "bid"; mine: LiveOrder[]; x: number; y: number } | null>(null);
  useEffect(() => setMenu(null), [bookKey]);
  const cancelSide = (side: "ask" | "bid") => myOrders.filter((o) => o.price && o.side === (side === "ask" ? "sell" : "buy")).forEach(onCancel);
  const pxText = (n: number) => tickText(n, ladder?.tick ?? null, lang) ?? fmt(n);
  const w = (side: string) => (side === "buy" ? t("lnBuy") : side === "sell" ? t("lnSell") : side); // сторона на языке окна
  const stopOk = !!key && (acc.lever?.spec?.cond?.stop_entry?.how ?? "none") !== "none";
  // Строка лесенки: своя лимитка — подсветка, клик снимает, перетаскивание переносит цену;
  // Shift+клик — TP/SL позиции по этой цене; иначе — новая лимитка.
  const rung = (l: GridRow, k: number) => {
    const v = ladder?.vols[k] || 0;
    const side = l.side === "ask" ? "ask" : "bid";
    if (l.side === "spread") return <div key={`s${l.price}`} className="lv spread"><span>{pxText(l.price)}</span><span /></div>;
    const mine = ladder ? myOrders.filter((o) => o.price && onRung(l, o.price, ladder.tick, o.side)) : [];
    const pos = onePos;
    return (
      <button key={`${side}${l.price}`} type="button" className={`lv ${side}${mine.length ? " mine" : ""}`}
        disabled={!pick && !key && !mine.length}
        data-tip={pick ? t("clickPrice") : mine.length ? t("cancelHit") : pos ? t("tpslHint") : undefined}
        draggable={!pick && mine.length > 0}
        onDragStart={(e) => {
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", "order");
          dragged.current = mine;
        }}
        onDragEnd={() => (dragged.current = null)}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          if (pick) return;
          const rows = dragged.current;
          dragged.current = null;
          rows?.forEach((o) => o.price !== l.price && onAmend(o, l.price));
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          if (pick) return;
          if (e.shiftKey) return cancelSide(side);
          setMenu({ price: l.price, side, mine, x: Math.min(e.clientX, window.innerWidth - 240), y: Math.min(e.clientY, window.innerHeight - 136) });
        }}
        onAuxClick={(e) => !pick && e.button === 1 && mine.forEach(onCancel)}
        onClick={(e) => {
          const act = rungAct(pick, { mine: mine.length, ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey, two: myPos.length > 1, entry: !!pos?.entry });
          if (act === "price") priceRef.current?.(l.price);
          else if (act === "cancel") mine.forEach(onCancel);
          else if (act === "two") twoSides();
          else if (act === "tpsl" && pos?.entry) tpsl(pos, (pos.side === "long") === (l.price > pos.entry) ? "tp" : "sl", l.price);
          else if (act === "limit") limit(side === "ask" ? "sell" : "buy", l.price);
        }}>
        <i style={{ width: `${(l.size / (ladder?.max || 1)) * 60}%` }} />
        {v > 0 && <u style={{ width: `${(v / (ladder?.vmax || 1)) * 22}%` }} />}
        {v > 0 && !mine.length && <em>{qty(v)}</em>}
        <span>{pxText(l.price)}</span><span>{mine.length ? `× ${mine.map((o) => w(o.side)).join("/")}` : l.size > 0 ? qty(l.size) : ""}</span>
      </button>
    );
  };
  const ladderEl = (
    <section className="ladder-mini">
      {/* UX-02: что делает клик по стакану; подсказка по кликам — на метке, а не над всем стаканом */}
      {/* шапка как BookTape.qml: шаг стакана; что делает клик; спред */}
      <div className="lv-head"><GroupPick value={group} onChange={onGroup} />
        <button type="button" className={`lv-center${manual ? " on" : ""}`} data-tip={t("ldCenterHint")} onClick={centerLadder}>{t("ldCenter")}</button></div>
      <div className={`lv-mode${pick ? " pick" : oneClick && key && !key.demo ? " live" : ""}`} data-tip={pick ? t("clickPrice") : t("chLadderHint")}>
        {pick ? t("clickPrice") : t("clickOrder", { v: amtLbl.amount || "—" }).replace("USDT", amtLbl.unit)}
      </div>
      <div className="lv-spread"><span>{t("chSpread")} {bestBid && bestAsk ? `${+(bestAsk - bestBid).toPrecision(10)} · ${(((bestAsk - bestBid) / bestBid) * 100).toFixed(4)}%` : ""}</span>
        {!pick && (() => { const sp = acc.lever?.spec as { ping?: number | null; clockMs?: number | null } | undefined;
          const c = clockText(sp?.ping, sp?.clockMs, t);
          return c ? <b className={Math.abs(sp?.clockMs || 0) > 1000 ? "warn" : ""}>{c}</b> : null; })()}</div>
      {!ladder && <span className="muted lv-wait">{t("chLoading")}</span>}
      <div className="lv-grid" ref={gridRef} onWheel={onWheel}>{ladder?.grid.map(rung)}</div>
      {menu && (
        <>
          <div className="lv-menu-back" onClick={() => setMenu(null)} onContextMenu={(e) => { e.preventDefault(); setMenu(null); }} />
          {/* V-29: фокус — на меню, а не на первом пункте (без синей рамки); Tab ведёт по пунктам с видимым фокусом */}
          <div className="lv-menu" role="menu" tabIndex={-1} autoFocus style={{ left: menu.x, top: menu.y }} onKeyDown={(e) => e.key === "Escape" && setMenu(null)}>
            {([
              ["lvlLimit", !!key, t("lvlLimit", { side: menu.side === "ask" ? t("tSell") : t("tBuy"), px: pxText(menu.price) }), menu.side,
                () => limit(menu.side === "ask" ? "sell" : "buy", menu.price)],
              ["lvlStop", stopOk, t("lvlStop", { side: (menu.side === "ask" ? t("tBuy") : t("tSell")).toLowerCase(), px: pxText(menu.price) }),
                menu.side === "ask" ? "bid" : "ask", () => quickRef.current?.(menu.side === "ask" ? "buy" : "sell", menu.price, false, true)],
              ["lvlCancel", menu.mine.length > 0, t("lvlCancel"), "", () => menu.mine.forEach(onCancel)],
              ["lvlCancelSide", true, t("lvlCancelSide", { side: menu.side === "ask" ? t("lvlSells") : t("lvlBuys") }), "", () => cancelSide(menu.side)],
            ] as const).map(([id, on, text, tone, act]) => (
              <button key={id} type="button" role="menuitem" className={tone} disabled={!on}
                onClick={() => { setMenu(null); act(); }}>{text}</button>
            ))}
          </div>
        </>
      )}
    </section>
  );
  const keyPick = myKeys.length > 1 ? (
        <select value={key?.id ?? ""} onChange={(e) => setKeyId(e.target.value)} aria-label={t("chKey")}>
          {!key && <option value="" disabled>{t("chKey")}</option>}
          {myKeys.map((k) => <option key={k.id} value={k.id}>{k.demo ? "demo" : "LIVE"} · {k.id}</option>)}
        </select>
      ) : key ? (
        <b className={key.demo ? "muted" : "neg"}>{key.demo ? "demo" : "LIVE"} · {VENUE_LABEL[target.venue]}</b>
      ) : (
        <span className="muted">{VENUE_LABEL[target.venue]}</span>
      );
  // ключ, «1 клик» и ⌨ — в шапке билета, как TradeTicket.qml; на «Торговле» ключ — в верхней панели (TradeView.qml).
  // Звук исполнения — в меню ☰ (у окна — в меню трея).
  // шапка билета как TradeTicket.qml: плашка demo/LIVE и биржа (без ключа — предупреждение); справа плечо, «1 клик» тумблером, ⌨
  const ticketHead: [ReactNode, ReactNode] = [
    key ? (
      <span className="tk-key">
        <i className={key.demo ? "demo" : "live"}>{key.demo ? "demo" : "LIVE"}</i>
        {myKeys.length > 1 ? (
          <select value={key.id} onChange={(e) => setKeyId(e.target.value)} aria-label={t("chKey")}>
            {myKeys.map((k) => <option key={k.id} value={k.id}>{VENUE_LABEL[target.venue]} · {k.id}</option>)}
          </select>
        ) : <b>{VENUE_LABEL[target.venue]}</b>}
      </span>
    ) : <b className="tk-nokey" data-tip={t("chNoKey", { venue: VENUE_LABEL[target.venue] })}>{t("chNoKey", { venue: VENUE_LABEL[target.venue] })}</b>,
    <>
      <button type="button" role="switch" aria-checked={oneClick} className={`one-click${oneClick ? (key && !key.demo ? " on live" : " on") : ""}`}
        data-tip={t("oneClickHint")} onClick={toggleOneClick}>{t("oneClickShort")}<i /></button>
      <span className="hot-key muted" data-tip={t("chHotkeys")}>⌨</span>
    </>,
  ];
  // панель как у ChartView.qml / TradeView.qml: слева монета, рынок, биржи; справа раскладка, профиль, ТФ и кнопки.
  // Тесно — правая группа уходит второй строкой от левого края (space-between)
  const bar = (
        <div className="scalp-bar">
          <div className="bar-l">
          <MarketPick target={target} onTarget={onTarget} venues={venues} keyedIds={keyedIds} />
          {pick && (
            <>
              {/* без ключа — коротко «⚠ Нет ключа», полный текст в подсказке (TradeView.qml) */}
              <div className="t-key">{key ? keyPick : <b className="warn" data-tip={t("tNoKey")}>⚠ {t("tNoKeyShort")}</b>}</div>
              {key && <SessionBadge keyId={key.id} kind={target.kind} />}
            </>
          )}
          </div>
          <div className="bar-r">
          {pick && <b className="t-sym"><Venue id={target.venue} />{target.symbol}</b>}
          {pick && <ScalpButton target={{ venue: target.venue, symbol: target.symbol, kind: target.kind, keyId: key?.id }} />}
          {!pick && <div className="seg" data-tip={t("lyLayout")}>
            {LAYOUTS.map(([k, icon]) => (
              <button key={k} type="button" className={k === layout.n ? "on" : ""} aria-label={`${t("lyLayout")}: ${k}`}
                onClick={() => setLayout({ ...layout, n: k })}>{icon}</button>
            ))}
          </div>}
          {!pick && <ProfileMenu layout={layout} setLayout={setLayout} bus={bus} tf={tf} target={target}
            onLoad={(p) => { setTf(p.tf); onTarget(p.target); }} />}
          <div className="seg tf-seg">
            {TFS.map((x) => (
              <button key={x} type="button" className={x === tf ? "on" : ""} onClick={() => pickTf(x)}>{x}</button>
            ))}
          </div>
          {!pick && <>
            <button type="button" className={`ghost${vol ? " on" : ""}`} onClick={() => setVol(!vol)}>{t("chVolume")}</button>
            {/* V-02: «Тестер» — в панели графика, как в окне, а не плавающей кнопкой поверх формы */}
            {watch}
            {onTester && <button type="button" className="ghost" onClick={onTester}>{t("chTester")}</button>}
            <StudiesMenu items={studies} onChange={setStudies} rows={ind.rows} error={ind.error} />
          </>}
          </div>
        </div>
  );
  return (
    <div className={`scalp${pick ? " trade" : " chartv"}${oneClick ? (key && !key.demo ? " oc live" : " oc") : ""}`}>
      {/* «Торговля»: панель во всю ширину над графиком, стаканом и формой — как TradeView.qml */}
      {pick && bar}
      <div className="scalp-chart">
        {!pick && bar}
        <div className={`ly-grid ly-${n}`}>
          <div className="ly-cell">
        <div className="scalp-legend">
          <b className="venue"><img src={`/logos/${target.venue}.svg`} alt="" />{target.symbol}</b>{/* как Venue{label: symbol} в ChartFace.qml: логотип и пара без имени биржи */}
          {shown && (
            <span className="ohlc">
              O <i>{ohlc(shown.o)}</i> H <i>{ohlc(shown.h)}</i> L <i>{ohlc(shown.l)}</i> C <i>{ohlc(shown.c)}</i>
              {chg !== null && <i className={chg >= 0 ? "pos" : "neg"}> {chg >= 0 ? "+" : ""}{chg.toFixed(2)}%</i>}
              {shown.v ? <> V <i>{legendNum(shown.v, 4)}</i></> : null}
            </span>
          )}
          <span className="ema-keys">
            {/* LP-2: как легенда окна (chart._legend): подпись и до трёх значений под курсором, цвет — первой линии */}
            {ind.rows.map((r, i) => {
              const at = shown ? ind.times.indexOf(shown.t) : -1;
              const vals = r.out.map((o) => o.v[at < 0 ? o.v.length - 1 : at]).filter((v): v is number => v != null && Number.isFinite(v));
              const c = (r.out.find((o) => o.s !== "hist") ?? r.out[0])?.c;
              return <i key={i} style={{ color: c && ink(c) }}>{r.label}{r.err ? `  ⚠ ${r.err.slice(0, 60)}` : vals.length ? `  ${vals.slice(0, 3).map((v) => legendNum(v)).join(" ")}` : ""}</i>;
            })}
          </span>
        </div>
        <div className="scalp-body">
          <DrawTools d={draw} />
          <div className="scalp-main" ref={mainRef}>
            {!bars.length && <span className="muted chart-wait">{t("chLoading")}</span>}
            <DrawLayer d={draw} chart={api?.chart ?? null} series={api?.candle ?? null} bars={bars} tfMs={TF_MS[tf]} />
          </div>
        </div>
          </div>
          {extras.map((c, i) => (
            <ExtraChart key={i} slot={i + 1} value={c} onChange={(v) => setSlot(i, v)} onSwap={() => swap(i)}
              tapes={tapes} bus={bus} syncCross={layout.syncCross} keyedIds={keyedIds} />
          ))}
        </div>
      </div>

      {pick ? (
        <>
          <aside className="scalp-side t-book">
            {ladderEl}
            <Tape trades={tapes[bookKey] || []} title={t("tFills")} onDrag={() => {}} tick={book ? bookTick(book) : null} />
          </aside>
          <aside className="scalp-side t-side-col">
            <OrderForm target={target} tkey={key} acc={acc} bestBid={bestBid} bestAsk={bestAsk} mark={myPos[0]?.mark}
              ok={ok} oneClick={oneClick} send={send} onQuick={(fn) => (quickRef.current = fn)} onAmount={setAmtLbl} onPrice={(fn) => (priceRef.current = fn)} />
          </aside>
          <TradeBottom onNotice={onNotice} target={target} tkey={key} tab={bTab} onTab={setBTab} acc={acc} positions={positions} orders={orders} books={books}
            closing={closing} onClose={onClose} onCancel={onCancel} onAmend={onAmend} tpsl={tpsl} send={send} />
        </>
      ) : (
        <aside className="scalp-side">
          <section className="ticket">
            <OrderForm ticketHead={ticketHead} target={target} tkey={key} acc={acc} bestBid={bestBid} bestAsk={bestAsk} tick={book ? bookTick(book) : null} mark={myPos[0]?.mark}
              ok={ok} oneClick={oneClick} send={send} onQuick={(fn) => (quickRef.current = fn)} onAmount={setAmtLbl} ticket={ticket} />
          </section>
          {ladderEl}
          <Tape trades={tapes[bookKey] || []} title={t("tFills")} onDrag={() => {}} tick={book ? bookTick(book) : null} />
          <MineBar pos={myPos} orders={myOrders} book={book} closing={closing} onClose={onClose} onCancel={onCancel} tpsl={tpsl} />
        </aside>
      )}
    </div>
  );
}

/** «Мои» (UX-01): свои ордера и позиция по монете одной строкой под стаканом; клик раскрывает список поверх ленты —
 * стакан не двигается. Закрыть (рынком и лимиткой по лучшей), TP/SL и снять — там же, как MineBar.qml окна. */
function MineBar({ pos, orders, book, closing, onClose, onCancel, tpsl }: {
  pos: LivePos[];
  orders: LiveOrder[];
  book?: OrderBook;
  closing: Set<string>;
  onClose: (row: LivePos, fraction?: number, limitPx?: number) => void;
  onCancel: (row: LiveOrder) => void;
  tpsl: (p: LivePos, leg: "tp" | "sl", px: number | null, opts?: TpslOpts) => void;
}) {
  const { t, lang } = useI18n();
  const [open, setOpen] = useState(false);
  const any = pos.length > 0 || orders.length > 0;
  useEffect(() => { if (!any) setOpen(false); }, [any]);
  const p0 = pos[0];
  const pnl = p0 ? pnlOf(p0, book)?.net : null;
  return (
    <div className={`mine${open ? " open" : ""}`}>
      {open && (
        <div className="mine-pane">
          {pos.map((p) => {
            const busy = closing.has(`pos:${p.keyId}|${p.symbol}|${p.side}`);
            const n = pnlOf(p, book)?.net;
            const lpx = (p.side === "long" ? book?.asks[0] : book?.bids[0])?.price; // мейкер: лучшая цена своей стороны
            return (
              <div key={`${p.keyId}|${p.side}`} className={`mine-pos ${p.side === "long" ? "pos" : "neg"}`}>
                <div><b>{p.side === "long" ? t("tLong") : t("tShort")}</b> {p.size}{p.entry != null && <span className="muted"> @ {fmt(p.entry)}</span>}
                  {n != null && <span className={n >= 0 ? "pos" : "neg"}> {n >= 0 ? "+" : ""}{n.toFixed(2)} $</span>}</div>
                <div className="mine-btns">
                  {[0.25, 0.5, 0.75, 1].map((f) => (
                    <button key={f} type="button" className={`mini${f === 1 ? " sell" : ""}`} disabled={busy} onClick={() => onClose(p, f)}>
                      {busy ? "…" : f === 1 ? t("chCloseAll") : `${f * 100}%`}
                    </button>
                  ))}
                </div>
                <button type="button" className="mini mine-lmt" data-tip={t("chCloseLimitHint")} disabled={busy || !lpx} onClick={() => lpx && onClose(p, 1, lpx)}>
                  {t("chCloseLimit")} {lpx ? tickText(lpx, book ? bookTick(book) : null, lang) ?? priceGrp(lpx, lang) : "—"}
                </button>
                {p.kind === "perp" && <TpSl p={p} onSet={(leg, v, size) => tpsl(p, leg, v, { size })} onClear={(leg) => tpsl(p, leg, null)} />}
              </div>
            );
          })}
          {orders.length > 1 && <button type="button" className="mini" onClick={() => orders.forEach(onCancel)}>{t("chCancelAll")}</button>}
          {orders.map((o) => (
            <div key={o.id} className="mine-ord">
              <span className={o.side === "buy" ? "pos" : "neg"}>{o.side === "buy" ? t("tBuy") : t("tSell")}</span>
              <span>{o.size ?? ""}</span>
              <span>{o.price ? `@ ${fmt(o.price)}` : ""}</span>
              <button type="button" className="mini sell" aria-label={t("blotCancel")} onClick={() => onCancel(o)}>×</button>
            </div>
          ))}
        </div>
      )}
      <button type="button" className="mine-bar" disabled={!any} onClick={() => setOpen(!open)}>
        {any ? (
          <>
            {orders.length > 0 && <span>{t("blotOrders")} {orders.length}</span>}
            {p0 && <span>{t("tPosition").toLowerCase()} <b className={p0.side === "long" ? "pos" : "neg"}>{p0.side === "long" ? "+" : "−"}{p0.size}</b>
              {pnl != null && <b className={pnl >= 0 ? "pos" : "neg"}> · {pnl >= 0 ? "+" : ""}{pnl.toFixed(2)} $</b>}{pos.length > 1 ? ` +${pos.length - 1}` : ""}</span>}
            <i>{open ? "▾" : "▴"}</i>
          </>
        ) : t("mineEmpty")}
      </button>
    </div>
  );
}
