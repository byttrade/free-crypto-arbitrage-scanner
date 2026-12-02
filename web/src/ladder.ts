// Стакан на сетке тика и живой PnL. Чистые функции — проверяются tests/ladder.check.ts.

type Level = { price: number; size: number };
type Book = { venue?: string; symbol?: string; bids: Level[]; asks: Level[]; tick?: number | null };
export type Rung = { price: number; size: number; i: number };

// Шаг, однажды найденный для рынка, — чтобы сетка не пересчитывалась на каждом апдейте.
const memo = new Map<string, number>();

/** Шаг цены: с сервера; иначе один раз оценка по минимальной дыре между уровнями. */
export function bookTick(book: Book): number | null {
  const key = `${book.venue}|${book.symbol}`;
  const ref = book.asks[0]?.price || book.bids[0]?.price || 0;
  if (book.tick && book.tick > 0 && (!ref || book.tick < ref)) {
    memo.set(key, book.tick);
    return book.tick;
  }
  const known = memo.get(key);
  if (known) return known;
  let gap = Infinity;
  for (const side of [book.asks, book.bids]) {
    for (let j = 1; j < side.length; j++) {
      const d = Math.abs(side[j].price - side[j - 1].price);
      if (d > 0 && d < gap) gap = d;
    }
  }
  if (!Number.isFinite(gap)) return null;
  const step = Number(gap.toPrecision(6));
  memo.set(key, step);
  return step;
}

/** Сколько знаков после запятой у шага: 0.25 → 2, 5e-5 → 5. */
export function decimals(step: number): number {
  const [m, e] = step.toExponential().split("e");
  return Math.min(20, Math.max(0, (m.split(".")[1] || "").length - Number(e)));
}

/** Цена для показа без шага — как fmt.price_grp окна: 10 значащих, без экспоненты и хвостовых нулей,
 *  разделитель тысяч по языку («30 000», «61 057.6»). Карточки подтверждения и кнопки билета без шага. */
export function priceGrp(n: number, lang = "en"): string {
  let s = String(Number(n.toPrecision(10)));
  if (s.includes("e")) {
    const [m, e] = s.split("e");
    s = Number(s).toFixed(Math.min(100, Math.max(0, (m.split(".")[1] || "").length - Number(e))));
  }
  const [w, f] = s.split(".");
  if (w.replace("-", "").length <= 3) return s;
  const g = Number(w).toLocaleString("en-US");
  return (lang === "ru" ? g.replace(/,/g, "\u202f") : g) + (f ? `.${f}` : "");
}

/** Цена с точностью шага: соседние тики не должны выглядеть одинаково. Без шага — null (формат по умолчанию).
 *  Разделитель тысяч — как в окне: узкий пробел в RU, запятая в EN. */
export function tickText(n: number, tick: number | null, lang = "en"): string | null {
  if (!tick) return null;
  const d = decimals(tick);
  const s = n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  return lang === "ru" ? s.replace(/,/g, "\u202f") : s;
}

const KEEP_MAX = 200;
const EPS = 1e-7;
/** Номер строки сетки: ask и продажа — вверх, bid и покупка — вниз (при группировке тиков, как в DOM). */
const slot = (px: number, step: number, up: boolean) => (up ? Math.ceil(px / step - EPS) : Math.floor(px / step + EPS)); // на сколько тиков сетка может вырасти ради своей дальней лимитки

/** n тиков вверх от лучшего ask и n вниз от лучшего bid; пустой тик — строка с нулевым объёмом.
 *  keep — цены своих ордеров: сетка растягивается, чтобы они были видны (не больше KEEP_MAX тиков сверх n). */
