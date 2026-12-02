// Превью ордера до отправки — то же, что preview.py (сверку делает tests/test_web_preview.py).
// Спецификация рынка — ответ ядра «lever» (spec). Чего биржа не дала — null, тогда и проверки нет.

export type Spec = {
  taker?: number | null;
  maker?: number | null;
  maxLeverage?: number | null;
  mmr?: number | null;
  minCoin?: number | null;
  minCost?: number | null;
  sizeStep?: number | null;
  priceStep?: number | null;
  hedge?: boolean | null;
  trigger?: string | null;
  cond?: Record<string, { how: "native" | "client" | "none"; triggers?: string[] }>;
};

export type PvErr = [key: "opMinCoin" | "opMinCost" | "opSizeStep" | "opPriceStep" | "opMaxLev" | "opNoFunds", v: number];
export type Preview = { notional: number | null; margin: number | null; fee: number | null; liq: number | null; errors: PvErr[]; big: boolean };

// Порог «крупного» — одно правило ядра (arbdesk.BIG_ORDER, приходит в hello), то же у окна (ревью N6).
// До hello — те же числа.
let BIG = { usd: 1000, share: 0.5 };
export const setBig = (b?: { usd?: number; share?: number } | null) => {
  if (b && b.usd! > 0 && b.share! > 0) BIG = { usd: b.usd!, share: b.share! };
};

/** Открытие связки (ревью F-04): номинал ноги ≥ порога — «крупный», карточка всегда, как Trader.openPair окна. */
export const bigUsd = (usd: number) => usd >= BIG.usd;

/** Как спросить быстрый ордер (стакан, клавиши, кнопки билета), ревью M6: крупный и клавиша без «в один клик» —
 * карточкой всегда (и demo, и «в один клик»); иначе demo и «в один клик» — сразу, LIVE — подтверждение LIVE. */
export const quickGate = (big: boolean, once: boolean, demo: boolean, oneClick: boolean): "card" | "go" | "live" =>
  big || once ? "card" : demo || oneClick ? "go" : "live";

/** Пять рабочих объёмов билета (USDT), как chart.setVols окна: ровно пять положительных чисел, иначе null. */
export const parseVols = (text: string): number[] | null => {
  const v = text.replace(/,/g, " ").split(/\s+/).filter(Boolean).map(Number);
  return v.length === 5 && v.every((x) => x > 0 && Number.isFinite(x)) ? v : null;
};
export const VOLS0 = [10, 25, 50, 100, 250];

const onStep = (v: number, step?: number | null) => {
  if (!step) return true;
  const n = v / step;
  return Math.abs(n - Math.round(n)) < 1e-6;
};

export function preview(side: "buy" | "sell", perp: boolean, px: number | null, qty: number | null, lev: number | null,
  spec: Spec | null, mode: string | null, avail: number | null, priceGiven = false, usdt: number | null = null): Preview {
  const s = spec || {};
  const out: Preview = { notional: null, margin: null, fee: null, liq: null, errors: [], big: false };
  if (!px || !qty || qty <= 0) {
    // цены нет (стакан не пришёл): «крупный» — по сумме в USDT; номинал неизвестен — карточка всегда (ревью F-03)
    if (usdt && usdt > 0) {
      const L = perp && lev ? lev : 1;
      out.big = usdt >= BIG.usd || !!((perp || side === "buy") && avail && (perp ? usdt / L : usdt) >= avail * BIG.share);
    } else if (qty && qty > 0) out.big = true;
    return out;
  }
  const L = perp && lev ? lev : 1;
  const notional = qty * px;
  const fee = notional * (s.taker || 0);
  const margin = notional / L;
  Object.assign(out, { notional, fee, margin });
  if (perp && s.mmr != null && mode === "isolated") {
    // кросс зависит от всего баланса — оценку не выдумываем
    const liq = side === "buy" ? px * (1 - 1 / L + s.mmr) : px * (1 + 1 / L - s.mmr);
    out.liq = Math.max(liq, 0);
  }
  const e = out.errors;
  if (s.minCoin && qty < s.minCoin - 1e-12) e.push(["opMinCoin", s.minCoin]);
  if (s.minCost && notional < s.minCost) e.push(["opMinCost", s.minCost]);
  if (!onStep(qty, s.sizeStep)) e.push(["opSizeStep", s.sizeStep!]);
  if (priceGiven && !onStep(px, s.priceStep)) e.push(["opPriceStep", s.priceStep!]);
  if (perp && s.maxLeverage && L > s.maxLeverage) e.push(["opMaxLev", s.maxLeverage]);
  const money = perp || side === "buy";
  const need = money ? margin + fee : qty;
  if (avail != null && need > avail * (1 + 1e-9)) e.push(["opNoFunds", avail]);
  const ref = money ? avail : avail != null ? avail * px : null;
  out.big = notional >= BIG.usd || !!(ref && (perp ? margin : notional) >= ref * BIG.share);
  return out;
}

/** Цена для «крупного» у условного ордера формы (ревью F-04), как cond_ref окна: стоп-вход — лимит после срабатывания,
 * иначе триггер; OCO — бо́льшая из двух цен (номинал не меньше). */
export const condRef = (type: string, trig: number | null, price: number | null, tp: number | null, stop: number | null) =>
  type === "stop" ? price || trig : Math.max(tp || 0, stop || 0) || null;

/** Сколько можно открыть на фьючерсах: маржа + комиссия входа укладываются в свободные USDT. */
export const maxNotional = (free: number, lev: number | null, taker: number | null | undefined) => {
  const L = lev || 1;
  return (free * L) / (1 + L * (taker || 0));
};

/** TP/SL по ROE (PnL к марже, %): цена = вход × (1 ± ROE / 100 / плечо); лонг TP выше входа, SL ниже. */
export const tpslFromRoe = (side: "buy" | "sell", entry: number, roe: number, lev: number | null, leg: "tp" | "sl") => {
  const move = Math.abs(roe) / 100 / (lev || 1);
  return (side === "buy") === (leg === "tp") ? entry * (1 + move) : entry * (1 - move);
};

/** Вниз до d знаков без хвостовых нулей — как terminal._cut окна: доля доступного не превысит баланс. */
export const cut = (x: number, d: number) => {
  const s = (Math.floor(x * 10 ** d + 1e-9) / 10 ** d).toFixed(d);
  return d ? s.replace(/0+$/, "").replace(/\.$/, "") : s;
};
/** «Доступно» формы как в окне (terminal._avail): одно число в своей валюте; счёта ещё нет — «—». */
export const availText = (cap: number | null, cur: string) => (cap == null ? "—" : `${cut(cap, cur === "USDT" ? 2 : 6)} ${cur}`);
