// Торговля как на бирже: форма ордера справа и нижняя панель (позиции, открытые ордера, история, сделки, активы).
// Всё — те же команды ядра по /ws (place/amend/cancel/cancel_all/close/tpsl/leverage/account).
import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { lastWs, wsSend, useWs } from "./bus";
import { PnlText, price as fmt } from "./Dom";
import { liveMark, priceGrp, px10, tickText } from "./ladder";
import { ask as askCard, condCard, head, orderCard, type Card } from "./Confirm";
import { grp, srvText, useI18n } from "./i18n";
import type { KeyRow } from "./Keys";
import type { ChartTarget } from "./Layouts";
import { canReverse, cancelScope, hereFirst, ofKey } from "./mine";
import { availText, condRef, maxNotional, parseVols, preview, quickGate, tpslFromRoe, type Spec } from "./preview";
import type { LiveOrder, LivePos, OrderBook } from "./types";
import { VENUE_LABEL, type VenueId } from "./types";

// подтверждение LIVE (UX-06: карточкой, если она есть); в «один клик» — сразу true
export type Ok = (demo: boolean, text: string, card?: Card) => boolean | Promise<boolean>;
export type BottomTab = "pos" | "orders" | "cond" | "history" | "trades" | "funding" | "assets";
type What = "history" | "trades" | "funding" | "assets" | "lever" | "cond";
type Row = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
export type Acct = {
  history: Row[] | null;
  trades: Row[] | null;
  funding: Row[] | null;
  fundTotal: { total: number | null; complete: boolean; issues: string[] } | null;
  assets: Row[] | null;
  cond: Row[] | null; // условные ордера по символу: на бирже и на стороне ArbDesk
  lever: { leverage: number | null; marginMode: string | null; spec: Spec | null } | null;
  err: Partial<Record<What, string>>;
};
const EMPTY: Acct = { history: null, trades: null, funding: null, fundTotal: null, assets: null, cond: null, lever: null, err: {} };

/** Чтение счёта (account) по ключу: активы и плечо для формы, история и сделки — для открытой вкладки панели. */
export function useAccount(key: KeyRow | undefined, target: ChartTarget, tab: BottomTab) {
  const [acc, setAcc] = useState<Acct>(EMPTY);
  const { venue, kind, symbol } = target;
  const keyId = key?.id;
  const ask = useCallback((what: What) => {
    if (keyId) wsSend({ type: "account", what, keyId, venue, kind, symbol });
  }, [keyId, venue, kind, symbol]);
  const askAll = () => {
    ask("assets");
    ask("lever"); // и на споте: ядро отдаёт спецификацию рынка (минимумы, шаги, комиссия)
    if (tab === "history" || tab === "trades" || tab === "funding" || tab === "cond") ask(tab);
  };
  const all = useRef(askAll);
  all.current = askAll;
  useEffect(() => {
    setAcc(EMPTY);
    all.current();
  }, [keyId, venue, kind, symbol]);
  useEffect(() => {
    if (tab === "history" || tab === "trades" || tab === "funding" || tab === "assets" || tab === "cond") ask(tab);
    if (tab !== "cond") return;
    const id = setInterval(() => ask("cond"), 10_000); // сработал ли — биржа сама не сообщает: перечитываем, пока вкладка открыта
    return () => clearInterval(id);
  }, [tab, ask]);
  useWs("account", (m) => {
    if (m.keyId !== keyId || m.kind !== kind || !m.what) return;
    if (m.what !== "assets" && m.symbol !== symbol) return; // ответ по прошлому символу
    const w = m.what as What;
    setAcc((a) => ({
      ...a,
      [w]: w === "lever" ? (m.error ? a.lever : { leverage: m.leverage ?? null, marginMode: m.marginMode ?? null, spec: m.spec ?? null }) : m.rows ?? a[w],
      ...(w === "funding" && !m.error ? { fundTotal: { total: m.total ?? null, complete: m.complete !== false, issues: m.issues ?? [] } } : {}),
      err: { ...a.err, [w]: m.error || "" },
    }));
  }, () => all.current());
  useWs("fill", (m) => m.keyId === keyId && all.current());
  // FV-13: до сессии ключа ядро отвечает ошибкой; сессия поднялась — спросить снова (как on_status окна)
  const up = useRef(false);
  useWs("trade_status", (m: { rows?: { keyId: string; kind: string; state: string }[] }) => {
    const st = m.rows?.find((r) => r.keyId === keyId && r.kind === kind)?.state ?? "";
    const was = up.current;
    up.current = st !== "" && st !== "connecting";
    if (up.current && !was) all.current();
  });
  // ордер принят — деньги в ордерах и плечо могли измениться
  useWs("order_ack", (m) => m.ok && all.current());
  return { acc, ask };
}

/** Тейк и стоп позиции: поле цены и кнопка на каждую ногу, × снимает стоящую. */
export type TpslOpts = { trigger?: string; size?: number };
export function TpSl({ p, onSet, onClear }: {
  p: LivePos;
  onSet: (leg: "tp" | "sl", px: number, size?: number) => void;
  onClear: (leg: "tp" | "sl") => void;
}) {
  const { t } = useI18n();
  const [vals, setVals] = useState({ tp: "", sl: "" });
  const [part, setPart] = useState(""); // объём частичного TP/SL; пусто — на всю позицию
  const q = Number(part) > 0 && Number(part) <= p.size ? Number(part) : undefined;
  // Каждое поле — со своей ногой: пришёл новый TP — не стираем набранный, но не отправленный SL.
  useEffect(() => setVals((x) => ({ ...x, tp: p.tp ? String(p.tp) : "" })), [p.tp]);
  useEffect(() => setVals((x) => ({ ...x, sl: p.sl ? String(p.sl) : "" })), [p.sl]);
  return (
    <div className="tpsl" data-tip={t("tpslHint")}>
      {(["tp", "sl"] as const).map((leg) => {
        const v = Number(vals[leg]);
        const cur = p[leg];
        return (
          <div key={leg} className={`tpsl-row ${leg}`}>
            <b>{leg.toUpperCase()}</b>
            <input value={vals[leg]} inputMode="decimal" placeholder="—" aria-label={leg.toUpperCase()}
              onChange={(e) => setVals((x) => ({ ...x, [leg]: e.target.value }))}
              onKeyDown={(e) => e.key === "Enter" && v > 0 && onSet(leg, v, q)} />
            <button type="button" className="mini" disabled={!(v > 0) || (v === cur && !q)} onClick={() => onSet(leg, v, q)}>{t("tpslSet")}</button>
            {cur ? <button type="button" className="mini sell" aria-label={t("tpslClear", { leg: leg.toUpperCase() })} data-tip={t("tpslClear", { leg: leg.toUpperCase() })} onClick={() => onClear(leg)}>×</button> : null}
          </div>
        );
      })}
      <input className="tpsl-part" value={part} inputMode="decimal" placeholder={t("tTpslPart")} data-tip={t("tTpslPart")}
        aria-label={t("tTpslPart")} onChange={(e) => setPart(e.target.value)} />
    </div>
  );
}

/** Округление вниз до 6 значащих: 100% не должно просить больше, чем есть. */
export function floorSig(x: number, sig = 6) {
  if (!(x > 0) || !Number.isFinite(x)) return 0;
  const f = 10 ** (sig - 1 - Math.floor(Math.log10(x)));
  return Math.floor(x * f + 1e-9) / f;
}

const freeOf = (assets: Row[] | null, coin: string): number | null => {
  if (!assets) return null;
  const r = assets.find((a) => String(a.coin).toUpperCase() === coin.toUpperCase());
  return r ? Number(r.free) || 0 : 0;
};

type Form = { type: "market" | "limit" | "stop" | "trail" | "oco"; side: "buy" | "sell"; unit: "usdt" | "coin"; amount: string; price: string;
  post: boolean; reduce: boolean; tp: string; sl: string; tif: "GTC" | "IOC" | "FOK"; roe: boolean;
  trig: string; cb: string; act: string; by: string };
const FORM0: Form = { type: "limit", side: "buy", unit: "usdt", amount: "50", price: "", post: false, reduce: false, tp: "", sl: "",
  tif: "GTC", roe: false, trig: "", cb: "", act: "", by: "" };
