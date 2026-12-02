// Окно подтверждения (как ask в Main.qml окна, UX-06/UX-12): ордер — карточкой в цвете стороны (заголовок, строки того,
// что уйдёт на биржу, кнопка называет действие), LIVE — красная полоса сверху. Enter — да, Esc и клик мимо — нет.
import { useEffect, useRef, useState } from "react";
import { amount, usd, useI18n } from "./i18n";
import { VENUE_LABEL, type VenueId } from "./types";

export type Card = {
  live: boolean;
  tone?: "buy" | "sell" | "close" | "panic";
  title?: string;
  yes?: string; // подпись кнопки «да»; нет — «Да»
  note?: string;
  rows?: [string, string][];
  text?: string; // простое окно без карточки
  choices?: string[]; // выбор из списка (choose): кнопка на вариант вместо «Да»
  // «Паника» (panicCard): фраза, итог, ключи с позициями, предупреждение и справка; «Отмена» в фокусе
  lead?: string;
  total?: string;
  heads?: string[];
  keys?: PanicKey[];
  coins?: PanicCoin[];
  modes?: [string, string][];
  venueHead?: string;
  empty?: string;
  none?: boolean;
  onPos?: (id: string) => void; // «Закрыть» у позиции или «Закрыть все <монета>» (Panic.tsx)
  warn?: string;
  help?: string;
};
type PanicPos = { id: string; sym: string; side: string; sideText: string; size: string; usdt: string; venue: string; label: string;
  tag: string; live: boolean; btn: string; note: string; err: string; dim: boolean; armed: boolean };
type PanicKey = { id: string; venue: string; label: string; live: boolean; tag: string; kind: string; counts: string; positions: PanicPos[] };
type PanicCoin = { id: string; sym: string; text: string; btn: string; armed: boolean; note: string; sum: string; positions: PanicPos[] };
/** Состояние кнопок «Закрыть» карточки «Паники»: id позиции или coin:BTC → arm | busy | done | err | unk. */
export type PanicSt = Record<string, { s: string; t?: string; at?: number }>;
export type PanicRow = { keyId: string; venue: string; kind: string; demo: boolean; orders: number; entries?: number; bots?: number;
  positions: { symbol: string; side: string; size: number; usdt?: number | null }[] };

let show: ((c: Card | null) => void) | null = null;
let redraw: ((c: Card) => void) | null = null; // та же карточка с новыми данными: без нового фокуса и защиты Enter
let pending: ((v: boolean | number) => void) | null = null;

/** Перерисовать открытую карточку (у «Паники» — после клика «Закрыть» и ответа ядра); закрытую не открывает. */
export function update(card: Card): void {
  if (pending) redraw?.(card);
}

/** Спросить пользователя; новый вопрос снимает старый ответом «нет». Без окна на странице — «нет» (V-22: системных окон нет). */
export function ask(card: Card): Promise<boolean> {
  pending?.(false);
  pending = null;
  if (!show) return Promise.resolve(false);
  return new Promise((res) => {
    pending = (v) => res(v === true);
    show!(card);
  });
}

/** Выбрать вариант карточкой (вместо window.prompt): номер варианта или null — «Отмена», Esc, клик мимо. */
export function choose(card: Card & { choices: string[] }): Promise<number | null> {
  pending?.(false);
  pending = null;
  if (!show) return Promise.resolve(null);
  return new Promise((res) => {
    pending = (v) => res(typeof v === "number" ? v : null);
    show!(card);
  });
}

type T = ReturnType<typeof useI18n>["t"];
type Where = { venue: string; symbol: string; kind: string; base?: string };

/** Карточка ордера: «Купить BTC · Лонг», биржа, ключ, тип, цена, сумма; кнопка — «Купить 100 USDT». */
export function orderCard(t: T, side: string, w: Where, demo: boolean, price: string | null | undefined, amount: string,
  extra: [string, string][] = [], note = ""): Card {
  const buy = side === "buy" || side === "long";
  const word = buy ? t("tBuy") : t("tSell");
  const base = w.base || w.symbol.split("/")[0];
  return {
    tone: buy ? "buy" : "sell",
    live: !demo,
    title: `${word} ${base}${w.kind === "perp" ? ` · ${buy ? t("tLong") : t("tShort")}` : ""}`,
    yes: `${word} ${amount}`,
    note,
    rows: [...head(t, w.venue, demo), [t("tcKind"), price ? t("tLimit") : t("tMarket")], ...(price ? [[t("tPrice"), price] as [string, string]] : []),
      [t("chAmount"), amount], ...extra],
  };
}

