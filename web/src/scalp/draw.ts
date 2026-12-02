// Рисование панелей формы «Скальпинг» на <canvas> (scalp.md §5: без React-перерисовки на сообщение).
// Каждая панель — свой canvas и свой флаг «грязно»: лента на 10 Гц не перерисовывает кластеры.
import { qty, tickText } from "../ladder";
import { COL_HEAD, COL_W, ROW_H, TAPE_ROW, colX, rowIdx, rowY, visibleCols } from "./layout";
import { GONE_MS, type FlowState } from "./flow";

export type Pal = { bg: string; line: string; text: string; muted: string; bid: string; ask: string; bidA: (a: number) => string;
  askA: (a: number) => string; dens: string; densA: (a: number) => string; own: string; font: string; mono: string };
export type View = { center: number; rows: number; row: number; lang: string };
export type Own = { price: number; side: string; size: number | null }[];
export type PosMark = { entry: number; side: string } | null;

const px = (v: number, row: number, lang: string) => tickText(v, row, lang) ?? String(+v.toPrecision(10));

/** Подготовить canvas под размер и плотность пикселей; вернуть контекст в CSS-пикселях. */
export function fit(c: HTMLCanvasElement, w: number, h: number): CanvasRenderingContext2D {
  const r = window.devicePixelRatio || 1;
  const W = Math.round(w * r), H = Math.round(h * r);
  if (c.width !== W || c.height !== H) {
    c.width = W;
    c.height = H;
    c.style.width = `${w}px`;
    c.style.height = `${h}px`;
  }
  const g = c.getContext("2d")!;
  g.setTransform(r, 0, 0, r, 0, 0);
  return g;
}

function head(g: CanvasRenderingContext2D, w: number, p: Pal) {
  g.fillStyle = p.bg;
  g.fillRect(0, 0, w, COL_HEAD);
  g.fillStyle = p.line;
  g.fillRect(0, COL_HEAD - 1, w, 1);
}

const hhmm = (t: number, sec: boolean) => {
  const d = new Date(t);
  const z = (n: number) => String(n).padStart(2, "0");
  return `${z(d.getHours())}:${z(d.getMinutes())}${sec ? `:${z(d.getSeconds())}` : ""}`;
};

export function drawClusters(g: CanvasRenderingContext2D, w: number, h: number, s: FlowState, v: View, p: Pal, cols: number) {
  g.fillStyle = p.bg;
  g.fillRect(0, 0, w, h);
  head(g, w, p);
  if (!s.row) return;
  const times = visibleCols([...s.cols.keys()].sort((a, b) => a - b), cols);
  const top = v.center + Math.floor(v.rows / 2) - 1, bot = top - v.rows + 1;
  const grid: Map<number, [number, number]>[] = [];
  let max = 0;
  for (const t of times) {
    const m = new Map<number, [number, number]>();
    s.cells.get(t)?.forEach((ba, price) => {
      const i = rowIdx(price, s.row!);
      if (i < bot || i > top) return;
      m.set(i, ba);
      max = Math.max(max, ba[0] + ba[1]);
    });
    grid.push(m);
  }
  const sec = s.tf.endsWith("s");
  g.textBaseline = "middle";
  g.textAlign = "center";
  times.forEach((t, k) => {
    const x = colX(k, times.length, w);
    const c = s.cols.get(t)!;
    g.font = `10px ${p.mono}`;
    g.fillStyle = c.partial ? p.muted : p.text;
    g.fillText(hhmm(t, sec) + (c.partial ? "*" : ""), x + COL_W / 2, 9);
    g.fillStyle = c.d >= 0 ? p.bid : p.ask;
    g.fillText((c.d >= 0 ? "+" : "−") + qty(Math.abs(c.d)), x + COL_W / 2, 22);
    let pocI: number | null = null, pocV = 0;
    grid[k].forEach(([b, a], i) => {
      const y = rowY(i, v.center, v.rows);
      const vol = b + a;
      if (vol > pocV) { pocV = vol; pocI = i; }
      g.fillStyle = (b >= a ? p.bidA : p.askA)(0.12 + 0.6 * (max ? vol / max : 0));
      g.fillRect(x + 1, y + 1, COL_W - 2, ROW_H - 1);
      g.fillStyle = p.text;
      g.fillText(qty(vol), x + COL_W / 2, y + ROW_H / 2 + 0.5);
    });
    if (pocI != null) {
      g.strokeStyle = p.text;
      g.lineWidth = 1;
      g.strokeRect(x + 1.5, rowY(pocI, v.center, v.rows) + 1.5, COL_W - 3, ROW_H - 2);
    }
    g.fillStyle = p.line;
    g.fillRect(x, COL_HEAD, 1, h - COL_HEAD);
  });
}