export function tickLadder(book: Book, tick: number | null, n: number, keep: number[] = []): { asks: Rung[]; bids: Rung[] } {
  if (!tick) {
    const raw = (side: Level[]) => side.slice(0, n).map((l) => ({ ...l, i: NaN }));
    return { asks: raw(book.asks), bids: raw(book.bids) };
  }
  const dec = decimals(tick);
  const fill = (side: Level[], dir: 1 | -1): Rung[] => {
    if (!side.length) return [];
    const sizes = new Map<number, number>();
    for (const l of side) {
      const i = slot(l.price, tick, dir === 1);
      sizes.set(i, (sizes.get(i) || 0) + l.size);
    }
    const start = slot(side[0].price, tick, dir === 1);
    const reach = keep.reduce((m, px) => Math.max(m, (slot(px, tick, dir === 1) - start) * dir + 1), n);
    return Array.from({ length: Math.min(reach, n + KEEP_MAX) }, (_, k) => {
      const i = start + dir * k;
      return { i, price: Number((i * tick).toFixed(dec)), size: sizes.get(i) || 0 };
    });
  };
  return { asks: fill(book.asks, 1), bids: fill(book.bids, -1) };
}

/** Ордер на строке: та же ячейка сетки (продажа — вверх, покупка — вниз) или та же цена, когда сетки нет. */
export function onRung(r: Rung, px: number, tick: number | null, side: string = "buy"): boolean {
  return tick ? slot(px, tick, side === "sell") === r.i : Math.abs(px - r.price) <= r.price * 1e-9;
}

export type Pnl = { net: number; gross: number; fee: number; px: number };

/** PnL позиции в валюте котировки, за вычетом taker на вход и выход.
 *  Цена выхода: лонг — лучший bid, шорт — лучший ask. На demo стакан — живого рынка, а цены у demo свои:
 *  там берём цену маркировки с биржи (её нет — PnL биржи). */
type Src = { bids: Level[]; asks: Level[]; demo?: boolean } | null | undefined;
// стакан того же источника, что позиция (demo-позиция — demo-стакан): по нему цена живая, mark с биржи может застыть (V-06)
const same = (p: { demo?: boolean }, book: Src) => !!book && !!book.demo === !!p.demo;

/** Марк. цена для показа — от потока цены, как PnL: середина стакана того же источника; нет его — mark позиции. */
export function liveMark(p: { demo?: boolean; mark?: number | null }, book: Src): number | null {
  const b = same(p, book) ? book!.bids[0]?.price : undefined, a = same(p, book) ? book!.asks[0]?.price : undefined;
  return b && a ? (b + a) / 2 : p.mark || null;
}

export function pnlOf(
  p: { side: string | null; size: number; entry: number | null; demo?: boolean; mark?: number | null; pnl?: number | null; taker?: number | null },
  book: Src,
): Pnl | null {
  if (p.entry == null || !p.size || (p.side !== "long" && p.side !== "short")) return null;
  const top = p.side === "long" ? book?.bids[0]?.price : book?.asks[0]?.price;
  const px = same(p, book) ? top || p.mark || null : p.demo ? p.mark || null : top || p.mark || null;
  const dir = p.side === "long" ? 1 : -1;
  const gross = px ? (px - p.entry) * p.size * dir : p.pnl;
  if (gross == null) return null;
  const exit = px || p.entry;
  const fee = (p.taker || 0) * p.size * (p.entry + exit);
  return { net: gross - fee, gross, fee, px: exit };
}

/** Что делает левый клик по уровню стакана. pick — «Торговля»: только цена в форму (как BookTape.pick окна);
 * иначе «Графики»: своя лимитка или Ctrl — снять, Shift — только TP/SL позиции (две стороны или нет позиции — отказ, N1), просто клик — лимитка. */
export function rungAct(pick: boolean, e: { mine: number; ctrl: boolean; shift: boolean; two: boolean; entry: boolean }) {
  if (pick) return "price" as const;
  if (e.mine || e.ctrl) return "cancel" as const;
  // N1: Shift — только TP/SL; без одной позиции открывающую лимитку не ставим
  if (e.shift) return e.two ? ("two" as const) : e.entry ? ("tpsl" as const) : ("none" as const);
  return "limit" as const;
}

// --- фиксированная сетка (DOM), как ladder.py recenter / grid_rows и chart.scrollLadder ---
const EDGE = 0.2; // лучшая цена ближе 20 % высоты к краю — сетка центруется заново
export type GridRow = Rung & { side: "ask" | "bid" | "spread" };