/** Карточка условного ордера формы, как placeCond окна (F-04): стоп-вход — цена после срабатывания и триггер;
 * OCO — цена TP и цена стопа. Заголовок с видом условия. */
export function condCard(t: T, kind: "stop" | "oco", side: string, w: Where, demo: boolean, amount: string,
  p: { trig?: string; price?: string | null; tp?: string; stop?: string }, note = ""): Card {
  const c = kind === "stop" ? orderCard(t, side, w, demo, p.price, amount, [[t("tcTrig"), p.trig ?? ""]], note)
    : orderCard(t, side, w, demo, p.tp, amount, [[t("tcStopPx"), p.stop ?? ""]], note);
  return { ...c, title: `${kind === "stop" ? t("tcStop") : "OCO"}: ${c.title}` };
}

export const PANIC_ARM_MS = 3000; // LIVE: «Точно закрыть?» ждёт второго клика 3 с
type PlanPos = PanicRow["positions"][number];
const posId = (r: PanicRow, p: PlanPos) => `${r.keyId}|${r.kind}|${p.symbol}|${p.side}`;
const coinOf = (symbol: string) => symbol.split("/")[0];

/** Клик «Закрыть» у позиции или «Закрыть все <монета>» (id coin:BTC) — как fmt.panic_click окна (тест сверяет): меняет st
 * и отдаёт сообщения close ядру (рынком, reduce-only). LIVE — сначала arm; в пути, закрыто и неизвестный исход не шлются. */
export function panicClick(rows: PanicRow[], st: PanicSt, pid: string, now: number): Record<string, unknown>[] {
  const coin = pid.startsWith("coin:") ? pid.slice(5) : null;
  const todo = rows.flatMap((r) => r.positions.map((p) => [r, p] as const)).filter(([r, p]) =>
    (coin ? coinOf(p.symbol) === coin : posId(r, p) === pid) && [undefined, "arm", "err"].includes(st[posId(r, p)]?.s));
  if (!todo.length) return [];
  const arm = st[pid];
  if (todo.some(([r]) => !r.demo) && !(arm?.s === "arm" && now - (arm.at ?? 0) < PANIC_ARM_MS)) {
    st[pid] = { s: "arm", at: now };
    return [];
  }
  delete st[pid];
  return todo.map(([r, p]) => {
    const i = posId(r, p);
    st[i] = { s: "busy", at: now };
    return { type: "close", keyId: r.keyId, venue: r.venue, kind: r.kind, symbol: p.symbol, side: p.side, orderType: "market",
      reduceOnly: true, confirmLive: !r.demo, ref: i };
  });
}

/** Ответ ядра (order_ack с ref) на закрытие из карточки — как fmt.panic_ack окна. */
export function panicAck(st: PanicSt, ref: string, ok: boolean, unknown: boolean, text: string): boolean {
  if (st[ref]?.s !== "busy") return false;
  st[ref] = ok ? { s: "done" } : { s: unknown ? "unk" : "err", t: text };
  return true;
}

