import { type PointerEvent as ReactPointerEvent } from "react";
import { fix, useI18n } from "./i18n";
import { pnlOf, qty, tickText } from "./ladder";
import type { LivePos, OrderBook, TapeTrade, VenueId } from "./types";
import { VENUE_LABEL } from "./types";

export type LegPick = {
  role: "buy" | "sell";
  side: "ask" | "bid";
  venue: string;
  symbol: string;
  kind: "spot" | "perp";
  price: number;
  size: number;
  quote?: number;
  quoteCcy?: "USDT" | "USD";
};

export const pnlText = (n: number | null | undefined) => (n == null ? "—" : `${n >= 0 ? "+" : "−"}${fix(Math.abs(n))}`);

/** PnL позиции за вычетом taker на вход и выход; в подсказке — до комиссий, комиссии и цена выхода. */
export function PnlText({ row, book, className = "" }: { row: LivePos; book: OrderBook | null | undefined; className?: string }) {
  const { t } = useI18n();
  const p = pnlOf(row, book);
  const title = p
    ? `${t("pnlHint", { gross: pnlText(p.gross), fee: p.fee.toFixed(2), px: price(p.px) })}${row.demo ? `\n${t("pnlDemo")}` : ""}`
    : undefined;
  return <b className={`${className} ${(p?.net ?? 0) >= 0 ? "pos" : "neg"}`} data-tip={title}>{pnlText(p?.net)}</b>;
}

export const QUOTE_CHIPS = [10, 25, 50, 100, 250, 500, 1000];
export const GROUPS = [1, 5, 10, 50];

/** Шаг стакана в тиках: на рынках с мелким тиком (HTX) стакан без группировки почти пустой. */
export function GroupPick({ value, onChange }: { value: number; onChange: (n: number) => void }) {
  const { t } = useI18n();
  // шаг стакана — сегментом над стаканом, как BookTape.qml
  return (
    <div className="seg group-pick" data-tip={t("groupHint")} aria-label={t("groupHint")}>
      {GROUPS.map((g) => <button key={g} type="button" className={g === value ? "on" : ""} onClick={() => onChange(g)}>×{g}</button>)}
    </div>
  );
}

export function Venue({ id }: { id: string }) {
  const name = VENUE_LABEL[id as VenueId] || id;
  return (
    <span className="venue">
      <img src={`/logos/${id}.svg`} alt="" />
      <span className="venue-name">{name}</span>
    </span>
  );
}

export function price(n: number) {
  if (n >= 1000) return fix(n);
  if (n >= 1) return n.toFixed(4);
  if (n >= 0.01) return n.toFixed(5);
  return n.toPrecision(4);
}

export function Tape({
  trades,
  title,
  onDrag,
  tick = null,
}: {
  trades: TapeTrade[];
  title: string;
  onDrag: (e: ReactPointerEvent) => void;
  tick?: number | null;
}) {
  const { lang, t } = useI18n();
  return (
    <div className="tape-box">
      <button type="button" className="tape-grip" onPointerDown={onDrag} data-tip={t("dragTape")}>
        <i />
        {title}
      </button>
      {/* FV-05: как лента окна — без строки заголовков; цена с шагом монеты, объём в формате окна */}
      <div className="tape">
        {trades.slice(-80).reverse().map((trade, i) => (
          <div key={`${trade.ts}-${trade.price}-${trade.size}-${i}`}>
            <span className="muted">{trade.ts ? new Date(trade.ts).toLocaleTimeString(lang === "ru" ? "ru-RU" : "en-GB", { hour12: false }) : ""}</span>
            <span className={trade.side === "buy" ? "pos" : "neg"}>{tickText(trade.price, tick, lang) ?? price(trade.price)}</span>
            <span>{qty(trade.size)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