const COND_FEAT: Record<string, string> = { stop: "stop_entry", trail: "trailing", oco: "oco" };
// Настройки формы помнятся по бирже, рынку и монете — как в терминалах бирж; цена и TP/SL — нет (устаревают).
const formKey = (t: ChartTarget) => `arb.tform.${t.venue}.${t.kind}.${t.base}`;
const loadForm = (t: ChartTarget): Form => {
  try {
    const saved = localStorage.getItem(formKey(t)) ?? localStorage.getItem("arb.tform") ?? "{}";
    return { ...FORM0, ...JSON.parse(saved), price: "", tp: "", sl: "", reduce: false, trig: "", cb: "", act: "" };
  } catch {
    return FORM0;
  }
};

// UX-30: пояснение «(пусто — …)» из подписи уходит в плейсхолдер поля — подпись короче и не режется
const splitEmpty = (label: string): [string, string | undefined] => {
  const m = /\s*\(((?:пусто|empty)[^)]*)\)/.exec(label);
  return m ? [label.replace(m[0], ""), m[1]] : [label, undefined];
};

export type QuickPlace = (side: "buy" | "sell", limitPx?: number, ask?: boolean, stop?: boolean, post?: boolean) => void;
/** Билет «Графиков» (TradeTicket.qml): своя сумма — всегда USDT, не единица формы «Торговли»; пять рабочих объёмов (клавиши 1–5). */
export type Ticket = { amount: string; setAmount: (v: string) => void; vols: number[]; setVols: (v: number[]) => void };

/** Форма ордера. Быстрые действия (лесенка, горячие клавиши) берут из неё объём через onQuick.
 * ticket — билет «Графиков» (TradeTicket.qml): сумма, по рынку, мейкер; onPrice — клик по стакану «Торговли» подставляет цену. */