export function drawProfile(g: CanvasRenderingContext2D, w: number, h: number, s: FlowState, v: View, p: Pal, tx: (k: "poc") => string) {
  g.fillStyle = p.bg;
  g.fillRect(0, 0, w, h);
  head(g, w, p);
  const pr = s.prof;
  g.font = `10px ${p.mono}`;
  g.textBaseline = "middle";
  g.textAlign = "center";
  g.fillStyle = p.muted;
  g.fillText(pr?.poc != null ? `${tx("poc")} ${px(pr.poc, v.row, v.lang)}` : tx("poc"), w / 2, 16);
  if (!pr) return;
  const top = v.center + Math.floor(v.rows / 2) - 1, bot = top - v.rows + 1;
  const rows = new Map<number, [number, number]>();
  let max = 0;
  pr.rows.forEach(([b, a], price) => {
    const i = rowIdx(price, pr.row);
    if (i < bot || i > top) return;
    const cur = rows.get(i) || [0, 0];
    cur[0] += b;
    cur[1] += a;
    rows.set(i, cur);
  });
  rows.forEach(([b, a]) => (max = Math.max(max, b + a)));
  const poc = pr.poc != null ? rowIdx(pr.poc, pr.row) : null;
  const vah = pr.vah != null ? rowIdx(pr.vah, pr.row) : null, val = pr.val != null ? rowIdx(pr.val, pr.row) : null;
  if (vah != null && val != null) {
    const y1 = rowY(Math.min(vah, top), v.center, v.rows), y2 = rowY(Math.max(val, bot), v.center, v.rows) + ROW_H;
    if (y2 > y1) {
      g.fillStyle = p.densA(0.06);
      g.fillRect(0, y1, w, y2 - y1);
    }
  }
  rows.forEach(([b, a], i) => {
    const y = rowY(i, v.center, v.rows);
    const bw = max ? (b / max) * (w - 4) : 0, aw = max ? (a / max) * (w - 4) : 0;
    g.fillStyle = p.bidA(0.55);
    g.fillRect(2, y + 2, bw, ROW_H - 3);
    g.fillStyle = p.askA(0.55);
    g.fillRect(2 + bw, y + 2, aw, ROW_H - 3);
    if (i === poc) {
      g.strokeStyle = p.dens;
      g.strokeRect(1.5, y + 1.5, w - 3, ROW_H - 2);
    }
  });
}

/** Колонки стакана: свои ордера | цена | объём. */
export const ladderCols = (w: number) => {
  const own = 44, price = Math.round((w - own) * 0.46);
  return { own, price, size: w - own - price };
};

