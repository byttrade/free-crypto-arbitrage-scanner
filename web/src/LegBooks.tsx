import { useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { MiniCharts } from "./Chart";
import { CloseButtons } from "./App";
import { GroupPick, PnlText, QUOTE_CHIPS, Venue, price } from "./Dom";
import { useI18n } from "./i18n";
import { bookTick, onRung, qty, tickLadder, tickText } from "./ladder";
import { bookExecPct, feePct, feeSave, legAct, perSide, poNote } from "./legbook";
import { mine, pickKey } from "./mine";
import type { KeyRow } from "./Keys";
import type { LiveOrder, LivePos, OrderBook, TapeTrade, VenueId } from "./types";
import { VENUE_LABEL } from "./types";

// «Стаканы ног» на «Спредах» — как LegBooks.qml окна: графики ног, два стакана с лентой и позицией ноги,
// строки «спред на объём» и комиссии мейкер/тейкер. Клик по цене — лимитка этой ноги (place ядра).
export type Leg = { venue: string; symbol: string; kind: "spot" | "perp"; base: string };
export type LegCoin = { venue: string; maker?: number | null; taker?: number | null; postOnly?: string | null };
const ROLES = ["buy", "sell"] as const;
type Role = (typeof ROLES)[number];
const ROW_H = 19;

export function LegBooks({ id, legs, books, tapes, orders, positions, keys, legKey, onKey, amount, onAmount, postOnly, coin, closing,
  onPlace, onCancel, onAmend, onClose }: {
  id: string;
  legs: Record<Role, Leg>;
  books: Record<string, OrderBook>;
  tapes: Record<string, TapeTrade[]>;
  orders: LiveOrder[];
  positions: LivePos[];
  keys: KeyRow[];
  legKey: Record<string, string>;
  onKey: (venue: string, id: string) => void;
  amount: number;
  onAmount: (n: number) => void;
  postOnly: boolean;
  coin: LegCoin[];
  closing: Set<string>;
  onPlace: (role: Role, leg: Leg, key: KeyRow | undefined, px: number) => void;
  onCancel: (o: LiveOrder) => void;
  onAmend: (o: LiveOrder, px: number) => void;
  onClose: (p: LivePos, fraction?: number) => void;
}) {
  const { t } = useI18n();
  const book = (r: Role) => books[`${legs[r].venue}|${legs[r].symbol}`] || null;
  const fee = (r: Role) => coin.find((c) => c.venue === legs[r].venue) || ({} as LegCoin);
  const b = book("buy"), s = book("sell");
  const pct = b && s ? bookExecPct(b.asks, s.bids, amount) : null;
  const save = feeSave(fee("buy"), fee("sell"), amount);
  const usd = String(amount);
  return (
    <div className="legbooks">
      <div className="lb-charts">
        <MiniCharts id={id} kind={legs.buy.kind} buyVenue={legs.buy.venue} sellVenue={legs.sell.venue} buySymbol={legs.buy.symbol}
          sellSymbol={legs.sell.symbol} spreadTitle={t("spreadMove")} buyTitle={VENUE_LABEL[legs.buy.venue as VenueId] || legs.buy.venue}
          sellTitle={VENUE_LABEL[legs.sell.venue as VenueId] || legs.sell.venue} />
      </div>
      <div className="lb-books">
        {ROLES.map((r) => (
          <LegCol key={r} role={r} leg={legs[r]} book={book(r)} tape={tapes[`${legs[r].venue}|${legs[r].symbol}`] || []}
            orders={orders} positions={positions} keys={keys} chosen={legKey[legs[r].venue] || ""} onKey={onKey}
            note={postOnly ? t(poNote(fee(r).postOnly)) : ""} closing={closing} amount={amount} onAmount={onAmount}
            onPlace={onPlace} onCancel={onCancel} onAmend={onAmend} onClose={onClose} />
        ))}
      </div>
      <div className="lb-foot">
        <div>
          {b && s && <span className={pct == null || pct <= 0 ? "neg" : "pos"} data-lb="exec">
            {pct == null ? t("thinBook", { usd }) : `${t("onSize", { usd })} ${pct.toFixed(3)}%`}</span>}
          <span className="muted lb-fees">{t("lbFees")}: {ROLES.map((r) => `${VENUE_LABEL[legs[r].venue as VenueId] || legs[r].venue} ${feePct(fee(r).maker)} / ${feePct(fee(r).taker)}`).join(" · ")}</span>
        </div>
        {/* две строки без переноса при любых цифрах, как подвал LegBooks.qml: экономия — в начале второй */}
        <div>
          {save != null && <span className="pos" data-lb="save">{t("lbSave", { usd: save.toFixed(2), v: usd })}</span>}
          <p className="muted">{t("lbClick", { v: usd })}</p>
        </div>
      </div>
    </div>
  );
}

function LegCol({ role, leg, book, tape, orders, positions, keys, chosen, onKey, note, closing, amount, onAmount, onPlace, onCancel, onAmend, onClose }: {
  role: Role;
  leg: Leg;
  book: OrderBook | null;
  tape: TapeTrade[];
  orders: LiveOrder[];
  positions: LivePos[];
  keys: KeyRow[];
  chosen: string;
  onKey: (venue: string, id: string) => void;
  note: string;
  closing: Set<string>;
  amount: number;
  onAmount: (n: number) => void;
  onPlace: (role: Role, leg: Leg, key: KeyRow | undefined, px: number) => void;
  onCancel: (o: LiveOrder) => void;
  onAmend: (o: LiveOrder, px: number) => void;
  onClose: (p: LivePos, fraction?: number) => void;
}) {
  const { t, lang } = useI18n();
  const open = keys.filter((k) => k.venue === leg.venue && !k.locked);
  const key = pickKey(keys, leg.venue, chosen);
  const name = VENUE_LABEL[leg.venue as VenueId] || leg.venue;
  const noKey = key ? "" : t(open.length > 1 ? "lbPickKey" : "chNoKey", { venue: name });
  // своё на стакане — только ключ ноги (ревью H2)
  const own = mine(positions, orders.filter((o) => o.price), key?.id, leg);
  // строк на сторону — по высоте области, как setHeight окна
  const box = useRef<HTMLDivElement>(null);
  const [n, setN] = useState(8);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setN(perSide(el.clientHeight, ROW_H)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const [group, setGroup] = useState(1); // шаг цен ноги ×1…×50 — как сегмент LegBooks.qml
  const base = book ? bookTick(book) : null;
  const tick = base ? base * group : null;
  const lad = book ? tickLadder(book, tick, n) : { asks: [], bids: [] };
  const rows = [...lad.asks.slice(0, n).reverse().map((x) => ({ ...x, side: "ask" as const })), ...lad.bids.slice(0, n).map((x) => ({ ...x, side: "bid" as const }))];
  const top = Math.max(1e-12, ...rows.map((x) => x.size));
  const mineAt = (x: (typeof rows)[number]) => own.orders.filter((o) => onRung(x, o.price!, tick, o.side));
  const drag = useRef<{ px: number; rows: LiveOrder[] } | null>(null); // своя лимитка, которую тащат
  const best = role === "buy" ? book?.asks[0] : book?.bids[0]; // кнопка ноги — лимитка по лучшей цене, как старый Book
  const word = (s: string) => (s === "buy" ? t("lnBuy") : t("lnSell"));
  const down = (e: ReactMouseEvent, px: number, m: LiveOrder[]) => {
    if (e.button === 1) e.preventDefault(); // средняя — без автопрокрутки
    drag.current = e.button === 0 && !(e.ctrlKey || e.metaKey) && m.length ? { px, rows: m } : null;
  };
  // клик — лимитка ноги / снять свою; Ctrl (⌘) или средняя — снять; перетаскивание своей — перенос (amend)
  const up = (e: ReactMouseEvent, px: number, m: LiveOrder[]) => {
    const from = drag.current;
    drag.current = null;
    if (e.button !== 0 && e.button !== 1) return;
    if (from && from.px !== px) return from.rows.forEach((o) => onAmend(o, px));
    if (legAct({ own: m.length > 0, ctrl: e.ctrlKey || e.metaKey, middle: e.button === 1 }) === "cancel") m.forEach(onCancel);
    else onPlace(role, leg, key, px);
  };

  return (
    <div className={`lb-col ${role}`}>
      <header>
        <div>
          <Venue id={leg.venue} />
          <b>{t(role === "buy" ? "buyBook" : "sellBook")}</b>
          <span className="sym">{leg.symbol}</span>
        </div>
        <GroupPick value={group} onChange={setGroup} />
        {open.length > 1 && (
          <div className="seg">
            {open.map((k) => (
              <button key={k.id} type="button" className={k.id === key?.id ? "on" : ""} onClick={() => onKey(leg.venue, k.id)}>
                {k.demo ? "demo" : "LIVE"} · {k.id}
              </button>
            ))}
          </div>
        )}
      </header>
      <p className={`lb-note${noKey ? " warn" : ""}`} data-tip={noKey || note}>{noKey || note}</p>
      <div className="book-actions lb-act">
        <button type="button" className={`trade-btn ${role}`} disabled={!best} onClick={() => best && onPlace(role, leg, key, best.price)}>
          <span className="trade-name">{t(role === "buy" ? "buyBtn" : "sellBtn")} {amount} USDT</span>
          <small>{best ? `${price(best.price)} · ${qty(amount / best.price)}` : t("noPrice")}</small>
        </button>
        <div className="quotes">
          {key?.usdt != null && <span className="avail">{t("free")} <b>{key.usdt.toFixed(2)}</b> USDT</span>}
          {QUOTE_CHIPS.map((v) => <button key={v} type="button" className={amount === v ? "on" : ""} onClick={() => onAmount(v)}>{v}</button>)}
        </div>
      </div>
      <div className="lb-body">
        <div className="lb-ladder" ref={box} onMouseLeave={() => (drag.current = null)}>
          {!rows.length && <span className="muted lb-empty">{t("loadingBook")}</span>}
          {rows.map((x, j) => {
            const m = mineAt(x);
            return (
              <div key={`${x.side}${x.price}`} data-lb="rung"
                className={`lb-rung ${x.side}${m.length ? " mine" : ""}${x.side === "bid" && j > 0 && rows[j - 1].side === "ask" ? " edge" : ""}`}
                onMouseDown={(e) => down(e, x.price, m)} onMouseUp={(e) => up(e, x.price, m)} onContextMenu={(e) => e.preventDefault()}>
                <i style={{ width: `${60 * x.size / top}%` }} />
                <span>{tickText(x.price, tick, lang) ?? price(x.price)}</span>
                <span className={m.length ? "warn" : ""}>{m.length ? `× ${m.map((o) => word(o.side)).join("/")}` : x.size > 0 ? qty(x.size) : ""}</span>
              </div>
            );
          })}
        </div>
        <div className="lb-tape">
          <b>{t(role === "buy" ? "buyTape" : "sellTape")}</b>
          {tape.slice(-30).reverse().map((x, i) => (
            <div key={`${x.ts}-${i}`}>
              <span className="muted">{new Date(x.ts).toLocaleTimeString(lang === "ru" ? "ru-RU" : "en-GB", { hour12: false })}</span>
              <span className={x.side === "sell" ? "neg" : "pos"}>{price(x.price)}</span>
              <span>{qty(x.size)}</span>
            </div>
          ))}
        </div>
      </div>
      <div className="lb-pos">
        {!own.pos.length && <span className="muted">{t("noPosHere")}</span>}
        {own.pos.map((p) => (
          <div key={`${p.keyId}|${p.side}`}>
            <b className={p.side === "long" ? "pos" : "neg"}>{p.side}</b>
            <span>{p.size}</span>
            {p.entry != null && <span className="muted">@ {price(p.entry)}</span>}
            <PnlText row={p} book={book} />
            <CloseButtons row={p} busy={closing.has(`pos:${p.keyId}|${p.symbol}|${p.side}`)} onClose={onClose} />
          </div>
        ))}
      </div>
    </div>
  );
}