/** Карточка «Паники» из списка ядра (trade.panic_plan) — как fmt.panic_view окна (тест сверяет). */
export function panicCard(t: T, rows: PanicRow[], st: PanicSt = {}, now = 0): Card {
  const side: Record<string, string> = { long: t("lnLong"), short: t("lnShort") };
  const sum = (f: (r: PanicRow) => number) => rows.reduce((n, r) => n + f(r), 0);
  const nPos = sum((r) => r.positions.length);
  const armed = (i: string) => st[i]?.s === "arm" && now - (st[i].at ?? 0) < PANIC_ARM_MS;
  const state = (i: string) => {
    const k = st[i]?.s;
    if (k === "busy" || k === "done" || k === "unk")
      return { btn: "", note: t(k === "busy" ? "pnClosing" : k === "done" ? "pnClosed" : "pnUnknown"), err: st[i].t || "", dim: k === "done", armed: false };
    return { btn: armed(i) ? t("pnSure") : t("pnPosClose"), note: "", err: k === "err" ? t("pnErr", { t: st[i].t ?? "" }) : "", dim: false, armed: armed(i) };
  };
  const position = (r: PanicRow, p: PlanPos): PanicPos => ({
    id: posId(r, p), sym: p.symbol.replace("/USDT:USDT", ""), side: p.side, sideText: side[p.side] ?? p.side,
    size: amount(Math.abs(p.size)), usdt: p.usdt ? "≈ " + usd(p.usdt) : "", venue: r.venue,
    label: VENUE_LABEL[r.venue as VenueId] || r.venue, tag: r.demo ? "demo" : "LIVE", live: !r.demo, ...state(posId(r, p)),
  });
  const groups = new Map<string, [PanicRow, PlanPos][]>();
  for (const r of rows) for (const p of r.positions) groups.set(coinOf(p.symbol), [...(groups.get(coinOf(p.symbol)) || []), [r, p]]);
  const coins = [...groups].map(([c, items]) => {
    const usdt = items.reduce((n, [, p]) => n + (p.usdt || 0), 0);
    const pos = items.map(([r, p]) => position(r, p));
    const ks = pos.map((x) => st[x.id]?.s);
    const busy = ks.includes("busy"), free = ks.some((k) => k === undefined || k === "arm" || k === "err");
    const bad = ks.filter((k) => k === "err" || k === "unk").length;
    return { usdt, coin: {
      id: "coin:" + c, sym: c,
      text: [c, t("pnCoinPos", { n: items.length }), t("pnCoinVen", { n: new Set(items.map(([r]) => r.venue)).size }),
        ...(usdt ? ["≈ " + usd(usdt)] : [])].join(" · "),
      btn: busy || !free ? "" : armed("coin:" + c) ? t("pnSure") : t("pnCoinAll", { c }), armed: armed("coin:" + c),
      note: busy ? t("pnClosing") : "",
      sum: ks.some((k) => k === "done" || k === "err" || k === "unk")
        ? t("pnCoinSum", { d: ks.filter((k) => k === "done").length, n: ks.length }) + (bad ? " · " + t("pnCoinErr", { n: bad }) : "") : "",
      positions: pos,
    } };
  }).sort((a, b) => b.usdt - a.usdt || (a.coin.sym < b.coin.sym ? -1 : a.coin.sym > b.coin.sym ? 1 : 0)).map((x) => x.coin);
  return {
    tone: "panic", title: t("pnCardTitle"), yes: t("pnAll"), live: rows.some((r) => !r.demo), note: "", rows: [], lead: t("pnLead"),
    total: t("pnTotal", { k: rows.length, o: sum((r) => r.orders || 0), p: nPos, s: sum((r) => r.entries || 0), r: sum((r) => r.bots || 0) }),
    heads: [t("pnSym"), t("pnSide"), t("pnSize"), t("pnUsdt")],
    keys: rows.map((r) => ({
      id: `${r.keyId}|${r.kind}`, venue: r.venue, label: VENUE_LABEL[r.venue as VenueId] || r.venue, live: !r.demo, tag: r.demo ? "demo" : "LIVE",
      kind: r.kind === "perp" ? t("tFutTag") : t("tSpotTag"),
      counts: [t("pnKeyOrd", { n: r.orders || 0 }), t("pnKeyPos", { n: r.positions.length }),
        r.entries ? t("pnKeyEnt", { n: r.entries }) : "", r.bots ? t("pnKeyBots", { n: r.bots }) : ""].filter(Boolean).join(" · "),
      positions: r.positions.map((p) => position(r, p)),
    })),
    coins, modes: [["keys", t("pnByKeys")], ["coins", t("pnByCoins")]], venueHead: t("pvVenue"),
    empty: nPos ? "" : t("pnEmpty"), none: !rows.length,
    warn: nPos ? t("pnForeign") : "", help: t("pnSpot"),
  };
}