export function OrderForm({ target, tkey, acc, bestBid, bestAsk, tick, mark, ok, oneClick, send, onQuick, onAmount, onPrice, ticket, ticketHead }: {
  ticketHead?: [ReactNode, ReactNode]; // шапка билета «Графиков»: ключ слева, «1 клик» и ⌨ справа; плечо — между ними
  target: ChartTarget;
  tkey: KeyRow | undefined;
  acc: Acct;
  bestBid?: number;
  bestAsk?: number;
  tick?: number | null; // шаг цены стакана: цены кнопок билета — как стакан и Trader.best окна
  mark?: number | null;
  ok: Ok;
  oneClick: boolean;
  send: (body: Record<string, unknown>) => void;
  onQuick: (fn: QuickPlace) => void;
  onAmount?: (v: { amount: string; unit: string }) => void; // объём быстрых ордеров — для метки над лесенкой
  onPrice?: (fn: (px: number) => void) => void;
  ticket?: Ticket;
}) {
  const { t, lang } = useI18n();
  const pg = (n: number) => priceGrp(n, lang); // цены карточек — как fmt.price_grp окна
  const stopCard = (c: Card) => ({ ...c, title: `${t("tcStop")}: ${c.title}` }); // как order_card(head=tcStop) окна
  const perp = target.kind === "perp";
  const [f, setF] = useState<Form>(() => loadForm(target));
  const set = (p: Partial<Form>) => setF((x) => ({ ...x, ...p }));
  const fkey = formKey(target);
  const loaded = useRef(fkey);
  // другая монета — её сохранённые настройки; цена и TP/SL прошлого рынка не годятся
  useEffect(() => {
    loaded.current = fkey;
    setF(loadForm(target));
  }, [fkey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (loaded.current !== fkey) return; // ещё не подгрузили форму этой монеты — не затираем её чужими полями
    try {
      localStorage.setItem(fkey, JSON.stringify({ type: f.type, side: f.side, unit: f.unit, amount: f.amount, post: f.post, tif: f.tif, roe: f.roe }));
    } catch {
      /* на сеанс */
    }
  }, [fkey, f.type, f.side, f.unit, f.amount, f.post, f.tif, f.roe]);
  const top = f.side === "buy" ? bestAsk : bestBid;
  useEffect(() => {
    if (f.type === "limit" && !f.price && (f.side === "buy" ? bestBid : bestAsk)) set({ price: String(f.side === "buy" ? bestBid : bestAsk) });
  }, [f.type, f.side, f.price, bestBid, bestAsk]);

  // ---------- плечо ----------
  const [lev, setLev] = useState("");
  const [mode, setMode] = useState<"cross" | "isolated">("cross");
  const [levPop, setLevPop] = useState(false); // UX-16: плечо, маржа и режим позиции — фишка с поповером
  const [tpslOn, setTpslOn] = useState(false); // UX-04: TP/SL при входе — фишка; выключена — TP/SL не уходят
  const sideWord = (s: string) => t(s === "buy" ? "tBuy" : "tSell");
  useEffect(() => {
    if (!acc.lever) return setLev(""); // другой рынок: плечо прошлого не показываем
    if (acc.lever.leverage) setLev(String(acc.lever.leverage));
    if (acc.lever?.marginMode === "isolated" || acc.lever?.marginMode === "cross") setMode(acc.lever.marginMode);
  }, [acc.lever]);
  const applyLev = async () => {
    const n = Number(lev);
    if (!tkey || !(n >= 1 && n <= 200)) return;
    if (!await ok(tkey.demo, `${target.symbol}: ${t("tLeverage")} ${n}x · ${mode} · ${VENUE_LABEL[target.venue]}`)) return;
    send({ type: "leverage", keyId: tkey.id, confirmLive: !tkey.demo, venue: target.venue, kind: target.kind, symbol: target.symbol,
      leverage: n, ...(mode !== acc.lever?.marginMode ? { marginMode: mode } : {}) });
    setLevPop(false);
  };

  // hedge / one-way — режим всего счёта: всегда через подтверждение
  const setPosMode = async (hedge: boolean) => {
    if (!tkey || hedge === acc.lever?.spec?.hedge) return;
    if (!await askCard({ live: !tkey.demo, title: `${t("tPosMode")}: ${hedge ? "hedge" : "one-way"}`, note: t("tPosModeNote"),
      rows: head(t, target.venue, tkey.demo) })) return;
    send({ type: "position_mode", keyId: tkey.id, confirmLive: !tkey.demo, venue: target.venue, kind: target.kind, symbol: target.symbol, hedge });
  };

  // ---------- доступно ----------
  const px = f.type === "limit" ? Number(f.price) || top || mark || 0 : top || mark || 0;
  const usdt = freeOf(acc.assets, "USDT");
  const baseFree = freeOf(acc.assets, target.base);
  const levN = perp ? acc.lever?.leverage || 1 : 1;
  const spec = acc.lever?.spec ?? null;
  const sellSpot = !perp && f.side === "sell";
  // фьючерсы: номинал, чья маржа с комиссией входа укладывается в свободные USDT
  const availUsdt = sellSpot ? (baseFree != null && px ? baseFree * px : null) : usdt != null ? (perp ? maxNotional(usdt, levN, spec?.taker) : usdt) : null;
  const availCoin = sellSpot ? baseFree : availUsdt != null && px ? availUsdt / px : null;
  const avail = f.unit === "usdt" ? availUsdt : availCoin;
  const pct = (p: number) => {
    if (avail == null) return;
    const v = f.unit === "usdt" ? Math.floor(avail * p * 100) / 100 : floorSig(avail * p);
    set({ amount: v ? String(v) : "" });
  };
  const amt = Number(f.amount);
  const curPct = avail ? Math.min(100, Math.round((amt / avail) * 100)) : 0;
  const qtyCoin = !(amt > 0) ? null : f.unit === "coin" ? amt : px ? amt / px : null;
  const pv = preview(f.side, perp, px || null, qtyCoin, perp ? acc.lever?.leverage ?? null : null, spec, acc.lever?.marginMode ?? null,
    acc.assets ? (sellSpot ? baseFree ?? 0 : usdt ?? 0) : null, f.type === "limit", f.unit === "usdt" && amt > 0 ? amt : null);
  const pvErr = pv.errors.map(([k, v]) => t(k).replace("{v}", String(v)).replace("{coin}", target.base)).join(" · ");

  // ---------- ордер ----------
  const amountBody = (a: number) => (f.unit === "usdt" ? { notional: a } : { size: a });
  const unitText = f.unit === "usdt" ? "USDT" : target.base;
  const base = () => tkey && { keyId: tkey.id, confirmLive: !tkey.demo, venue: target.venue, kind: target.kind, symbol: target.symbol };
  // условные: стоп-вход, трейлинг (перп), OCO (спот); как ставится — spec.cond (на бирже / на стороне ArbDesk / нет)
  const cond = f.type in COND_FEAT;
  const cap = cond ? spec?.cond?.[COND_FEAT[f.type]] ?? (spec ? { how: "none" } : null) : null;
  const trigs = cap?.triggers ?? [];
  const by = trigs.includes(f.by) ? f.by : trigs[0] || "last";
  const submitCond = async () => {
    const b = base();
    if (!b || !cap || cap.how === "none") return;
    const num0 = (v: string) => (Number(v) > 0 ? Number(v) : null);
    let body: Record<string, unknown>;
    let what: string;
    if (f.type === "stop") {
      const trig = num0(f.trig);
      if (!trig || !(amt > 0)) return;
      body = { cond: "stop_entry", side: f.side, trigger: trig, price: num0(f.price), triggerBy: by, ...amountBody(amt) };
      what = `${t("tcStop")}: ${sideWord(f.side)} ${target.symbol} @ ${f.trig} · ${amt} ${unitText}`;
    } else if (f.type === "trail") {
      const cb = num0(f.cb);
      if (!cb) return;
      const size = !(amt > 0) ? null : f.unit === "coin" ? amt : px ? amt / px : null;
      body = { cond: "trailing", positionSide: f.side === "buy" ? "long" : "short", callbackPct: cb, activation: num0(f.act), size, triggerBy: by };
      what = `${t("tcTrail")}: ${target.symbol} ${body.positionSide} · ${cb}%`;
    } else {
      const tp = num0(f.tp);
      const stop = num0(f.sl);
      if (!tp || !stop || !(amt > 0)) return;
      body = { cond: "oco", side: f.side, tp, stop, ...amountBody(amt) };
      what = `OCO: ${sideWord(f.side)} ${target.symbol} · TP ${f.tp} · ${t("tcStopPx")} ${f.sl} · ${amt} ${unitText}`;
    }
    // стоп-вход и OCO — то же правило «крупного», что у submit: подтверждение всегда (ревью F-04)
    const ref = condRef(f.type, num0(f.trig), num0(f.price), num0(f.tp), num0(f.sl));
    const big = f.type !== "trail" && !!ref && preview(f.side, perp, ref, f.unit === "coin" ? amt : amt / ref,
      perp ? acc.lever?.leverage ?? null : null, spec, acc.lever?.marginMode ?? null,
      acc.assets ? (sellSpot ? baseFree ?? 0 : usdt ?? 0) : null, true, f.unit === "usdt" ? amt : null).big;
    what = `${what} · ${VENUE_LABEL[target.venue]}`;
    const card = f.type === "trail" ? undefined : condCard(t, f.type === "stop" ? "stop" : "oco", f.side, target, tkey!.demo, `${amt} ${unitText}`,
      { trig: f.trig, price: num0(f.price) ? pg(Number(f.price)) : null, tp: pg(Number(f.tp)), stop: f.sl }, big ? t("opBigAsk") : "");
    if (!(big ? await askCard(card!) : await ok(tkey!.demo, what, card))) return;
    send({ type: "cond_place", ...b, ...body });
  };
  const submit = async () => {
    if (cond) return submitCond();
    const b = base();
    const limit = f.type === "limit";
    const p = Number(f.price);
    if (!b || !(amt > 0) || (limit && !(p > 0))) return;
    if (pvErr && !f.reduce) return; // ошибки видны под кнопкой; reduce-only закрывает — минимум входа не про него
    const leg = (v: string, l: "tp" | "sl") => {
      const x = Number(v);
      if (!perp || !tpslOn || !(x > 0)) return null;
      return f.roe ? (px ? tpslFromRoe(f.side, px, x, acc.lever?.leverage ?? null, l) : null) : x;
    };
    const tp = leg(f.tp, "tp");
    const sl = leg(f.sl, "sl");
    const what = `${sideWord(f.side)} ${target.symbol} · ${amt} ${unitText} · ${limit ? `@ ${pg(p)}` : t("tMarket")}${tp ? ` · TP ${pg(tp)}` : ""}${sl ? ` · SL ${pg(sl)}` : ""} · ${VENUE_LABEL[target.venue]}`;
    // FV-16: «≈ USDT» — строкой карточки, как terminal.py окна, а не в примечании
    const extra: [string, string][] = [...(pv.notional ? [["≈ USDT", pv.notional.toFixed(2)] as [string, string]] : []), ...(tp ? [["TP", pg(tp)] as [string, string]] : []), ...(sl ? [["SL", pg(sl)] as [string, string]] : []),
      ...(perp && f.reduce ? [[t("tReduceShort"), "✓"] as [string, string]] : []), ...(limit && f.post ? [[t("tPost"), "✓"] as [string, string]] : [])];
    const card = orderCard(t, f.side, target, tkey!.demo, limit ? pg(p) : null, `${amt} ${unitText}`, extra,
      pv.big ? t("opBigAsk") : "");
    // крупный — подтверждение всегда: и на demo, и в режиме «в один клик»
    if (!(pv.big ? await askCard(card) : await ok(tkey!.demo, what, card))) return;
    send({ type: "place", ...b, side: f.side, orderType: f.type, ...amountBody(amt),
      ...(limit ? { price: p, postOnly: f.post, ...(f.tif !== "GTC" ? { tif: f.tif } : {}) } : {}),
      ...(perp && f.reduce ? { reduceOnly: true } : {}), ...(tp ? { tp } : {}), ...(sl ? { sl } : {}) });
  };
  // быстрый ордер: тот же объём, без TP/SL и флагов формы
  // once — горячая клавиша без «в один клик»: одно окно подтверждения (оно же и для LIVE)
  // билет — своя сумма в USDT; форма «Торговли» — её сумма и единица
  const qAmt = ticket ? Number(ticket.amount) : amt;
  const qUnit = ticket ? "USDT" : unitText;
  const qBody = (a: number) => (ticket ? { notional: a } : amountBody(a));
  const quick: QuickPlace = async (side, limitPx, once, stop, post) => {
    const b = base();
    const amt = qAmt, unitText = qUnit, amountBody = qBody;
    if (!b || !(amt > 0)) return;
    if (stop) {
      // стоп-вход из меню уровня лесенки: висит до срабатывания — подтверждение всегда, и в «один клик»
      const sc = spec?.cond?.stop_entry;
      if (!limitPx || !sc || sc.how === "none") return;
      const what = `${t("tcStop")}: ${sideWord(side)} ${target.symbol} @ ${pg(limitPx)} · ${amt} ${unitText} · ${VENUE_LABEL[target.venue]}`;
      if (!await askCard({ ...stopCard(orderCard(t, side, target, tkey!.demo, null, `${amt} ${unitText}`, [[t("tcTrig"), pg(limitPx)]])), text: what })) return;
      const tb = sc.triggers ?? [];
      send({ type: "cond_place", ...b, cond: "stop_entry", side, trigger: limitPx, price: null,
        triggerBy: tb.includes("last") ? "last" : tb[0] || "last", ...amountBody(amt) });
      return;
    }
    const what = `${sideWord(side)} ${target.symbol} · ${amt} ${unitText} · ${limitPx ? `@ ${pg(limitPx)}` : t("tMarket")} · ${VENUE_LABEL[target.venue]}`;
    const card = orderCard(t, side, target, tkey!.demo, limitPx ? pg(limitPx) : null, `${amt} ${unitText}`,
      post ? [[t("tPost"), "✓"]] : []);
    // крупный — то же правило, что форма, но для этой стороны и суммы: подтверждение всегда, и demo, и «в один клик» (ревью M6, N6)
    const qpx = limitPx || (side === "buy" ? bestAsk : bestBid) || mark || 0;
    const big = preview(side, perp, qpx || null, unitText === "USDT" ? (qpx ? amt / qpx : null) : amt, perp ? acc.lever?.leverage ?? null : null,
      spec, acc.lever?.marginMode ?? null, acc.assets ? (!perp && side === "sell" ? baseFree ?? 0 : usdt ?? 0) : null, false,
      unitText === "USDT" ? amt : null).big;
    if (big) card.note = t("opBigAsk");
    const gate = quickGate(big, !!once, tkey!.demo, oneClick);
    if (gate === "card" ? !await askCard(card) : gate === "live" ? !await ok(tkey!.demo, what, card) : false) return;
    send({ type: "place", ...b, side, orderType: limitPx ? "limit" : "market", ...amountBody(amt),
      ...(limitPx ? { price: limitPx, ...(post ? { postOnly: true } : {}) } : {}) });
  };
  onQuick(quick);
  onPrice?.((p) => set({ type: "limit", price: String(p) })); // как onPriced в TradeView.qml
  useEffect(() => onAmount?.({ amount: qAmt > 0 ? String(qAmt) : "", unit: qUnit }), [qAmt, qUnit]); // eslint-disable-line react-hooks/exhaustive-deps

  const levChip = perp && tkey && (
        <div className="t-levchip">
          {/* FV-09: подпись как LevChip.qml — в билете «Графиков» без режима позиции (brief), всегда одной строкой */}
          <button type="button" className={`lev-chip${levPop ? " on" : ""}`} onClick={() => setLevPop(!levPop)} aria-expanded={levPop}>
            {[acc.lever?.leverage ? `${acc.lever.leverage}×` : "", t(acc.lever?.marginMode === "isolated" ? "tIsolated" : "tCross"),
              !ticket && spec?.hedge != null ? (spec.hedge ? "hedge" : "one-way") : ""].filter(Boolean).join(" · ")} ▾
          </button>
          {acc.err.lever ? <span className="neg" aria-label={srvText(acc.err.lever, lang)} data-tip={srvText(acc.err.lever, lang)}>!</span> : null}
          {levPop && (
            <>
              <div className="lv-menu-back" onClick={() => setLevPop(false)} />
              <div className="lev-pop" onKeyDown={(e) => e.key === "Escape" && setLevPop(false)}>
                {/* FV-08: как LevChip.qml — поле «Плечо» с подписью (Field), серые быстрые плечи, синяя «Применить» */}
                <div className="t-lev">
                  <label className="t-field t-levin">
                    <span>{t("tLeverage")}</span>
                    <input value={lev} inputMode="numeric" onChange={(e) => setLev(e.target.value)} />
                  </label>
                  <div className="seg">
                    {(["cross", "isolated"] as const).map((m) => (
                      <button key={m} type="button" className={m === mode ? "on" : ""} onClick={() => setMode(m)}>{t(m === "cross" ? "tCross" : "tIsolated")}</button>
                    ))}
                  </div>
                </div>
                {/* быстрые значения плеча — в пределах биржи */}
                <div className="lev-quick">
                  {[...[1, 5, 10, 25, 50].filter((x) => !spec?.maxLeverage || x < spec.maxLeverage), ...(spec?.maxLeverage ? [spec.maxLeverage] : [])].map((x) => (
                    <button key={x} type="button" onClick={() => setLev(String(x))}>{x}×</button>
                  ))}
                </div>
                <button type="button" className="lev-apply" disabled={!(Number(lev) >= 1)}
                  onClick={applyLev}>{t("tApply")}</button>
                {spec?.hedge != null ? (
                  <div className="t-pmode muted" data-tip={`${t("tPosMode")} — ${t("tPosModeNote")}`}>
                    {t("tPosMode")}
                    <span className="seg">
                      {([false, true] as const).map((h) => (
                        <button key={String(h)} type="button" className={h === spec.hedge ? "on" : ""} onClick={() => setPosMode(h)}>{h ? "hedge" : "one-way"}</button>
                      ))}
                    </span>
                  </div>
                ) : null}
                {spec?.maxLeverage ? <span className="muted">max {spec.maxLeverage}×</span> : null}
              </div>
            </>
          )}
        </div>
      );
  // без ключа форма и билет видны, но неактивны — как TradeView.qml / TradeTicket.qml
  if (ticket) return (
    <>
      <div className="ticket-head">{ticketHead?.[0]}<span className="grow" />{levChip}{ticketHead?.[1]}</div>
      <TicketBody tk={ticket} quick={quick} bestBid={bestBid} bestAsk={bestAsk} tick={tick} off={!tkey} />
    </>
  );
  const buyLbl = perp ? t("tLong") : t("tBuy");
  const sellLbl = perp ? t("tShort") : t("tSell");
  // подпись суммы как у окна: «Сумма, USDT» / «Кол-во, BTC»; трейлинг — «Объём (USDT)», «пусто — всё» в плейсхолдере
  const [trailLbl, trailHint] = splitEmpty(t("tTrailAmt"));
  const amtLbl = f.type === "trail" ? `${trailLbl} (${unitText})` : f.unit === "coin" ? t("tQtyCoin", { c: target.base }) : t("tSumUsdt");
  const amtHint = f.type === "trail" ? trailHint : undefined;
  const pxN = Number(f.price);
  const taker = f.type === "limit" && pxN > 0 && (f.side === "buy" ? !!bestAsk && pxN >= bestAsk : !!bestBid && pxN <= bestBid);
  const dev = pxN > 0 && bestBid && bestAsk ? (pxN / ((bestBid + bestAsk) / 2) - 1) * 100 : null;
  const canPlace = cond ? !!cap && cap.how !== "none" && (f.type === "trail" || amt > 0) : amt > 0 && (f.type !== "limit" || pxN > 0);
  const num = (n: number | null, d = 2) => (n == null ? "—" : grp(n.toLocaleString("en-US", { maximumFractionDigits: d })));
  return (
    <section className="t-form">
      <fieldset className="t-fs" disabled={!tkey}>
      {/* FV-01: форма как TradeView.qml — переключатель типа по ширине подписей и «?» с подсказкой рядом */}
      <div className="t-typerow">
        <div className="seg t-type">
          {(["limit", "market", "stop", perp ? "trail" : "oco"] as const).map((x) => (
            <button key={x} type="button" className={x === f.type ? "on" : ""} onClick={() => set({ type: x })}>
              {x === "oco" ? "OCO" : t(({ limit: "tLimit", market: "tMarket", stop: "tStopOpt", trail: "tTrailOpt" } as const)[x])}</button>
          ))}
        </div>
        <span className="t-q" data-tip={t("tNoStopLimit")}>?</span>
      </div>
      {/* плечо — под типом ордера, как LevChip в TradeView.qml */}
      {levChip}
      {cond ? (
        <>
          {cap ? (
            <div className={`t-avail ${cap.how === "native" ? "muted" : cap.how === "client" ? "warn" : "neg"}`}>
              {t(cap.how === "native" ? "tcNoteNative" : cap.how === "client" ? "tcNoteClient" : "tcNoteNone")}
            </div>
          ) : null}
          {f.type === "stop" && (
            <>
              <label className="t-field"><span>{t("tTrigPx")}</span>
                <input value={f.trig} inputMode="decimal" onChange={(e) => set({ trig: e.target.value })} /></label>
              <label className="t-field"><span>{splitEmpty(t("tStopPrice"))[0]}</span>
                <input value={f.price} inputMode="decimal" placeholder={splitEmpty(t("tStopPrice"))[1]} onChange={(e) => set({ price: e.target.value })} /></label>
            </>
          )}
          {f.type === "trail" && (
            <>
              <label className="t-field"><span>{t("tCallback")}</span>
                <input value={f.cb} inputMode="decimal" onChange={(e) => set({ cb: e.target.value })} /></label>
              <label className="t-field"><span>{t("tActivation")}</span>
                <input value={f.act} inputMode="decimal" onChange={(e) => set({ act: e.target.value })} /></label>
              <div className="t-avail muted">{t("tTrailSide")}</div>
            </>
          )}
          {f.type === "oco" && (
            <>
              <label className="t-field"><span>{t("tOcoTp")}</span>
                <input value={f.tp} inputMode="decimal" onChange={(e) => set({ tp: e.target.value })} /></label>
              <label className="t-field"><span>{t("tOcoStop")}</span>
                <input value={f.sl} inputMode="decimal" onChange={(e) => set({ sl: e.target.value })} /></label>
            </>
          )}
          {f.type !== "oco" && trigs.length > 1 && (
            <div className="seg" data-tip={t("tTrigger")}>
              {trigs.map((x) => <button key={x} type="button" className={x === by ? "on" : ""} onClick={() => set({ by: x })}>{x}</button>)}
            </div>
          )}
        </>
      ) : f.type === "limit" ? (
        <label className="t-field">
          <span>{t("tPrice")} (USDT)</span>
          <input value={f.price} inputMode="decimal" onChange={(e) => set({ price: e.target.value })} />
        </label>
      ) : null}
      {/* UX-15: цена не «застывает» молча — видно отклонение от рынка и что лимитка исполнится сразу (тейкер) */}
      {f.type === "limit" && (
        <div className="t-pxinfo">
          <span className={taker ? "warn" : "muted"}>{taker ? t("tTakerNow") : dev == null ? "" : t("tFromMkt", { v: `${dev >= 0 ? "+" : ""}${dev.toFixed(2)}` })}</span>
          <button type="button" className="ghost" disabled={!bestBid} onClick={() => bestBid && set({ price: String(bestBid) })}>bid</button>
          <button type="button" className="ghost" disabled={!bestAsk} onClick={() => bestAsk && set({ price: String(bestAsk) })}>ask</button>
        </div>
      )}
      {f.type === "limit" && (
        <div className="seg t-tif" data-tip={t("tTif")}>
          {(["GTC", "IOC", "FOK"] as const).map((x) => (
            <button key={x} type="button" className={x === f.tif ? "on" : ""} onClick={() => set({ tif: x })}>{x}</button>
          ))}
        </div>
      )}
      <div className="t-amtrow">
        <label className="t-field">
          <span>{amtLbl}</span>
          <input value={f.amount} inputMode="decimal" placeholder={amtHint} onChange={(e) => set({ amount: e.target.value })} />
        </label>
        <div className="seg" aria-label={t("tAmount")}>
          {(["usdt", "coin"] as const).map((u) => (
            <button key={u} type="button" className={u === f.unit ? "on" : ""} onClick={() => u !== f.unit && set({ unit: u, amount: "" })}>
              {t(u === "usdt" ? "tInUsdt" : "tInCoin")}</button>
          ))}
        </div>
      </div>
      {/* доля доступного: дорожка с точками и кружок, как Slider окна; подписи процентов — тоже кнопки */}
      <div className="t-pct" style={{ "--p": `${curPct}%` } as CSSProperties}>
        <div className="t-pct-track">
          {[0, 25, 50, 75, 100].map((p) => <i key={p} className={p <= curPct ? "on" : ""} style={{ left: `${p}%` }} />)}
          <input type="range" min={0} max={100} step={25} value={curPct} disabled={avail == null} onChange={(e) => pct(Number(e.target.value) / 100)} aria-label="%" />
        </div>
        <div className="t-pct-lbl">
          {[0, 25, 50, 75, 100].map((p) => (
            <button key={p} type="button" className={p === curPct ? "on" : ""} disabled={avail == null} onClick={() => pct(p / 100)}>{p}%</button>
          ))}
        </div>
      </div>
      <div className="t-avail muted">
        {t("tAvail")}: {availText(acc.assets ? (sellSpot ? baseFree : availUsdt) : null, sellSpot ? target.base : "USDT")}
        {acc.err.assets ? <span className="neg"> {srvText(acc.err.assets, lang)}</span> : null}
      </div>
      <div className="t-flags">
        {f.type === "limit" && (
          <label className={`t-flag${f.post ? " on" : ""}`} data-tip={t("tPost")}><input type="checkbox" checked={f.post} onChange={(e) => set({ post: e.target.checked })} /> {t("tPostShort")}</label>
        )}
        {perp && !cond && (
          <>
            <label className={`t-flag${f.reduce ? " on" : ""}`} data-tip={t("tReduce")}><input type="checkbox" checked={f.reduce} onChange={(e) => set({ reduce: e.target.checked })} /> {t("tReduceShort")}</label>
            <label className={`t-flag${tpslOn ? " on" : ""}`} data-tip={t("tTpSl")}><input type="checkbox" checked={tpslOn} onChange={(e) => setTpslOn(e.target.checked)} /> TP/SL</label>
          </>
        )}
      </div>
      {perp && !cond && tpslOn && (
        <>
          <div className="seg">
            {([false, true] as const).map((r) => (
              <button key={String(r)} type="button" className={r === f.roe ? "on" : ""} onClick={() => set({ roe: r })}>{t(r ? "tTpslRoe" : "tPrice")}</button>
            ))}
          </div>
          <div className="t-tpsl" data-tip={t("tTpSl")}>
            <label className="t-field"><span>{f.roe ? "TP, ROE %" : "TP"}</span>
              <input value={f.tp} inputMode="decimal" onChange={(e) => set({ tp: e.target.value })} /></label>
            <label className="t-field"><span>{f.roe ? "SL, ROE %" : "SL"}</span>
              <input value={f.sl} inputMode="decimal" onChange={(e) => set({ sl: e.target.value })} /></label>
          </div>
          {spec?.trigger && (f.tp || f.sl) ? <div className="t-avail muted">{t("tTrigEntry").replace("{v}", spec.trigger)}</div> : null}
        </>
      )}
      {/* V-03: превью и кнопки ордера — липкий низ формы, как foot в TradeView.qml: видны на любой высоте */}
      <div className="t-foot">
      {amt > 0 && (
        <dl className="t-preview">
          <dt>{t("opNotional")}</dt><dd>{pv.notional != null ? `${num(pv.notional)} USDT` : "—"}</dd>
          {perp && <><dt>{t("opMargin")}</dt><dd>{pv.margin != null ? `${num(pv.margin)} USDT` : "—"}</dd></>}
          <dt>{t("opFee")}</dt><dd>{pv.fee != null ? `${num(pv.fee, 4)} USDT` : "—"}</dd>
          {perp && <><dt>{t("opLiq")}</dt><dd>{pv.liq != null ? fmt(pv.liq) : acc.lever?.marginMode === "cross" ? t("opLiqCross") : "—"}</dd></>}
          {pvErr ? <dd className="neg t-pverr">{pvErr}</dd> : pv.big ? <dd className="warn t-pverr">{t("opBigAsk")}</dd> : null}
        </dl>
      )}
      {/* Р1: две кнопки вместо переключателя стороны. Наведение (фокус) выбирает сторону: превью и проверки выше — её */}
      <div className="t-place">
        {(["buy", "sell"] as const).map((sd) => (
          <span key={sd} onPointerEnter={() => f.side !== sd && set({ side: sd })}>
            <button type="button" className={`big ${sd}${f.side === sd ? " cur" : ""}`} disabled={!canPlace}
              onFocus={() => f.side !== sd && set({ side: sd })}
              // сторона ещё не выбрана (не было наведения) — сначала показываем её превью, ордер — следующим нажатием
              onClick={() => (f.side === sd ? submit() : set({ side: sd }))}>
              {f.side === sd && taker ? "⚠ " : ""}{sd === "buy" ? buyLbl : sellLbl} {target.base}
              <small>{amt > 0 ? `${f.type === "limit" ? f.price || "—" : f.type === "market" ? t("tMarket").toLowerCase() : ""}${f.type === "limit" || f.type === "market" ? " · " : ""}${f.amount} ${unitText}` : "—"}</small>
            </button>
          </span>
        ))}
      </div>
      {!tkey && <div className="warn t-nokey">{t("tNoKey")}</div>}
      </div>
      </fieldset>
    </section>
  );
}

