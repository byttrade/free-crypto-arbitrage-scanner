// Ключ билета и «свои» на открытом стакане — как окно (chart.my_orders/my_positions, trading.pick_key): несколько
// открытых ключей на бирже — только выбранный явно; ордера и позиции — только этого ключа (ревью H2).
type Where = { venue: string; symbol: string; kind: string };
type Keyed = { keyId: string; venue: string; symbol: string; kind: string };

export function pickKey<K extends { id: string; venue: string; locked?: boolean }>(keys: K[], venue: string, chosen: string): K | undefined {
  const mine = keys.filter((k) => k.venue === venue && !k.locked);
  return mine.length === 1 ? mine[0] : mine.find((k) => k.id === chosen);
}

export function mine<P extends Keyed & { size: number }, O extends Keyed>(positions: P[], orders: O[], keyId: string | undefined, t: Where) {
  const at = (x: Keyed) => !!keyId && x.keyId === keyId && x.venue === t.venue && x.symbol === t.symbol && x.kind === t.kind;
  const pos = positions.filter((p) => at(p) && p.size > 0);
  // hedge: и лонг, и шорт — для X/H и Shift+клика сторону молча не выбираем
  return { pos, orders: orders.filter(at), one: pos.length === 1 ? pos[0] : undefined };
}

/** Нижняя панель «Торговли» — строки только ключа билета на его бирже, как в окне (terminal._lists, ревью M10). */
export const ofKey = <R extends { keyId: string; venue: string }>(rows: R[], keyId: string | undefined, venue: string): R[] =>
  rows.filter((r) => !!keyId && r.keyId === keyId && r.venue === venue);

/** «Развернуть» (ревью M10): только открытая монета и только one-way — режим счёта знаем по ней; в hedge у сторон свои позиции. */
export const canReverse = (p: { venue: string; symbol: string; kind: string }, t: Where, hedge: boolean | null | undefined) =>
  p.kind === "perp" && p.venue === t.venue && p.symbol === t.symbol && hedge === false;

/** «Снять все» (ревью M10): ордера ключа билета на этом рынке — по монете или по всем монетам. */
export const cancelScope = <R extends Keyed>(orders: R[], keyId: string | undefined, t: Where, all: boolean): R[] =>
  ofKey(orders, keyId, t.venue).filter((o) => o.kind === t.kind && (all || o.symbol === t.symbol));

/** FV-06: открытый символ сверху, остальные в прежнем порядке — как terminal._lists окна (sorted по symbol != target). */
export const hereFirst = <R extends { symbol: string }>(rows: R[], symbol: string): R[] =>
  [...rows.filter((r) => r.symbol === symbol), ...rows.filter((r) => r.symbol !== symbol)];