/** (лучший bid, лучший ask) — номера строк сетки. */
export function bestSlots(book: Book, tick: number): [number | null, number | null] {
  return [book.bids.length ? slot(book.bids[0].price, tick, false) : null, book.asks.length ? slot(book.asks[0].price, tick, true) : null];
}

/** Центр сетки из n строк: первый раз — середина спреда; дальше — только когда лучшая цена ушла за EDGE от края. */
export function recenter(center: number | null, n: number, bid: number | null, ask: number | null): number | null {
  const ref = [bid, ask].filter((s): s is number => s != null);
  if (!ref.length) return center;
  const lo = Math.min(...ref), hi = Math.max(...ref);
  const mid = Math.floor((lo + hi + 1) / 2); // сверху n/2 - 1 от центра, снизу n/2 — асков и бидов поровну
  if (center == null) return mid;
  const top = center + Math.floor(n / 2) - 1, bottom = center - Math.floor(n / 2);
  const margin = Math.max(1, Math.floor(n * EDGE));
  return hi > top - margin || lo < bottom + margin ? mid : center;
}

/** n строк сверху вниз вокруг center: ask (от лучшего ask), bid (до лучшего bid), spread — пустые тики между. */
export function gridRows(book: Book, tick: number, center: number, n: number): GridRow[] {
  const sizes = (side: Level[], up: boolean) => {
    const m = new Map<number, number>();
    for (const l of side) { const i = slot(l.price, tick, up); m.set(i, (m.get(i) || 0) + l.size); }
    return m;
  };
  const asks = sizes(book.asks, true), bids = sizes(book.bids, false);
  const [bid, ask] = bestSlots(book, tick);
  const dec = decimals(tick);
  const rows: GridRow[] = [];
  for (let i = center + Math.floor(n / 2) - 1; i > center - Math.floor(n / 2) - 1; i--) {
    const side = ask != null && i >= ask ? "ask" : bid != null && i <= bid ? "bid" : "spread";
    rows.push({ i, side, price: Number((i * tick).toFixed(dec)), size: (side === "ask" ? asks.get(i) : side === "bid" ? bids.get(i) : 0) || 0 });
  }
  return rows;
}

/** Строк сетки по высоте области (как BookTape.fitRows → chart.setLadderRows): чётно, не меньше 10. */
export const fitRows = (h: number, rowH: number) => { const n = Math.max(10, Math.floor(h / rowH)); return n - (n % 2); };

/** Колесо → строки сдвига: накопленная дельта (вверх — плюс, дороже); 120 единиц щелчка = 2 строки, как в окне. */
export function wheelRows(acc: number, deltaY: number, deltaMode: number): [rows: number, acc: number] {
  const a = acc - deltaY * (deltaMode === 1 ? 40 : deltaMode === 2 ? 800 : 1.2); // пиксели Chrome ~100 на щелчок → 120
  const n = Math.trunc(a / 60);
  return [n, a - n * 60];
}

/** Объём как в окне (chart.qty): 1.2m, 3.4k, 12.50, меньше 1 — три значащие без хвостовых нулей (0.003, не 0.00300). */
export const qty = (n: number) =>
  n >= 1e6 ? `${(n / 1e6).toFixed(2)}m` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : n >= 1 ? n.toFixed(2) : String(Number(n.toPrecision(3)));

/** Кластер объёма (ladder.add_trade окна): сделка ленты — в ближайшую строку сетки. */
export function addTrade(vol: Map<number, number>, price: number, size: number, tick: number) {
  const i = Math.round(price / tick);
  vol.set(i, (vol.get(i) || 0) + size);
}

/** Пинг и часы биржи в шапке стакана «Графиков» (BookTape.qml clockText); нет данных — "". */
export const clockText = (ping: number | null | undefined, clockMs: number | null | undefined, t: (k: "ldPing" | "ldClock") => string) =>
  [ping != null ? `${t("ldPing")} ${ping} ms` : "", clockMs != null ? `${t("ldClock")} ${clockMs > 0 ? "+" : ""}${clockMs} ms` : ""]
    .filter(Boolean).join("  ");

/** Цена как fmt.price окна ("%.10g" без экспоненты): 0.0683, 0.07699, 60427 — без хвостовых нулей. */
export const px10 = (v: number) => String(+v.toPrecision(10));