export function drawLadder(g: CanvasRenderingContext2D, w: number, h: number, s: FlowState, v: View, p: Pal,
  own: Own, pos: PosMark, tx: (k: "price" | "size") => string, now: number) {
  g.fillStyle = p.bg;
  g.fillRect(0, 0, w, h);
  head(g, w, p);
  const c = ladderCols(w);
  g.font = `11px ${p.mono}`;
  g.textBaseline = "middle";
  g.fillStyle = p.muted;
  g.textAlign = "center";
  g.fillText(tx("price"), c.own + c.price / 2, 16);
  g.fillText(tx("size"), c.own + c.price + c.size / 2, 16);
  if (!v.row) return;
  const rows = bookRows(s, v.row);
  let bidTop: number | null = null, askBot: number | null = null, max = 0;
  rows.forEach(([b, a], i) => {
    if (b > 0 && (bidTop == null || i > bidTop)) bidTop = i;
    if (a > 0 && (askBot == null || i < askBot)) askBot = i;
    max = Math.max(max, b, a);
  });
  const dens = new Map<number, { side: string; x?: number; usdt: number; alpha: number }>();
  s.dens.forEach((d) => dens.set(rowIdx(d.p, v.row), { side: d.side, x: d.x, usdt: d.usdt, alpha: 1 }));
  for (const d of s.gone) {
    const left = 1 - (now - d.at) / GONE_MS; // гаснет за GONE_MS
    const i = rowIdx(d.p, v.row);
    if (left > 0 && !dens.has(i)) dens.set(i, { side: d.side, usdt: 0, alpha: left });
  }
  const mine = new Map<number, { side: string; size: number }>();
  for (const o of own) {
    const i = rowIdx(o.price, v.row);
    const m = mine.get(i) || { side: o.side, size: 0 };
    m.size += o.size || 0;
    mine.set(i, m);
  }
  const posRow = pos ? rowIdx(pos.entry, v.row) : null;
  for (let k = 0; k < v.rows; k++) {
    const i = v.center + Math.floor(v.rows / 2) - 1 - k;
    const y = COL_HEAD + k * ROW_H;
    const [b, a] = rows.get(i) || [0, 0];
    const zone = askBot != null && i >= askBot ? "ask" : bidTop != null && i <= bidTop ? "bid" : "";
    if (zone) {
      g.fillStyle = (zone === "ask" ? p.askA : p.bidA)(0.06);
      g.fillRect(c.own, y, w - c.own, ROW_H);
    }
    const d = dens.get(i);
    if (d) {
      g.fillStyle = p.densA(0.35 * d.alpha);
      g.fillRect(c.own, y, w - c.own, ROW_H);
      g.strokeStyle = p.densA(d.alpha);
      g.strokeRect(c.own + 0.5, y + 0.5, w - c.own - 1, ROW_H - 1);
    }
    const q = a > 0 ? a : b;
    if (q > 0) {
      g.fillStyle = (a > 0 ? p.askA : p.bidA)(0.35);
      g.fillRect(c.own + c.price, y + 1, (q / (max || 1)) * (c.size - 2), ROW_H - 2);
      g.fillStyle = p.text;
      g.textAlign = "right";
      g.fillText(qty(q), w - 4, y + ROW_H / 2 + 0.5);
    }
    g.fillStyle = zone === "ask" ? p.ask : zone === "bid" ? p.bid : p.muted;
    g.textAlign = "right";
    g.fillText(px(i * v.row, v.row, v.lang), c.own + c.price - 4, y + ROW_H / 2 + 0.5);
    if (d?.x && d.alpha === 1) {
      g.fillStyle = p.dens;
      g.textAlign = "left";
      g.fillText(`×${Math.round(d.x)}`, c.own + c.price + 2, y + ROW_H / 2 + 0.5);
    }
    const m = mine.get(i);
    if (m) {
      g.fillStyle = m.side === "buy" ? p.bid : p.ask;
      g.fillRect(1, y + 1, c.own - 2, ROW_H - 2);
      g.fillStyle = p.bg;
      g.textAlign = "center";
      g.fillText(m.size ? qty(m.size) : "•", c.own / 2, y + ROW_H / 2 + 0.5);
    }
    if (i === posRow && pos) {
      g.fillStyle = pos.side === "long" ? p.bid : p.ask;
      g.fillRect(c.own, y + ROW_H - 2, w - c.own, 2);
    }
  }
  g.fillStyle = p.line;
  g.fillRect(c.own, COL_HEAD, 1, h - COL_HEAD);
}

export function drawTape(g: CanvasRenderingContext2D, w: number, h: number, s: FlowState, p: Pal,
  tx: (k: "time" | "price" | "qty") => string, row: number, lang: string) {
  g.fillStyle = p.bg;
  g.fillRect(0, 0, w, h);
  head(g, w, p);
  g.font = `11px ${p.mono}`;
  g.textBaseline = "middle";
  const c2 = Math.round(w * 0.7);
  g.fillStyle = p.muted;
  g.textAlign = "left";
  g.fillText(tx("time"), 4, 16);
  g.textAlign = "right";
  g.fillText(tx("price"), c2 - 4, 16);
  g.fillText("USDT", w - 4, 16);
  const n = Math.min(s.tape.length, Math.floor((h - COL_HEAD) / TAPE_ROW));
  for (let k = 0; k < n; k++) {
    const tr = s.tape[s.tape.length - 1 - k];
    const y = COL_HEAD + k * TAPE_ROW;
    const buy = tr.side === "buy";
    if (tr.big) {
      g.fillStyle = (buy ? p.bidA : p.askA)(0.3);
      g.fillRect(0, y, w, TAPE_ROW);
    }
    g.fillStyle = buy ? p.bid : p.ask;
    g.textAlign = "left";
    g.fillText(hhmm(tr.t, true), 4, y + TAPE_ROW / 2 + 0.5);
    g.textAlign = "right";
    g.fillText(px(tr.p, row, lang), c2 - 4, y + TAPE_ROW / 2 + 0.5);
    g.fillText(qty(tr.usdt) + (tr.n > 1 ? `·${tr.n}` : ""), w - 4, y + TAPE_ROW / 2 + 0.5);
  }
}

/** Стакан по рядам оси: номер ряда → [объём bid, объём ask] (база); ряд = row (rowTicks × tick). */
export function bookRows(s: FlowState, row: number): Map<number, [number, number]> {
  const out = new Map<number, [number, number]>();
  const add = (p: number, q: number, k: 0 | 1) => {
    const i = rowIdx(p, row);
    const v = out.get(i) || [0, 0];
    v[k] += q;
    out.set(i, v);
  };
  s.bids.forEach((q, p) => add(p, q, 0));
  s.asks.forEach((q, p) => add(p, q, 1));
  return out;
}