/** Билет «Графиков» (TradeTicket.qml): сумма USDT, пять рабочих объёмов (1–5, ✎ — свои на монету), рынок, мейкер (postOnly). */
function TicketBody({ tk, quick, bestBid, bestAsk, tick, off }: { tk: Ticket; quick: QuickPlace; bestBid?: number; bestAsk?: number; tick?: number | null; off?: boolean }) {
  const { t, lang } = useI18n();
  const px = (n?: number) => (n ? tickText(n, tick ?? null, lang) ?? priceGrp(n, lang) : "—");
  const [edit, setEdit] = useState<string | null>(null);
  const [bad, setBad] = useState(false);
  const amt = Number(tk.amount);
  const saveVols = () => {
    const v = parseVols(edit ?? "");
    if (!v) return setBad(true);
    tk.setVols(v);
    setEdit(null);
  };
  return (
    <section className="ticket-body">
      <div className="amount">
        <input inputMode="decimal" value={tk.amount} onChange={(e) => tk.setAmount(e.target.value)} aria-label={t("chAmount")} data-tip={t("chAmountHint")} />
        <span className="muted">USDT</span>
        <span className="vols">
          {tk.vols.map((v, i) => (
            <button key={i} type="button" className={amt === v ? "on" : ""} data-tip={t("ldVolsHint")} onClick={() => tk.setAmount(String(v))}>
              {v}<sup>{i + 1}</sup>
            </button>
          ))}
          <button type="button" className="vols-edit" aria-label="✎" data-tip={t("ldVolsHint")} onClick={() => { setBad(false); setEdit(edit == null ? tk.vols.join(" ") : null); }}>✎</button>
        </span>
        {edit != null && (
          <>
            <div className="lv-menu-back" onClick={() => setEdit(null)} />
            <input className={`vols-in${bad ? " neg" : ""}`} value={edit} autoFocus aria-label={t("ldVolsHint")}
              onChange={(e) => { setBad(false); setEdit(e.target.value); }}
              onKeyDown={(e) => { if (e.key === "Enter") saveVols(); else if (e.key === "Escape") setEdit(null); }} />
          </>
        )}
      </div>
      <div className="mkt">
        <button type="button" className="big buy" disabled={off || !(amt > 0)} onClick={() => quick("buy")}>{t("chBuyMkt")}<small>{px(bestAsk)}</small></button>
        <button type="button" className="big sell" disabled={off || !(amt > 0)} onClick={() => quick("sell")}>{t("chSellMkt")}<small>{px(bestBid)}</small></button>
      </div>
      <div className="mkt">
        <button type="button" className="ghost" disabled={off || !(amt > 0) || !bestBid} onClick={() => quick("buy", bestBid, false, false, true)}>{t("chBuyBid")}</button>
        <button type="button" className="ghost" disabled={off || !(amt > 0) || !bestAsk} onClick={() => quick("sell", bestAsk, false, false, true)}>{t("chSellAsk")}</button>
      </div>
    </section>
  );
}