/** «Закрыть» строки: светлая; LIVE после первого клика — красная «Точно закрыть?». */
function CloseBtn({ text, armed, onClick, cls }: { text: string; armed: boolean; onClick: () => void; cls: string }) {
  return <button type="button" className={`pn-close ${cls}${armed ? " armed" : ""}`} onClick={(e) => { e.stopPropagation(); onClick(); }}>{text}</button>;
}

/** Строка ключа или монеты «Паники»: ▸ раскрывает позиции таблицей, у каждой — «Закрыть». */
function PanicRowView({ row, coin, heads, open, onToggle, onPos }: { row: PanicKey | PanicCoin; coin: boolean; heads: string[];
  open: boolean; onToggle: () => void; onPos: (id: string) => void }) {
  const has = row.positions.length > 0;
  const k = row as PanicKey, c = row as PanicCoin;
  return (
    <div className="pn-key">
      <div role="button" tabIndex={has ? 0 : -1} className={`pn-key-row${has ? "" : " off"}`} aria-expanded={open}
        onClick={() => has && onToggle()} onKeyDown={(e) => { if (has && (e.key === " " || e.key === "Enter")) { e.preventDefault(); e.stopPropagation(); onToggle(); } }}>
        <span className="pn-arrow">{has ? (open ? "▾" : "▸") : ""}</span>
        {coin ? <b>{c.text}</b> : <>
          <img src={`/logos/${k.venue}.svg`} alt="" />
          <b>{k.label}</b>
          <span className={k.live ? "pn-live" : "muted"}>{k.tag}</span>
          <span className="muted">{k.kind}</span>
        </>}
        <span className="grow" />
        <span className="muted">{coin ? c.sum || c.note : k.counts}</span>
        {coin && c.btn && <CloseBtn cls="coin" text={c.btn} armed={c.armed} onClick={() => onPos(c.id)} />}
      </div>
      {open && has && (
        <table className="pn-pos">
          <thead><tr>{heads.map((h, i) => <th key={i}>{h}</th>)}<th /></tr></thead>
          <tbody>
            {row.positions.map((p) => [
              <tr key={p.id} className={p.dim ? "dim" : ""}>
                <td>{coin ? <><img src={`/logos/${p.venue}.svg`} alt="" />{p.label} <span className={p.live ? "pn-live" : ""}>{p.tag}</span></> : p.sym}</td>
                <td className={p.side === "long" ? "pos" : p.side === "short" ? "neg" : ""}>{p.sideText}</td>
                <td>{p.size}</td><td className="muted">{p.usdt}</td>
                <td>{p.btn ? <CloseBtn cls="" text={p.btn} armed={p.armed} onClick={() => onPos(p.id)} /> : <span className="pn-note">{p.note}</span>}</td>
              </tr>,
              p.err ? <tr key={p.id + "e"} className="pn-err"><td colSpan={5}>{p.err}</td></tr> : null,
            ])}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** Тело «Паники»: итог, переключатель «По ключам / По монетам», строки с позициями. Вид и раскрытие — здесь: карточка
 * перерисовывается после каждого закрытия (update), состояние остаётся. */
function PanicBody({ card }: { card: Card }) {
  const [mode, setMode] = useState("keys");
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const rows: (PanicKey | PanicCoin)[] = (mode === "keys" ? card.keys : card.coins) || [];
  const isOpen = (id: string) => opened[id] ?? rows.length === 1;
  const heads = card.heads || [];
  return (
    <>
      <div className="pn-head">
        {card.total && <p className="pn-total">{card.total}</p>}
        <span className="grow" />
        <div className="seg pn-mode">
          {(card.modes || []).map(([v, label]) => (
            <button key={v} type="button" className={mode === v ? "on" : ""} onClick={() => setMode(v)}>{label}</button>
          ))}
        </div>
      </div>
      {rows.length ? (
        <div className="pn-keys">
          {rows.map((r) => <PanicRowView key={r.id} row={r} coin={mode === "coins"} open={isOpen(r.id)}
            heads={mode === "coins" ? [card.venueHead || "", ...heads.slice(1)] : heads}
            onToggle={() => setOpened({ ...opened, [r.id]: !isOpen(r.id) })} onPos={(id) => card.onPos?.(id)} />)}
        </div>
      ) : <div className="pn-keys pn-empty muted">{card.empty}</div>}
    </>
  );
}

/** Клавиша в открытой карточке — как ask в Main.qml окна: Esc — «нет»; Enter — «да», но не автоповтор и не раньше 300 мс
 * после показа (ревью L6: удержанный Enter из поля не подтверждает ордер); в выборе и «Панике» Enter — кнопка в фокусе. */
export function keyAction(card: Card, key: string, repeat: boolean, sinceMs: number): "no" | "yes" | "focused" | "block" | null {
  if (key === "Escape") return "no";
  if (key !== "Enter") return null;
  if (repeat || sinceMs <= 300) return "block";
  return card.choices || card.keys ? "focused" : "yes";
}

export const head = (t: T, venue: string, demo: boolean): [string, string][] =>
  [[t("pvVenue"), VENUE_LABEL[venue as VenueId] || venue], [t("key"), demo ? "demo" : "LIVE"]];

export function ConfirmHost() {
  const { t } = useI18n();
  const [card, setCard] = useState<Card | null>(null);
  const [gen, setGen] = useState(0); // новый вопрос (ask/choose), а не перерисовка (update)
  const cardRef = useRef<HTMLDivElement>(null);
  const noRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    show = (c) => {
      setCard(c);
      setGen((g) => g + 1);
    };
    redraw = setCard;
    return () => {
      show = redraw = null;
    };
  }, []);
  const answer = (yes: boolean | number) => {
    const res = pending;
    pending = null;
    setCard(null);
    res?.(yes);
  };
  useEffect(() => {
    if (!card) return;
    // LP-5: в фокусе сама карточка, не кнопка действия (как окно); у «Паники» — «Отмена»
    (card.keys ? noRef : cardRef).current?.focus();
    const shown = Date.now();
    // пока окно открыто, клавиши не доходят до горячих клавиш панели (B/S/Shift+X…)
    const onKey = (e: KeyboardEvent) => {
      e.stopPropagation();
      const act = keyAction(card, e.key, e.repeat, Date.now() - shown);
      if (act === null || act === "focused") return; // «focused»: Enter нажимает кнопку в фокусе
      if (act !== "block") answer(act === "yes");
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [gen, !card]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!card) return null;
  return (
    <div className="tour" role="alertdialog" aria-modal="true" aria-labelledby="ask-title" onClick={() => answer(false)}>
      <div className="tour-dim" />
      <div ref={cardRef} tabIndex={-1} className={`ask-card ${card.tone || ""}${card.live ? " live" : ""}${card.tone === "panic" ? " wide" : ""}`} onClick={(e) => e.stopPropagation()}>
        {card.live && <div className="ask-live">{t("cardLive")}</div>}
        {card.title && <h3 id="ask-title">{card.title}</h3>}
        {card.note && <p className="ask-note">{card.note}</p>}
        {card.lead && <p className="ask-text">{card.lead}</p>}
        {card.keys ? <PanicBody card={card} /> : card.total && <p className="pn-total">{card.total}</p>}
        {card.warn && <p className="ask-note">{card.warn}</p>}
        {card.help && <p className="pn-help">{card.help}</p>}
        {card.rows && (
          <dl>
            {card.rows.map(([k, v], i) => (
              <div key={i}><dt>{k}</dt><dd className={v === "LIVE" ? "neg" : ""}>{v}</dd></div>
            ))}
          </dl>
        )}
        {card.text && <p id={card.title ? undefined : "ask-title"} className="ask-text">{card.text}</p>}
        <div className="tour-nav">
          <span className="grow" />
          <button type="button" ref={noRef} className="ghost" onClick={() => answer(false)}>{t("no")}</button>
          {card.choices ? card.choices.map((c, i) => (
            <button key={i} type="button" className="ask-yes" onClick={() => answer(i)}>{c}</button>
          )) : <button type="button" className="ask-yes" disabled={!!card.none} onClick={() => answer(true)}>{card.yes || t("yes")}</button>}
        </div>
      </div>
    </div>
  );
}
