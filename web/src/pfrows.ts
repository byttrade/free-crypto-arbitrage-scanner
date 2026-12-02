// Строки таблицы монет «Портфеля» — как venue_coins / merge окна, V-07.
export type Mkt = "all" | "spot" | "fut";
export type PfCoin = {
  coin: string; spot: number; fut: number; amount: number; usd: number | null;
  free: number | null; used: number | null; price: number | null; chg24: number | null;
  spotFree?: number; spotUsed?: number; futFree?: number; futUsed?: number;
};
export type PfRow = {
  coin: string; amount: number; spotAmt: number; free: number | null; used: number | null; price: number | null;
  usd: number | null; chg: number | null; venue: string; parts: { venue: string; amount: number; usd: number | null }[];
};

/** Монеты биржи на рынке mkt; свободно / в ордерах — своего счёта (spotFree…), без них — только если монета целиком на нём. */
export function venueCoins(v: { venue: string; coins: PfCoin[] }, mkt: Mkt): PfRow[] {
  const out: PfRow[] = [];
  for (const c of v.coins) {
    const amt = mkt === "all" ? c.amount : c[mkt] || 0;
    if (!amt) continue;
    const whole = mkt === "all" || !c[mkt === "spot" ? "fut" : "spot"];
    const own = mkt !== "all" && `${mkt}Free` in c;
    const part = (k: "free" | "used") => own ? (c[`${mkt as "spot" | "fut"}${k === "free" ? "Free" : "Used"}`] ?? null) : whole ? c[k] : null;
    const usd = c.price == null ? null : amt * c.price;
    out.push({ coin: c.coin, amount: amt, spotAmt: c.spot || 0, free: part("free"), used: part("used"), price: c.price, usd,
      chg: c.chg24, venue: v.venue, parts: [{ venue: v.venue, amount: amt, usd }] });
  }
  return out;
}

/** «Все биржи»: монета через все биржи, разбивка по биржам (больше — первой); сумма без цены у части — нет суммы. */
export function mergeVenues(venues: { venue: string; coins: PfCoin[] }[], mkt: Mkt): PfRow[] {
  const by = new Map<string, PfRow[]>();
  for (const v of venues) for (const r of venueCoins(v, mkt)) by.set(r.coin, [...(by.get(r.coin) || []), r]);
  return [...by.entries()].map(([coin, parts]) => {
    parts.sort((a, b) => (b.usd || 0) - (a.usd || 0));
    const total = (k: "free" | "used" | "usd") => parts.some((r) => r[k] == null) ? null : parts.reduce((s, r) => s + (r[k] as number), 0);
    return { coin, amount: parts.reduce((s, r) => s + r.amount, 0), spotAmt: parts.reduce((s, r) => s + r.spotAmt, 0),
      free: total("free"), used: total("used"), usd: total("usd"),
      price: parts.find((r) => r.price != null)?.price ?? null, chg: parts.find((r) => r.chg != null)?.chg ?? null,
      venue: parts[0].venue, parts: parts.map((r) => r.parts[0]) };
  });
}

/** FV-19: как _liq окна (pfview.py) — ликвидация дальше 1000 % пишется «>1000%», а не «92195.2%». */
export const liqText = (d: number | null | undefined) => (d == null ? "—" : d >= 1000 ? ">1000%" : `${d.toFixed(1)}%`);

/** FV-17: блок «Портфеля» на целое число строк (заголовок 30 + шапка 30 + строки по 34), как rowsH в PortfolioView.qml. */
export const rowsH = (n: number, cap: number) => 60 + 34 * Math.max(1, Math.min(n, Math.floor((cap - 60) / 34)));

/** Высоты блоков экспозиции и позиций, как у окна: доли страницы и места под монетами (не меньше трёх строк). */
export function pfBlocks(pageH: number, headBottom: number, nExpo: number, nPos: number) {
  const spare = Math.max(150, pageH - headBottom - 10 - 32 - 3 * 34);
  return { expo: rowsH(nExpo, Math.min(pageH * 0.3, spare * 0.4)), pos: rowsH(nPos, Math.min(pageH * 0.4, spare * 0.6)) };
}