// сторона словами окна (V-17): покупка / продажа / лонг / шорт; незнакомое — как пришло
const SIDE = { buy: "lnBuy", sell: "lnSell", long: "lnLong", short: "lnShort" } as const;
const sideText = (t: ReturnType<typeof useI18n>["t"], s: string | null | undefined) => (s && s in SIDE ? t(SIDE[s as keyof typeof SIDE]) : s ?? "—");

const when = (ts: unknown, lang: string) => (ts ? new Date(Number(ts)).toLocaleString(lang === "ru" ? "ru-RU" : "en-GB", { hour12: false }) : "—");
// цены позиций и условных — как fmt.price окна (10 значащих, без хвостовых нулей): 2.95, а не 2.9500
const n = (v: unknown) => (v == null || v === "" ? "—" : px10(Number(v)));

/** Строка открытого ордера: цена правится на месте (amend), × снимает. */
function OrderRow({ o, onAmend, onCancel }: { o: LiveOrder; onAmend: (o: LiveOrder, px: number, size?: number) => void; onCancel: (o: LiveOrder) => void }) {
  const { t } = useI18n();
  const [px, setPx] = useState(o.price == null ? "" : String(o.price));
  const [sz, setSz] = useState(o.size == null ? "" : String(o.size));
  useEffect(() => setPx(o.price == null ? "" : String(o.price)), [o.price]);
  useEffect(() => setSz(o.size == null ? "" : String(o.size)), [o.size]);
  const v = Number(px);
  const q = Number(sz);
  const changed = (v > 0 && v !== o.price) || (q > 0 && q !== o.size);
  const go = () => changed && onAmend(o, v, q);
  return (
    <tr>
      <td>{o.symbol} <i className="muted">{t(o.kind === "perp" ? "tFutTag" : "tSpotTag")}{o.demo ? " · demo" : ""}</i></td>
      <td className={o.side === "buy" ? "pos" : "neg"}>{sideText(t, o.side)}</td>
      <td><input value={px} inputMode="decimal" onChange={(e) => setPx(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} aria-label={t("tPrice")} /></td>
      <td><input value={sz} inputMode="decimal" onChange={(e) => setSz(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()} aria-label={t("tSize")} /></td>
      <td className="t-act">
        <button type="button" className="mini" disabled={!changed} onClick={go}>{t("tEdit")}</button>
        <button type="button" className="mini sell" onClick={() => onCancel(o)}>{t("tCancel")}</button>
      </td>
    </tr>
  );
}

/** TP/SL позиции в таблице «Торговли» как в окне (TradeView.qml, PxIn): поля TP и SL — Enter ставит, пустое снимает
 *  стоящий; «на объём» и «Поставить» — когда таблица шире (container query). */
function PosTpSl({ p, onSet, onClear }: { p: LivePos; onSet: (leg: "tp" | "sl", px: number, size?: number) => void; onClear: (leg: "tp" | "sl") => void }) {
  const { t } = useI18n();
  const [vals, setVals] = useState({ tp: "", sl: "" });
  const [part, setPart] = useState("");
  useEffect(() => setVals((x) => ({ ...x, tp: p.tp ? String(p.tp) : "" })), [p.tp]);
  useEffect(() => setVals((x) => ({ ...x, sl: p.sl ? String(p.sl) : "" })), [p.sl]);
  const accept = (leg: "tp" | "sl") => {
    const v = Number(vals[leg]);
    if (v > 0) { if (v !== p[leg]) onSet(leg, v); } else if (!vals[leg].trim() && p[leg]) onClear(leg);
  };
  const setAll = () => {
    const q = Number(part);
    if (!part.trim()) return (["tp", "sl"] as const).forEach(accept);
    if (!(q > 0 && q <= p.size)) return;
    (["tp", "sl"] as const).forEach((leg) => Number(vals[leg]) > 0 && onSet(leg, Number(vals[leg]), q));
  };
  return (
    <div className="pos-tpsl" data-tip={t("tpslHint")}>
      {(["tp", "sl"] as const).map((leg) => (
        <input key={leg} className={leg} value={vals[leg]} inputMode="decimal" placeholder={leg.toUpperCase()} aria-label={leg.toUpperCase()}
          onChange={(e) => setVals((x) => ({ ...x, [leg]: e.target.value }))} onKeyDown={(e) => e.key === "Enter" && accept(leg)} />
      ))}
      <input className="part" value={part} inputMode="decimal" placeholder={t("tTpslPart")} aria-label={t("tTpslPart")} onChange={(e) => setPart(e.target.value)} />
      <button type="button" className="mini" onClick={setAll}>{t("tpslSet")}</button>
    </div>
  );
}

/** Строка позиции: доля 25–100%, закрытие рынком или лимиткой, TP/SL. */
function PosRow({ p, book, busy, onClose, tpsl, trigger, onReverse }: {
  trigger: string;
  onReverse?: (p: LivePos) => void;
  p: LivePos;
  book?: OrderBook;
  busy: boolean;
  onClose: (row: LivePos, fraction?: number, limitPx?: number) => void;
  tpsl: (p: LivePos, leg: "tp" | "sl", px: number | null, opts?: TpslOpts) => void;
}) {
  const { t } = useI18n();
  const [part, setPart] = useState(1);
  const exit = p.side === "long" ? book?.asks[0]?.price : book?.bids[0]?.price;
  // как PxIn окна: цена идёт за стаканом (выход — лучшая своей стороны), пока её не начали править; Enter — снова за стаканом
  const [typed, setTyped] = useState<string | null>(null);
  useEffect(() => setTyped(null), [p.symbol, p.side]);
  const px = typed ?? (exit ? String(exit) : p.mark ? String(p.mark) : "");
  return (
    <tr>
      <td data-tip={p.tp || p.sl ? `TP ${p.tp ? fmt(p.tp) : "—"} · SL ${p.sl ? fmt(p.sl) : "—"}` : undefined}>
        {p.symbol}{p.tp || p.sl ? <span className="tp-mark"> ✓</span> : null}
        <small className="muted">{[p.leverage ? `${p.leverage}x` : "", p.marginMode || "", p.margin ? `${p.margin.toFixed(2)} USDT` : ""].filter(Boolean).join(" · ")}</small>
      </td>
      <td className={p.side === "long" ? "pos" : "neg"}>{t(p.side === "long" ? "tLong" : "tShort")} {p.size}</td>
      <td>{n(p.entry)}</td>
      <td>{n(liveMark(p, book))}</td>
      <td>{p.liq && p.liq > 0 ? px10(p.liq) : ""}</td>{/* пусто, как колонка «Ликвидация» окна */}
      <td><PnlText row={p} book={book} />
        <small className={p.roe == null ? "muted" : p.roe >= 0 ? "pos" : "neg"}>{p.roe == null ? "—" : `${p.roe >= 0 ? "+" : ""}${p.roe.toFixed(2)}%`}</small></td>
      <td className="c-tpsl">{p.kind === "perp" ? <PosTpSl p={p} onSet={(leg, v, size) => tpsl(p, leg, v, { trigger, size })} onClear={(leg) => tpsl(p, leg, null)} /> : "—"}</td>
      <td className="t-act t-close">
        <span className="seg">
          {[0.25, 0.5, 0.75, 1].map((x) => <button key={x} type="button" className={x === part ? "on" : ""} onClick={() => setPart(x)}>{x * 100}%</button>)}
        </span>
        <button type="button" className="mini sell" disabled={busy} onClick={() => onClose(p, part)}>{busy ? "…" : t("tCloseMkt")}</button>
        <input value={px} inputMode="decimal" onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => e.key === "Enter" && setTyped(null)} aria-label={t("tPrice")} />
        <button type="button" className="mini" disabled={busy || !(Number(px) > 0)} onClick={() => onClose(p, part, Number(px))}>{t("tCloseLmt")}</button>
        {onReverse && <button type="button" className="mini" data-tip={t("tReverseNote")} disabled={busy} onClick={() => onReverse(p)}>{t("tReverse")}</button>}
      </td>
    </tr>
  );
}

export function TradeBottom({ target, tkey, tab, onTab, acc, positions, orders, books, closing, onClose, onCancel, onAmend, tpsl, send, onNotice }: {
  target: ChartTarget;
  tkey: KeyRow | undefined;
  tab: BottomTab;
  onTab: (t: BottomTab) => void;
  acc: Acct;
  positions: LivePos[];
  orders: LiveOrder[];
  books: Record<string, OrderBook>;
  closing: Set<string>;
  onClose: (row: LivePos, fraction?: number, limitPx?: number) => void;
  onCancel: (row: LiveOrder) => void;
  onAmend: (row: LiveOrder, price: number, size?: number) => void;
  tpsl: (p: LivePos, leg: "tp" | "sl", px: number | null, opts?: TpslOpts) => void;
  send: (body: Record<string, unknown>) => void;
  onNotice?: (text: string) => void;
}) {
  const { t, lang } = useI18n();
  const [only, setOnly] = useState(() => localStorage.getItem("arb.tonly") === "1");
  const [trigger, setTrigger] = useState(""); // триггер TP/SL позиции: "" — как у биржи
  // развернуть, как на биржах: рынком в обратную сторону на двойной объём — только one-way и только открытая монета
  // (режим счёта знаем по ней); в hedge у каждой стороны своя позиция — так и говорим
  // как окно (ревью M10): режим знаем только у открытой монеты — другую в hedge не разворачиваем; подтверждение — карточкой
  const reverse = async (p: LivePos) => {
    if (!canReverse(p, target, acc.lever?.spec?.hedge)) return onNotice?.(t("tReverseNo"));
    const side = p.side === "long" ? "sell" : "buy";
    const card = orderCard(t, side, { ...target, base: p.symbol.split("/")[0] }, p.demo, null, String(+(2 * p.size).toPrecision(8)));
    if (!await askCard({ ...card, title: `${t("tReverse")}: ${card.title}` })) return;
    send({ type: "place", venue: p.venue, kind: "perp", keyId: p.keyId, symbol: p.symbol, side, orderType: "market", size: 2 * p.size, confirmLive: !p.demo });
  };
  useEffect(() => {
    try {
      localStorage.setItem("arb.tonly", only ? "1" : "0");
    } catch {
      /* на сеанс */
    }
  }, [only]);
  // как окно: только ключ билета (ревью M10) — ордера и позиции другого ключа той же биржи здесь не трогаются
  const here = (r: { symbol: string }) => !only || r.symbol === target.symbol;
  const pos = hereFirst(ofKey(positions, tkey?.id, target.venue).filter((p) => p.size > 0 && here(p)), target.symbol);
  const ords = hereFirst(ofKey(orders, tkey?.id, target.venue).filter(here), target.symbol);
  // Как на бирже: все открытые ордера счёта на этом рынке — по монете или по всем монетам, в том числе не из ArbDesk.
  const coin = target.symbol.split("/")[0];
  const scope = (all: boolean) => cancelScope(orders, tkey?.id, target, all);
  const nHere = scope(false).length;
  const nAll = scope(true).length;
  const cancelAll = async (all: boolean) => {
    const list = scope(all);
    if (!tkey || !list.length || !await askCard({ live: false, text: t("tCancelAsk").replace("{what}", all ? t("tEveryCoin") : coin).replace("{n}", String(list.length)) })) return;
    send({ type: "cancel_all", keyId: tkey.id, venue: target.venue, kind: target.kind, symbol: all ? "" : target.symbol });
  };
  // UX-14: счётчик после названия, ненулевой — жирнее
  const tabs: [BottomTab, string, number | undefined][] = [
    ["pos", t("tPositions"), pos.length],
    ["orders", t("tOpenOrders"), ords.length],
    ["cond", t("tCond"), acc.cond?.length ?? 0],
    ["history", t("tOrderHist"), undefined],
    ["trades", t("tFills"), undefined],
    ...(target.kind === "perp" ? [["funding", t("tFunding"), undefined] as [BottomTab, string, undefined]] : []),
    ["assets", t("tAssets"), undefined],
  ];
  // UX-14: высоту тянут за верхний край (запоминается), двойной клик по вкладкам сворачивает до строки вкладок;
  // окно ниже 720 — свёрнута по умолчанию (fold -1). По содержимому не подстраивается: стакан не прыгает от нового ордера
  const [bset, setBset] = useState<{ h: number; fold: number }>(() => {
    try {
      return { h: 0, fold: -1, ...JSON.parse(localStorage.getItem("arb.tbottom") || "{}") };
    } catch {
      return { h: 0, fold: -1 };
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem("arb.tbottom", JSON.stringify(bset));
    } catch {
      /* на сеанс */
    }
  }, [bset]);
  const [vh, setVh] = useState(window.innerHeight);
  useEffect(() => {
    const on = () => setVh(window.innerHeight);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  const folded = bset.fold === 1 || (bset.fold === -1 && vh < 720);
  const toggle = () => setBset((b) => ({ ...b, fold: folded ? 0 : 1 }));
  const maxH = Math.max(140, vh * 0.6);
  const height = Math.min(maxH, Math.max(96, bset.h > 0 ? bset.h : 250));
  const grip = (e: React.PointerEvent) => {
    const y0 = e.clientY;
    const h0 = height;
    const move = (m: PointerEvent) => setBset((b) => ({ ...b, h: Math.min(maxH, Math.max(96, h0 - (m.clientY - y0))) }));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    e.preventDefault();
  };
  const err = tab === "history" || tab === "trades" || tab === "funding" || tab === "assets" || tab === "cond" ? acc.err[tab] : "";
  const rows = tab === "history" || tab === "trades" || tab === "funding" || tab === "assets" || tab === "cond" ? acc[tab] : null;
  const noRows = t(tkey ? "tEmpty" : "tNoKey"); // пустая таблица — одно сообщение по центру, как noRows в TradeView.qml
  const empty = (cols: number) => <tr className="empty-row"><td colSpan={cols}>{err ? <span className="neg">{srvText(err, lang)}</span> : rows === null && tkey ? "…" : noRows}</td></tr>;
  return (
    <section className={`t-bottom${folded ? " folded" : ""}`} style={folded ? undefined : { height }}>
      {!folded && <div className="t-grip" onPointerDown={grip} onDoubleClick={() => setBset((b) => ({ ...b, h: 0 }))} />}
      <div className="t-tabs" onDoubleClick={(e) => {
        const el = e.target as HTMLElement; // по вкладкам или пустому месту строки, не по кнопкам и флажкам
        if (el === e.currentTarget || el.closest(".t-tab, .grow")) toggle();
      }}>
        {/* FV-06: вкладки — плашка с таблеткой, как Tabs.qml; справа «Только этот символ», затем «TP/SL по:» */}
        <div className="seg t-btabs">
          {tabs.map(([id, label, cnt]) => (
            <button key={id} type="button" className={`t-tab${id === tab ? " on" : ""}${cnt ? " n" : ""}`} onClick={() => { onTab(id); if (folded) setBset((b) => ({ ...b, fold: 0 })); }}>
              {label}{cnt === undefined ? null : ` ${cnt}`}
            </button>
          ))}
        </div>
        <div className="grow" />
        {(tab === "pos" || tab === "orders") && (
          <label className="t-check"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> {t("tThisSymbol")}</label>
        )}
        {tab === "pos" && target.kind === "perp" && (
          <>
            <span className="t-by">{t("tTpslBy")}</span>
            <span className="seg" data-tip={t("tTrigger")}>
              {[["", t("tTrigDefault")], ["last", "last"], ["mark", "mark"]].map(([v, l]) => (
                <button key={v} type="button" className={v === trigger ? "on" : ""} onClick={() => setTrigger(v)}>{l}</button>
              ))}
            </span>
          </>
        )}
        {tab === "orders" && nHere > 0 && (
          <button type="button" className="mini sell" onClick={() => cancelAll(false)}>{t("tCancelHere").replace("{coin}", coin)} · {nHere}</button>
        )}
        {tab === "orders" && nAll > 0 && (
          <button type="button" className="mini sell" onClick={() => cancelAll(true)}>{t("tCancelEvery")} · {nAll}</button>
        )}
        <button type="button" className="mini t-fold" aria-label={t(folded ? "tUnfold" : "tFold")} data-tip={t(folded ? "tUnfold" : "tFold")} onClick={toggle}>{folded ? "▴" : "▾"}</button>
      </div>
      {!folded && <div className="t-table">
        <table className={`rows-${tab}`}>
          {tab === "pos" && (
            <>
              <thead><tr><th>{t("tSymbol")}</th><th>{t("tPosition")}</th><th>{t("tEntry")}</th><th>{t("tMark")}</th><th>{t("tLiq")}</th><th>{t("tPnl")} / {t("tRoe")}</th><th className="c-tpsl">TP / SL</th><th className="t-close" />{/* Н-23: как в окне — у колонки кнопок закрытия нет заголовка */}</tr></thead>
              <tbody>
                {pos.map((p) => (
                  <PosRow key={`${p.keyId}|${p.kind}|${p.symbol}|${p.side}`} p={p} book={books[`${p.venue}|${p.symbol}`]}
                    busy={closing.has(`pos:${p.keyId}|${p.symbol}|${p.side}`)} onClose={onClose} tpsl={tpsl} trigger={trigger}
                    onReverse={p.kind === "perp" ? reverse : undefined} />
                ))}
                {!pos.length && <tr className="empty-row"><td colSpan={8}>{noRows}</td></tr>}
              </tbody>
            </>
          )}
          {tab === "orders" && (
            <>
              <thead><tr><th>{t("tSymbol")}</th><th>{t("tSide")}</th><th>{t("tPrice")}</th><th>{t("tSize")}</th><th /></tr></thead>
              <tbody>
                {ords.map((o) => <OrderRow key={`${o.keyId}|${o.id}`} o={o} onAmend={onAmend} onCancel={onCancel} />)}
                {!ords.length && <tr className="empty-row"><td colSpan={5}>{noRows}</td></tr>}
              </tbody>
            </>
          )}
          {tab === "cond" && (
            <>
              <thead><tr><th>{t("tSymbol")}</th><th>{t("tcKind")}</th><th>{t("tcWhere")}</th><th>{t("tSide")}</th><th>{t("tcTrig")}</th><th>{t("tPrice")}</th><th>{t("tSize")}</th><th>{t("tcState")}</th><th /></tr></thead>
              <tbody>
                {acc.cond?.length ? acc.cond.map((r) => (
                  <tr key={r.id}>
                    <td>{r.symbol}</td>
                    <td>{r.kind === "oco" ? "OCO" : t(r.kind === "trailing" ? "tcTrail" : "tcStop")}</td>
                    <td className={r.src === "client" ? "warn" : "muted"}>{t(r.src === "client" ? "tcClient" : "tcNative")}</td>
                    <td className={["buy", "long"].includes(r.positionSide || r.side) ? "pos" : "neg"}>{sideText(t, r.positionSide || r.side)}</td>
                    <td>{r.kind === "trailing"
                      ? `${r.callbackPct ? `${r.callbackPct}%` : n(r.callback)}${r.activation ? ` · ${t("tcFrom")} ${n(r.activation)}` : ""}${r.level ? ` · ${t("tcLevel")} ${n(r.level)}` : ""}`
                      : r.trigger ? `${n(r.trigger)} ${r.by || ""}` : "—"}</td>
                    <td>{r.price ? n(r.price) : r.kind === "stop_entry" ? t("tMarket") : "—"}</td>
                    <td>{r.size ?? r.notional ?? (r.kind === "trailing" ? t("tcWhole") : "—")}</td>
                    <td>{r.state}</td>
                    <td className="t-act">{r.state === "open" && tkey ? (
                      <button type="button" className="mini sell" onClick={() => send({ type: "cond_cancel", keyId: tkey.id, confirmLive: !tkey.demo,
                        venue: target.venue, kind: target.kind, symbol: target.symbol, orderId: r.id })}>{t("tCancel")}</button>) : null}</td>
                  </tr>
                )) : empty(9)}
              </tbody>
            </>
          )}
          {tab === "history" && (
            <>
              <thead><tr><th>{t("tTime")}</th><th>{t("tSymbol")}</th><th>{t("tSide")}</th><th>{t("tPrice")}</th><th>{t("tFilled")}</th><th>{t("tStatus")}</th><th data-tip={t("tReasonNote")}>{t("tReason")}</th><th>{t("tFee")}</th></tr></thead>
              <tbody>
                {acc.history?.length ? [...acc.history].sort((a, b) => (b.ts || 0) - (a.ts || 0)).map((r) => (
                  <tr key={r.id}>
                    <td>{when(r.ts, lang)}</td><td>{r.symbol} <i className="muted">{r.type}{r.reduceOnly ? " · reduce" : ""}</i></td>
                    <td className={r.side === "buy" ? "pos" : "neg"}>{sideText(t, r.side)}</td>
                    <td>{r.average ? n(r.average) : n(r.price)}</td><td>{r.filled ?? "—"} / {r.size ?? "—"}</td>
                    <td>{r.status}</td><td className="muted" data-tip={r.reason ? "" : t("tReasonNote")}>{r.reason || (r.status === "closed" || r.status === "open" ? "" : "—")}</td>
                    <td>{r.fee != null ? `${r.fee} ${r.feeCur || ""}` : "—"}</td>
                  </tr>
                )) : empty(8)}
              </tbody>
            </>
          )}
          {tab === "trades" && (
            <>
              <thead><tr><th>{t("tTime")}</th><th>{t("tSymbol")}</th><th>{t("tSide")}</th><th>{t("tPrice")}</th><th>{t("tSize")}</th><th>{t("tFee")}</th></tr></thead>
              <tbody>
                {acc.trades?.length ? [...acc.trades].sort((a, b) => (b.ts || 0) - (a.ts || 0)).map((r) => (
                  <tr key={r.id || `${r.orderId}${r.ts}`}>
                    <td>{when(r.ts, lang)}</td><td>{r.symbol}</td><td className={r.side === "buy" ? "pos" : "neg"}>{sideText(t, r.side)}</td>
                    <td>{n(r.price)}</td><td>{r.size}</td><td>{r.fee != null ? `${r.fee} ${r.feeCur || ""}` : "—"}{r.maker ? " · maker" : r.maker === false ? " · taker" : ""}</td>
                  </tr>
                )) : empty(6)}
              </tbody>
            </>
          )}
          {tab === "funding" && (
            <>
              <thead><tr><th>{t("tTime")}</th><th>{t("tSide")}</th><th>{t("tFundingAmt")}</th>
                <th className={acc.fundTotal && !acc.fundTotal.complete ? "warn" : "muted"} data-tip={acc.fundTotal?.issues.join("\n")}>
                  {acc.fundTotal?.total != null ? `${t("tFunding30")}: ${acc.fundTotal.total > 0 ? "+" : ""}${acc.fundTotal.total}${acc.fundTotal.complete ? "" : ` · ${t("tPartial")}`}` : ""}
                </th></tr></thead>
              <tbody>
                {acc.funding?.length ? acc.funding.map((r, i) => (
                  <tr key={`${r.ts}${i}`}>
                    <td>{when(r.ts, lang)}</td><td>{sideText(t, r.side)}</td>
                    <td className={r.amount >= 0 ? "pos" : "neg"}>{r.amount > 0 ? "+" : ""}{r.amount} {r.currency}</td><td />
                  </tr>
                )) : empty(4)}
              </tbody>
            </>
          )}
          {tab === "assets" && (
            <>
              <thead><tr><th>{t("tAssets")}</th><th>{t("tFree")}</th><th>{t("tInOrders")}</th><th>{t("tTotal")}</th></tr></thead>
              <tbody>
                {acc.assets?.length ? acc.assets.map((r) => (
                  <tr key={r.coin}><td>{r.coin}</td><td>{r.free ?? "—"}</td><td>{r.used ?? "—"}</td><td>{r.total ?? "—"}</td></tr>
                )) : empty(4)}
              </tbody>
            </>
          )}
        </table>
      </div>}
    </section>
  );
}

/** Статус торговой сессии ключа (ядро, trade_status) — в шапке «Торговли» после ключа, как TradeView.qml (FV-01);
 *  текст ошибки — подсказкой. */
export function SessionBadge({ keyId, kind }: { keyId?: string; kind: string }) {
  const { t } = useI18n();
  const [rows, setRows] = useState<{ keyId: string; kind: string; state: string; text?: string }[]>(() => lastWs("trade_status")?.rows ?? []);
  useWs("trade_status", (m) => setRows(m.rows ?? []));
  const st = keyId ? rows.find((r) => r.keyId === keyId && r.kind === kind) : null;
  if (!st?.state) return null;
  const label = ({ connecting: "tsConnecting", ok: "tsOk", reconnecting: "tsReconnecting", error: "tsError" } as const)[st.state as "ok"];
  return <span className={`t-status ${st.state}`} data-tip={st.text || undefined}><i />{label ? t(label) : st.state}</span>;
}
