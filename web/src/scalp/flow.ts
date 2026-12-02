// Состояние формы «Скальпинг» из сообщений ядра flow.* (docs/contracts/scalp.md §4): применяем снимки и diff,
// проверяем seq. Без React — рисование берёт состояние на кадре. Чистые функции — tests/scalp.check.ts.

export type Col = { t: number; b: number; a: number; d: number; cvd: number; n: number; partial?: boolean };
export type Trade = { t: number; p: number; q: number; usdt: number; side: "buy" | "sell"; n: number; big?: boolean };
export type Dens = { id: string; side: "bid" | "ask"; p: number; q: number; usdt: number; x?: number; distPct?: number; ageMs: number;
  state: "live" | "eaten" | "pulled" | "gone"; ate?: number };
export type Gone = Dens & { at: number };
export type Speed = { v1: number; v10: number; avg: number; buyPct: number; tps: number };
export type Rule = { minUsdt: number; mult: number; minAgeMs: number; src: string };

export type FlowState = {
  seq: number;
  tick: number | null;
  depthGot: number;
  bids: Map<number, number>;
  asks: Map<number, number>;
  tf: string;
  row: number | null;
  keep: number;
  cols: Map<number, Col>;
  cells: Map<number, Map<number, [number, number]>>; // t столбца → цена ряда → [b, a]
  prof: { from: number; row: number; rows: Map<number, [number, number]>; poc: number | null; vah: number | null; val: number | null } | null;
  tape: Trade[]; // новые в конце
  dropped: number;
  dens: Map<string, Dens>;
  gone: Gone[]; // съеденные/снятые — гаснут на экране GONE_MS
  rule: Rule | null;
  speed: Speed | null;
  err: { code: string; text: string } | null;
  dirty: Set<"book" | "clusters" | "profile" | "tape" | "dens" | "speed" | "err">;
};

export const TAPE_KEEP = 300;
export const GONE_MS = 1500;

export const empty = (keep = 60): FlowState => ({
  seq: 0, tick: null, depthGot: 0, bids: new Map(), asks: new Map(), tf: "", row: null, keep, cols: new Map(), cells: new Map(),
  prof: null, tape: [], dropped: 0, dens: new Map(), gone: [], rule: null, speed: null, err: null, dirty: new Set(),
});

/** Звуки из потока (§7.3): крупная сделка, съеденная и снятая плотность. */
export type FlowEvent = "bigTrade" | "densEaten" | "densPulled";
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Msg = Record<string, any>;

const setLv = (m: Map<number, number>, lv: [number, number][]) => {
  for (const [p, q] of lv) {
    if (q > 0) m.set(p, q);
    else m.delete(p);
  }
};

/** Применить сообщение. gap — пропуск seq: клиенту послать flow.resync (данные diff до полного снимка неточны). */
export function apply(s: FlowState, m: Msg, now = Date.now()): { gap: boolean; events: FlowEvent[] } {
  const events: FlowEvent[] = [];
  let gap = false;
  if (typeof m.seq === "number") {
    gap = s.seq > 0 && m.seq !== s.seq + 1;
    s.seq = m.seq;
  }
  switch (m.type) {
    case "flow.book":
      if (m.full) {
        s.bids.clear();
        s.asks.clear();
        if (m.tick) s.tick = m.tick;
        s.depthGot = m.depthGot ?? s.depthGot;
      }
      setLv(s.bids, m.bids || []);
      setLv(s.asks, m.asks || []);
      s.dirty.add("book");
      break;
    case "flow.clusters": {
      if (m.full) {
        s.cols.clear();
        s.cells.clear();
        s.tf = m.tf ?? s.tf;
        s.row = m.row ?? s.row;
      }
      for (const c of (m.cols || []) as Col[]) s.cols.set(c.t, c);
      for (const [t, p, b, a] of (m.cells || []) as [number, number, number, number][]) {
        let col = s.cells.get(t);
        if (!col) s.cells.set(t, (col = new Map()));
        col.set(p, [b, a]);
      }
      // столбцы старше keepCols ядро выбросило — у себя тоже
      if (s.cols.size > s.keep) {
        const old = [...s.cols.keys()].sort((x, y) => x - y).slice(0, s.cols.size - s.keep);
        old.forEach((t) => { s.cols.delete(t); s.cells.delete(t); });
      }
      s.dirty.add("clusters");
      break;
    }
    case "flow.profile": {
      if (m.full || !s.prof) s.prof = { from: m.from, row: m.row, rows: new Map(), poc: null, vah: null, val: null };
      const pr = s.prof;
      pr.from = m.from ?? pr.from;
      pr.row = m.row ?? pr.row;
      for (const [p, b, a] of (m.rows || []) as [number, number, number][]) {
        if (b > 0 || a > 0) pr.rows.set(p, [b, a]);
        else pr.rows.delete(p);
      }
      pr.poc = m.poc ?? null;
      pr.vah = m.vah ?? null;
      pr.val = m.val ?? null;
      s.dirty.add("profile");
      break;
    }
    case "flow.tape": {
      const add = (m.trades || []) as Trade[];
      if (add.some((x) => x.big)) events.push("bigTrade");
      s.tape.push(...add);
      if (s.tape.length > TAPE_KEEP) s.tape.splice(0, s.tape.length - TAPE_KEEP);
      s.dropped += m.dropped || 0;
      s.dirty.add("tape");
      break;
    }
    case "flow.dens":
      if (m.full) {
        s.dens.clear();
        if (m.rule) s.rule = m.rule;
      }
      for (const it of (m.items || []) as Dens[]) {
        if (it.state === "live") s.dens.set(it.id, it);
        else if (it.state === "gone") s.dens.delete(it.id); // ушла под выросший порог — молча, без события и звука
        else {
          const was = s.dens.get(it.id);
          s.dens.delete(it.id);
          s.gone.push({ ...was, ...it, at: now } as Gone);
          events.push(it.state === "eaten" ? "densEaten" : "densPulled");
        }
      }
      s.dirty.add("dens");
      break;
    case "flow.speed":
      s.speed = { v1: m.v1, v10: m.v10, avg: m.avg, buyPct: m.buyPct, tps: m.tps };
      s.dirty.add("speed");
      break;
    case "flow.err":
      s.err = { code: m.code, text: m.text };
      s.dirty.add("err");
      return { gap, events };
  }
  if (s.err && m.type !== "flow.err") {
    s.err = null; // stale снимается следующим сообщением с данными (§3.3)
    s.dirty.add("err");
  }
  return { gap, events };
}

/** Убрать погасшие плотности; true — что-то ушло (перерисовать). */
export function fade(s: FlowState, now = Date.now()): boolean {
  const n = s.gone.length;
  s.gone = s.gone.filter((g) => now - g.at < GONE_MS);
  return s.gone.length !== n;
}

/** Лучшие цены. */
export function best(s: FlowState): { bid: number | null; ask: number | null } {
  let bid: number | null = null, ask: number | null = null;
  s.bids.forEach((_, p) => { if (bid == null || p > bid) bid = p; });
  s.asks.forEach((_, p) => { if (ask == null || p < ask) ask = p; });
  return { bid, ask };
}
