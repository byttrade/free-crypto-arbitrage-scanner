// «Стаканы ног» на «Спредах»: общая логика окна и веба (legbooks.py — то же самое, сверка
// tests/test_legbooks.py через node). Ордер — обычный place ядра: risk.check, integrity, client_id — там.

type Level = { price: number; size: number };

/** Спред на объём по живым стаканам: купить на usd по ask ноги покупки, продать те же монеты по bid ноги продажи.
 *  null — стакана не хватает. */
export function bookExecPct(asks: Level[], bids: Level[], usd: number): number | null {
  if (!(usd > 0)) return null;
  let left = usd;
  let qty = 0;
  for (const l of asks) {
    const take = Math.min(left, l.price * l.size);
    qty += take / l.price;
    left -= take;
    if (left <= 1e-9) break;
  }
  if (left > 1e-9 || qty <= 0) return null;
  let rest = qty;
  let got = 0;
  for (const l of bids) {
    const take = Math.min(rest, l.size);
    got += take * l.price;
    rest -= take;
    if (rest <= 1e-12) break;
  }
  return rest > 1e-12 ? null : ((got - usd) / usd) * 100;
}

export type Fee = { maker?: number | null; taker?: number | null };

/** Экономия лимитками (maker) против рынка (taker) на обеих ногах за вход на usd, USDT. Не знаем ставку — null. */
export function feeSave(buy: Fee, sell: Fee, usd: number): number | null {
  const legs = [buy, sell];
  if (legs.some((f) => f.maker == null || f.taker == null)) return null;
  return legs.reduce((s, f) => s + (f.taker! - f.maker!) * usd, 0);
}

/** Ставка в процентах: 0.0002 → "0.020%", нет — "—". */
export const feePct = (x: number | null | undefined) => (x == null ? "—" : `${(x * 100).toFixed(3)}%`);

/** Клик по уровню ноги: своя лимитка, Ctrl или средняя кнопка — снять; иначе — лимитка этой ноги по цене уровня. */
export const legAct = (e: { own: boolean; ctrl: boolean; middle: boolean }) => (e.own || e.ctrl || e.middle ? "cancel" : "limit");

/** Строк на сторону стакана ноги по высоте области: половина без строки спреда, не меньше 3. */
export const perSide = (h: number, rowH: number) => Math.max(1, Math.floor((h - rowH) / 2 / rowH));

/** Что биржа делает с post-only, который забрал бы ликвидность (bytx, по докам биржи) — ключ подписи. */
export const poNote = (mode: string | null | undefined) =>
  mode === "reject" ? "lbPoReject" as const : mode === "cancel" ? "lbPoCancel" as const : "lbPoNone" as const;
