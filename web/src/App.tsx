import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { SpreadChart } from "./Chart";
import { Venue, price } from "./Dom";
import { srvText, useI18n, type Msg } from "./i18n";
import { PanicButton } from "./Panic";
import { TipHost } from "./Tip";
import { bigUsd, setBig } from "./preview";
import { MarketWatch, addToWatch } from "./MarketWatch";
import { Palette, hit, openCoin, openPalette, type Command } from "./Palette";
import { Diary } from "./Diary";
import { Updates } from "./Updates";
import { Logout } from "./Auth";
import { emit, setSocket } from "./bus";
import { Keys, type KeyRow } from "./Keys";
import { PortfolioPage } from "./Portfolio";
import { Tabs } from "./Tabs";
import { Scalp, type ChartTarget } from "./Scalp";
import { ScalpPage } from "./scalp/ScalpPage";
import { ScalpButton } from "./scalp/ScalpButton";
import { openScalp, scalpUrl } from "./scalp/open";
import { useSc } from "./scalp/text";
import { HelpMenu, QuickStart, Tour, tourSeen } from "./Help";
import { useWs } from "./bus";
import { ConfirmHost, ask, choose, orderCard, type Card } from "./Confirm";
import { LegBooks, type Leg } from "./LegBooks";
import type {
  AlertEvent,
  CrossSpread,
  FundingRow,
  MarketKind,
  OrderBook,
  PairRow,
  Settings,
  TapeTrade,
  VenueId,
} from "./types";
import { VENUE_LABEL, type LiveOrder, type LivePos } from "./types";

import { TAB_IDS, TAB_SEP, notifyMsg, scanMsg, tabKey, type Tab } from "./tabIds";
import { priceGrp, px10 } from "./ladder";
// Pro-части веба: в публичной сборке их файлов нет — glob пуст, вкладки и команды скрыты (tools/export_public.py)
const PRO = import.meta.glob<Record<string, React.ComponentType<any>>>(
  ["./Bots.tsx", "./Tester.tsx", "./FundArb.tsx", "./Hooks.tsx", "./scalp/Screener.tsx"], { eager: true });
const { Bots } = PRO["./Bots.tsx"] ?? {};
const { Tester } = PRO["./Tester.tsx"] ?? {};
const { FundArb } = PRO["./FundArb.tsx"] ?? {};
const { Hooks } = PRO["./Hooks.tsx"] ?? {};
const { Screener } = PRO["./scalp/Screener.tsx"] ?? {};
const PRO_TAB: Partial<Record<Tab, unknown>> = { bots: Bots, screen: Screener, fundarb: FundArb };
const TABS = TAB_IDS.filter((id) => !(id in PRO_TAB) || PRO_TAB[id]);
const TOP_FOLDS = 5; // ступени шапки: [data-fold~="N"] в styles.css

type JLeg = { role: "buy" | "sell"; venue: VenueId; symbol: string; side: string; filled: number; avg: number | null; error: string | null; demo: boolean; keyId: string; exit?: { outside?: boolean; unknown?: boolean; checked?: boolean } | null;
  unknown?: boolean; checked?: boolean; fixes?: { unknown?: boolean; checked?: boolean }[] };
type JRow = {
  id: string; ts: number; kind: MarketKind; base: string; quote: string; notional: number; status: string;
  legs: JLeg[]; qtyBuy: number; qtySell: number; imbalance: number; entrySpreadPct: number | null; pnl: number | null; fees: number; tolPct: number; outside?: boolean;
};

type CoinRow = { venue: VenueId; symbol: string; bid: number; ask: number; volumeUsd: number; ageSec: number; ws: boolean; taker: number; odd?: boolean;
  maker?: number | null; postOnly?: string | null };

// Связка из любых двух бирж монеты: даже если спред отрицательный и её нет в таблице.
function legSpread(base: string, quote: string, kind: MarketKind, buy: CoinRow, sell: CoinRow, slip: number): CrossSpread {
  const spreadPct = ((sell.bid - buy.ask) / buy.ask) * 100;
  const fee = (buy.taker + sell.taker) * 2 * 100 + slip;
  return {
    id: `${kind}:${base}/${quote}:${buy.venue}->${sell.venue}`,
    base, quote, kind,
    buyVenue: buy.venue, sellVenue: sell.venue, buySymbol: buy.symbol, sellSymbol: sell.symbol,
    buyAsk: buy.ask, sellBid: sell.bid, spreadPct, netPct: spreadPct - fee, feesPct: fee - slip,
    volumeUsd: Math.min(buy.volumeUsd, sell.volumeUsd), ts: Date.now(),
  };
}

type Filters = {
  venues: VenueId[];
  kind: "" | MarketKind;
  quote: "" | "USDT" | "USDC";
  minSpread: number;
  minVol: number;
  netPos: boolean;
  hideBlocked: boolean;
  maxAgeMin: number;
  fundMin: number;
  fundPeriod: number;
  fundSign: "" | "+" | "-";
  pairCorr: number;
  pairZ: number;
  alertKind: "" | AlertEvent["kind"];
  watchOnly: boolean;
};

const NO_FILTERS: Filters = {
  venues: [], kind: "", quote: "", minSpread: 0, minVol: 0, netPos: false, hideBlocked: true, maxAgeMin: 0,
  fundMin: 0, fundPeriod: 0, fundSign: "", pairCorr: 0, pairZ: 0, alertKind: "", watchOnly: false,
};
const FILTER_KEY = "arb.filters";

function loadFilters(): Filters {
  try {
    return { ...NO_FILTERS, ...JSON.parse(localStorage.getItem(FILTER_KEY) || "{}") };
  } catch {
    return NO_FILTERS;
  }
}

function Seg<T extends string | number>({ label, value, options, onChange }: {
  label: string;
  value: T;
  options: [T, string][];
  onChange: (v: T) => void;
}) {
  return (
    <span className="flt-group">
      <em>{label}</em>
      <span className="flt-seg">
        {options.map(([v, text]) => (
          <button key={String(v)} type="button" className={v === value ? "on" : ""} onClick={() => onChange(v)}>
            {text}
          </button>
        ))}
      </span>
    </span>
  );
}

const VOL_OPTS: [number, string][] = [[0, "—"], [1e5, "100K"], [1e6, "1M"], [1e7, "10M"]]; // как FilterBar.qml окна

type FilterPatch = Partial<Filters> | ((f: Filters) => Partial<Filters>);

type VenueHealth = { venue: string; kind: MarketKind; error: string | null; ageSec: number | null; count: number };
type VenueStat = { state: "ok" | "slow" | "down"; text: string };

function venueStats(rows: VenueHealth[]): Record<string, VenueStat> {
  const out: Record<string, VenueStat> = {};
  for (const v of new Set(rows.map((r) => r.venue))) {
    const mine = rows.filter((r) => r.venue === v);
    const best = Math.min(...mine.map((r) => r.ageSec ?? Infinity));
    out[v] = {
      state: best <= 15 ? "ok" : best <= 60 ? "slow" : "down",
      text: mine.map((r) => `${r.kind}: ${r.ageSec == null ? "—" : `${r.ageSec}s`} · ${r.count}${r.error ? ` · ${r.error}` : ""}`).join("\n"),
    };
  }
  return out;
}

function FilterBar({ tab, f, set, vstat }: { tab: Tab; f: Filters; set: (patch: FilterPatch) => void; vstat: Record<string, VenueStat> }) {
  const { t, lang } = useI18n();
  // UX-25: на «Спредах» всё в одну строку; не влезает — котируемая, объём и флажки уходят в «Фильтры ▾».
  const barRef = useRef<HTMLDivElement>(null);
  const need = useRef(0);
  const [compact, setCompact] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const el = barRef.current;
    if (!el || tab !== "cross") return;
    // shortcut: полную ширину меряем только в развёрнутом виде; смена набора при свёрнутом (кнопка «Сбросить») не учтётся до разворота
    const fit = () => {
      if (!compact) {
        const kids = [...el.children] as HTMLElement[];
        need.current = kids.reduce((s, k) => s + k.offsetWidth, 0) + 14 * kids.length + 16;
      }
      setCompact(need.current > el.clientWidth);
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [tab, compact, lang]);
  useEffect(() => {
    if (!moreOpen) return;
    const off = (e: MouseEvent) => !moreRef.current?.contains(e.target as Node) && setMoreOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setMoreOpen(false);
    document.addEventListener("mousedown", off);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", off);
      document.removeEventListener("keydown", esc);
    };
  }, [moreOpen]);
  if (tab === "journal" || tab === "diary") return null;
  const any = t("fltAny");
  const all = t("fltAll");
  const venues = Object.keys(VENUE_LABEL) as VenueId[];
  const toggle = (v: VenueId) => set((cur) => ({ venues: cur.venues.includes(v) ? cur.venues.filter((x) => x !== v) : [...cur.venues, v] }));
  const dirty = JSON.stringify(f) !== JSON.stringify(NO_FILTERS);
  const quoteSeg = <Seg label={t("fltQuote")} value={f.quote} options={[["", all], ["USDT", "USDT"], ["USDC", "USDC"]]} onChange={(quote) => set({ quote })} />;
  // V-10: все фильтры — сегменты, как в окне
  const volPick = <Seg label={t("fltMinVol")} value={f.minVol} options={VOL_OPTS.map(([v, s]) => [v, v ? s : any])} onChange={(minVol) => set({ minVol })} />;
  const agePick = <Seg label={t("fltAge")} value={f.maxAgeMin} options={[[0, any], [15, `15${t("min")}`], [60, `1${t("hour")}`], [360, `6${t("hour")}`]]} onChange={(maxAgeMin) => set({ maxAgeMin })} />;
  const checks = (
    <>
      <label className="flt-group flt-check">
        <input type="checkbox" checked={f.netPos} onChange={(e) => set({ netPos: e.target.checked })} />
        {t("fltNet")}
      </label>
      <label className="flt-group flt-check">
        <input type="checkbox" checked={f.hideBlocked} onChange={(e) => set({ hideBlocked: e.target.checked })} />
        {t("fltBlocked")}
      </label>
      <label className="flt-group flt-check">
        <input type="checkbox" checked={f.watchOnly} onChange={(e) => set({ watchOnly: e.target.checked })} />
        {t("fltWatch")}
      </label>
    </>
  );
  return (
    <div className="filters" ref={barRef}>
      {tab !== "alerts" && tab !== "pairs" && (
        <span className="flt-group" data-tip={t("fltVenuesHint")}>
          <em>{t("fltVenues")}</em>
          <span className="flt-venues">
            {venues.map((v) => (
              <button
                key={v}
                type="button"
                className={f.venues.includes(v) ? "on" : ""}
                data-tip={`${VENUE_LABEL[v]}${vstat[v] ? `\n${srvText(vstat[v].text, lang)}` : ""}`}
                aria-pressed={f.venues.includes(v)}
                onClick={() => toggle(v)}
              >
                <img src={`/logos/${v}.svg`} alt={VENUE_LABEL[v]} />
                {vstat[v] && <i className={`vdot ${vstat[v].state}`} />}
              </button>
            ))}
          </span>
        </span>
      )}
      {tab === "cross" && (
        <>
          <Seg label={t("fltMarket")} value={f.kind} options={[["", all], ["perp", t("tFutTag")], ["spot", t("tSpotTag")]]} onChange={(kind) => set({ kind })} />
          {!compact && quoteSeg}
          <Seg label={t("fltMinSpread")} value={f.minSpread} options={[[0, any], [0.1, "0.1%"], [0.3, "0.3%"], [0.5, "0.5%"], [1, "1%"]]} onChange={(minSpread) => set({ minSpread })} />
          {!compact && volPick}
          {!compact && agePick}
          {!compact && checks}
          {compact && (() => {
            const n = (f.quote ? 1 : 0) + (f.minVol ? 1 : 0) + (f.maxAgeMin ? 1 : 0) + (f.netPos ? 1 : 0) + (f.hideBlocked ? 0 : 1) + (f.watchOnly ? 1 : 0);
            return (
              <span className="flt-more" ref={moreRef}>
                <button type="button" className={moreOpen ? "on" : ""} aria-expanded={moreOpen} onClick={() => setMoreOpen((v) => !v)}>
                  {t("fltMore")}{n ? ` · ${n}` : ""} ▾
                </button>
                {moreOpen && <div className="flt-pop">{quoteSeg}{volPick}{agePick}{checks}</div>}
              </span>
            );
          })()}
        </>
      )}
      {tab === "funding" && (
        <>
          <Seg label={t("fltQuote")} value={f.quote} options={[["", all], ["USDT", "USDT"], ["USDC", "USDC"]]} onChange={(quote) => set({ quote })} />
          {volPick}
          <label className="flt-group flt-check">
            <input type="checkbox" checked={f.watchOnly} onChange={(e) => set({ watchOnly: e.target.checked })} />
            {t("fltWatch")}
          </label>
          <Seg label={t("fltFund")} value={f.fundMin} options={[[0, any], [0.01, "0.01%"], [0.03, "0.03%"], [0.05, "0.05%"], [0.1, "0.1%"]]} onChange={(fundMin) => set({ fundMin })} />
          <Seg label={t("fltPeriod")} value={f.fundPeriod} options={[[0, all], [1, `1${t("hour")}`], [4, `4${t("hour")}`], [8, `8${t("hour")}`]]} onChange={(fundPeriod) => set({ fundPeriod })} />
          <Seg label={t("fltSign")} value={f.fundSign} options={[["", all], ["+", "+"], ["-", "−"]]} onChange={(fundSign) => set({ fundSign })} />
        </>
      )}
      {tab === "pairs" && (
        <>
          <Seg label={t("fltCorr")} value={f.pairCorr} options={[[0, any], [0.8, "0.80"], [0.85, "0.85"], [0.9, "0.90"], [0.95, "0.95"]]} onChange={(pairCorr) => set({ pairCorr })} />
          <Seg label={t("fltZ")} value={f.pairZ} options={[[0, any], [1, "1.0"], [1.5, "1.5"], [2, "2.0"], [2.5, "2.5"]]} onChange={(pairZ) => set({ pairZ })} />
        </>
      )}
      {tab === "alerts" && (
        <Seg
          label={t("fltType")}
          value={f.alertKind}
          options={[["", all], ["threshold", t("alThreshold")], ["velocity", t("alVelocity")], ["funding", t("alFunding")], ["watch", t("alWatch")]]}
          onChange={(alertKind) => set({ alertKind })}
        />
      )}
      {dirty && (
        <button type="button" className="flt-reset" onClick={() => set(NO_FILTERS)}>
          {t("fltReset")}
        </button>
      )}
    </div>
  );
}

type SortState = { key: string; dir: 1 | -1 } | null;
type SortGet<T> = Record<string, (row: T) => number | string | null | undefined>;

// Клик: по убыванию → по возрастанию → как пришло с сервера. Текстовые столбцы начинают с А→Я.
function useSort() {
  const [sort, setSort] = useState<SortState>(null);
  const toggle = (key: string, first: 1 | -1) =>
    setSort((p) => (!p || p.key !== key ? { key, dir: first } : p.dir === first ? { key, dir: -first as 1 | -1 } : null));
  return [sort, toggle] as const;
}

function sortRows<T>(rows: T[], sort: SortState, get: SortGet<T>): T[] {
  const f = sort && get[sort.key];
  if (!sort || !f) return rows;
  return [...rows].sort((a, b) => {
    const x = f(a);
    const y = f(b);
    if (x == null || (typeof x === "number" && Number.isNaN(x))) return 1; // пустые всегда внизу
    if (y == null || (typeof y === "number" && Number.isNaN(y))) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * sort.dir;
  });
}

function Th({ id, sort, onSort, text, children }: {
  id: string;
  sort: SortState;
  onSort: (key: string, first: 1 | -1) => void;
  text?: boolean;
  children: React.ReactNode;
}) {
  const on = sort?.key === id;
  return (
    <th
      className={`sortable ${on ? "on" : ""}`}
      aria-sort={on ? (sort!.dir === 1 ? "ascending" : "descending") : "none"}
      onClick={() => onSort(id, text ? 1 : -1)}
    >
      {children}
      <i>{on ? (sort!.dir === 1 ? "▲" : "▼") : "↕"}</i>
    </th>
  );
}

function keyState(rows: KeyRow[], venue?: string) {
  const mine = rows.filter((row) => row.venue === venue);
  if (!mine.length) return "none";
  if (mine.some((row) => !row.locked)) return "open";
  return "locked";
}

function fundText(n: number | null | undefined) {
  if (n == null || Number.isNaN(n)) return "—";
  const digits = Math.abs(n) >= 1 ? 2 : 3;
  return `${n > 0 ? "+" : ""}${n.toFixed(digits)}%`;
}

function fundClass(n: number | null | undefined) {
  if (n == null || Math.abs(n) < 0.00005) return "muted";
  return n > 0 ? "pos" : "neg";
}

function periodText(hours: number | null | undefined, unit: string) {
  if (hours == null) return "—";
  const n = Number.isInteger(hours) ? String(hours) : String(Math.round(hours * 10) / 10);
  return `${n}${unit}`;
}

function legFund(
  map: Map<string, FundingRow>,
  venue: string,
  base: string,
  quote: string,
  rate?: number | null,
  hours?: number | null,
) {
  const known = map.get(`${venue}|${base}|${quote}`);
  return { rate: rate ?? known?.fundingPct, hours: hours ?? known?.intervalH };
}



function replaceSlice<T extends { keyId: string; kind: string }>(prev: T[], keyId: string, kind: string, rows: T[]) {
  return [...prev.filter((row) => row.keyId !== keyId || row.kind !== kind), ...rows];
}

export function CloseButtons({ row, busy, onClose }: { row: LivePos; busy: boolean; onClose: (row: LivePos, fraction?: number) => void }) {
  const { t } = useI18n();
  if (busy) return <button type="button" className="mini sell" disabled>…</button>;
  return (
    <span className="close-btns" data-tip={t("blotCloseHint")}>
      {[0.25, 0.5].map((f) => (
        <button key={f} type="button" className="mini" onClick={() => onClose(row, f)}>{f * 100}%</button>
      ))}
      <button type="button" className="mini sell" onClick={() => onClose(row, 1)}>{t("blotClose")}</button>
    </span>
  );
}


/** Короткий сигнал об исполнении (WebAudio, без файлов). */
function beep() {
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.12, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.18);
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.2);
    osc.onended = () => void ctx.close();
  } catch {
    /* звук недоступен — остаётся уведомление в панели */
  }
}

/** Сводка выбранной связки: те же цифры, что в ленте, спред — по живому стакану. */
function SpreadFacts({ row, livePct, map, slip, now }: {
  row: CrossSpread;
  livePct: number | null;
  map: Map<string, FundingRow>;
  slip: number;
  now: number;
}) {
  const { t } = useI18n();
  const spread = livePct ?? row.spreadPct;
  const net = spread - (row.spreadPct - row.netPct); // минус те же комиссии и запас, что в ленте
  const perp = row.kind === "perp";
  const buy = legFund(map, row.buyVenue, row.base, row.quote, row.buyFundingPct, row.buyIntervalH);
  const sell = legFund(map, row.sellVenue, row.base, row.quote, row.sellFundingPct, row.sellIntervalH);
  const eight = perp ? eightFund(map, row) : null;
  const fees = (row.feesPct ?? 0).toFixed(3);
  return (
    <div className="spread-facts">
      <span>{t("spread")} <b className={spread > 0 ? "pos" : "neg"}>{spread.toFixed(3)}%</b></span>
      <span data-tip={t("feesHint", { fees, slip: String(slip) })}>{t("net")} <b className={net > 0 ? "pos" : "neg"}>{net.toFixed(3)}%</b></span>
      <span>{t("feesShort")} <b>{fees}%</b></span>
      {perp && (
        <>
          {/* FV-11: как сводка CoinPanel.qml — ставка с периодом одним значением, «8ч …» без подписи, выплата и «живёт» — значения */}
          <span data-tip={t("fundHead")}>{VENUE_LABEL[row.buyVenue]} <b className={fundClass(buy.rate)}>{fundText(buy.rate)} / {periodText(buy.hours, t("hour"))}</b></span>
          <span data-tip={t("fundHead")}>{VENUE_LABEL[row.sellVenue]} <b className={fundClass(sell.rate)}>{fundText(sell.rate)} / {periodText(sell.hours, t("hour"))}</b></span>
          <span data-tip={t("fund8hHead")}><b className={fundClass(eight)}>8{t("hour")} {fundText(eight)}</b></span>
        </>
      )}
      {row.fundNextPct != null && row.fundNextAt != null && row.fundNextAt > now && (
        <b className={fundClass(row.fundNextPct)}>
          {t("payIn", { pct: fundText(row.fundNextPct), left: lifeText((row.fundNextAt - now) / 1000, t("min"), t("hour")) })}
        </b>
      )}
      {row.ageSec != null && (
        <b className={row.ageSec > 3600 ? "warn" : "muted"}>
          {t("lives", { age: lifeText(row.ageSec, t("min"), t("hour")) })}
          {row.avgPct != null ? ` · ${t("avg1h", { pct: `${row.avgPct.toFixed(2)}%` })}` : ""}
        </b>
      )}
    </div>
  );
}

function eightFund(map: Map<string, FundingRow>, row: CrossSpread) {
  if (row.funding8hPct != null) return row.funding8hPct;
  const buy = legFund(map, row.buyVenue, row.base, row.quote, row.buyFundingPct, row.buyIntervalH);
  const sell = legFund(map, row.sellVenue, row.base, row.quote, row.sellFundingPct, row.sellIntervalH);
  if (buy.rate == null || sell.rate == null || !buy.hours || !sell.hours) return null;
  return sell.rate * (8 / sell.hours) - buy.rate * (8 / buy.hours);
}

function FundLine({
  map, venue, base, quote, rate, hours, hour, title,
}: {
  map: Map<string, FundingRow>;
  venue: string;
  base: string;
  quote: string;
  rate?: number | null;
  hours?: number | null;
  hour: string;
  title: string;
}) {
  const leg = legFund(map, venue, base, quote, rate, hours);
  return (
    <div className="fund-line" data-tip={title}>
      <span className={fundClass(leg.rate)}>{fundText(leg.rate)}</span>
      <span>{periodText(leg.hours, hour)}</span>
    </div>
  );
}

function lifeText(sec: number, min: string, hour: string) {
  const m = Math.max(0, Math.round(sec / 60));
  return m < 60 ? `${m}${min}` : `${Math.floor(m / 60)}${hour} ${m % 60}${min}`;
}

function ageText(hours: number, hour: string, day: string) {
  if (hours < 36) return `${Math.round(hours)}${hour}`;
  return `${Math.max(1, Math.round(hours / 24))}${day}`;
}

function histDate(ts: number, lang: string) {
  return new Date(ts).toLocaleDateString(lang === "ru" ? "ru-RU" : "en-GB", {
    day: "2-digit",
    month: "short",
    year: "2-digit",
  });
}

function money(n: number) {
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(0)}K`;
  return n.toFixed(0);
}

const JST_KEY = { open: "stOpen", partial: "stPartial", closed: "stClosed", failed: "stFailed", closing: "stClosing" } as const;
const jTime = (ts: number, lang: string) =>
  new Date(ts).toLocaleString(lang === "ru" ? "ru-RU" : "en-GB", { hour12: false, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

const ALERT_SIGN: Record<string, string> = { threshold: "↔", velocity: "⤴", funding: "%", watch: "★" };

// UX-27: одинаковые алерты одной монеты за минуту — одна строка «×N» (самая свежая; rows — новые сверху). Как fmt.group_alerts окна.
function groupAlerts(rows: AlertEvent[], windowMs = 60_000) {
  const out: { a: AlertEvent; n: number }[] = [];
  const head = new Map<string, { a: AlertEvent; n: number }>();
  for (const a of rows) {
    const key = a.base ? `${a.kind}|${a.market}|${a.base}` : `${a.kind}||${a.title}`;
    const h = head.get(key);
    if (h && h.a.ts - (a.ts || 0) <= windowMs) {
      h.n += 1;
      continue;
    }
    const g = { a, n: 1 };
    head.set(key, g);
    out.push(g);
  }
  return out;
}

function researchText(status: string, t: ReturnType<typeof useI18n>["t"]) {
  if (!status || status === "idle") return t("waiting");
  if (status === "грузим свечи") return t("loadingCandles");
  if (status === "мало ликвидных перпов") return t("fewPerps");
  if (status === "готово") return t("ready");
  const count = status.match(/^считаем (\d+)/);
  if (count) return t("counting", { n: count[1] });
  return status;
}

export function App() {
  if (location.pathname === "/scalp") return <ScalpPage />; // SC-WEB: форма «Скальпинг» своим окном; путь не меняется за жизнь страницы
  return <Main />;
}

function Main() {
  const { lang, t } = useI18n();
  const sc = useSc();
  // UX-28: строка статуса на «Роботах» — сколько роботов и сколько работает (снимок ядра bots; спрашивает Bots.tsx)
  const [bots, setBots] = useState<{ n: number; m: number } | null>(null);
  useWs("bots", (m: { runs?: { status: string }[]; dg?: { status: string }[] }) => {
    const rows = [...(m.runs || []), ...(m.dg || [])];
    setBots({ n: rows.length, m: rows.filter((r) => ["running", "starting", "waiting_key"].includes(r.status)).length });
  });
  const [tab, setTab] = useState<Tab>("cross");
  const [showTour, setShowTour] = useState<string | null>(null);
  // UX-23: первый запуск — быстрый старт из трёх шагов, полный тур — ссылкой в нём и в меню «☰»
  const [quick, setQuick] = useState(() => !tourSeen());
  const [keysAsk, setKeysAsk] = useState(0);
  const [liveOne, setLiveOne] = useState(false);
  // V-01: шапка сворачивается ступенями по своей фактической ширине (как TopBar.qml), а не по ширине окна:
  // пока содержимое шире шапки — следующая ступень (data-fold, правила в styles.css).
  const topRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const el = topRef.current;
    if (!el) return;
    // как TopBar.qml: уже 1600 — компактно (подписи фишек «котировки» и «Telegram» уходят, вкладки плотнее);
    // дальше по нехватке места (FV-03): поиск сужается сам, лупа, текст рефбэка, логотип, плашка рефбэка (ступени 2…5)
    const fit = () => {
      const over = () => el.scrollWidth > el.clientWidth;
      const fold = () => {
        let n = 1;
        el.dataset.fold = "";
        while (over() && n < TOP_FOLDS) el.dataset.fold = Array.from({ length: ++n - 1 }, (_, i) => i + 2).join(" ");
      };
      el.dataset.compact = el.clientWidth < 1600 ? "1" : "";
      fold();
      if (over() && !el.dataset.compact) {
        el.dataset.compact = "1";
        fold();
      }
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    // фишки и подписи меняют ширину (ключи, «Паника», язык, рефбэк, статус) — следим за каждым элементом шапки
    el.querySelectorAll(":scope > *, .tools > *, .tray").forEach((x) => ro.observe(x));
    return () => ro.disconnect();
  }, []);
  const [chartTarget, setChartTarget] = useState<ChartTarget>(() => {
    try {
      return { venue: "binance", symbol: "BTC/USDT:USDT", kind: "perp", base: "BTC", ...JSON.parse(localStorage.getItem("arb.target") || "{}") };
    } catch {
      return { venue: "binance", symbol: "BTC/USDT:USDT", kind: "perp", base: "BTC" };
    }
  });
  const openChart = useCallback((next: ChartTarget) => {
    setChartTarget(next);
    try {
      localStorage.setItem("arb.target", JSON.stringify(next));
    } catch {
      /* без хранилища — до перезагрузки */
    }
    setTab("chart");
  }, []);
  // обзор рынка и палитра команд (клавиши настраиваются, хранятся в браузере)
  const [mw, setMw] = useState<null | "list" | "spec">(null);
  // Р2: группы «Спреды, Пары, Фандинг, Алерты │ Графики, Торговля, Связки, Портфель │ Дневник, Роботы»; Alt+1…0 — слева направо
  const [tester, setTester] = useState(false);
  const commands: Command[] = [
    ...TABS.map((id, i) => ({ id: `tab:${id}`, title: t(id === "portfolio" ? "pwCmdTab" : (`cmdTab_${id}` as Msg)), key: tabKey(i), run: () => setTab(id) })),
    { id: "drop:mwDrop", title: t("cmdWatch"), key: "Ctrl+Shift+M", run: () => { setTab("chart"); setMw((v) => (v ? null : "list")); } },
    { id: "watch:add", title: t("cmdWatchAdd"), key: "Ctrl+D", run: () => addToWatch(chartTarget) },
    { id: "spec", title: t("cmdSpec"), key: "", run: () => { setTab("chart"); setMw("spec"); } },
    ...(Tester ? [{ id: "tester", title: t("cmdTester"), key: "", run: () => { setTab("chart"); setTester(true); } }] : []),
    { id: "kind:toggle", title: t("cmdKind"), key: "Ctrl+P",
      run: () => openCoin(chartTarget.base, chartTarget.kind === "perp" ? "spot" : "perp", chartTarget.venue, openChart) },
    // без run — исполняют Scalp (B/S/X/H) и обработчик C ниже через hit()
    // Р5: закрытие позиции — Shift+X / Shift+H
    ...(["B", "S", "H", "X", "C"] as const).map((k) => ({ id: `trade:${k}`, title: t(`cmdTrade_${k}` as Msg), key: (k === "H" || k === "X" ? "Shift+" : "") + k })),
  ];
  const spreadSortState = useSort();
  const pairSortState = useSort();
  const fundSortState = useSort();
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState<Filters>(loadFilters);
  const patchFilters = (patch: FilterPatch) => setFilters((f) => ({ ...f, ...(typeof patch === "function" ? patch(f) : patch) }));
  const viewRef = useRef("");
  const scanRef = useRef("");
  const notifyRef = useRef("");
  const tgRef = useRef<HTMLDivElement>(null);
  const [spreads, setSpreads] = useState<CrossSpread[]>([]);
  const [spreadTotal, setSpreadTotal] = useState(0);
  const [pairs, setPairs] = useState<PairRow[]>([]);
  const [funding, setFunding] = useState<FundingRow[]>([]);
  const [alerts, setAlerts] = useState<AlertEvent[]>([]);
  const [jrows, setJrows] = useState<JRow[]>([]);
  const [tolPct, setTolPct] = useState(0.2);
  const [settings, setSettings] = useState<Settings | null>(null);
  const starred = useMemo(() => settings?.watch ?? [], [settings?.watch]);
  const saveSettings = async (patch: Partial<Settings>) => {
    const saved = await fetch("/api/settings", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(patch),
    }).then(async (r) => {
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || r.statusText); // R9: порог бота вне пределов — ядро объяснило почему
      return j;
    });
    setSettings(saved);
  };
  const toggleWatch = (base: string) =>
    void saveSettings({ watch: starred.includes(base) ? starred.filter((b) => b !== base) : [...starred, base] });
  const [vstat, setVstat] = useState<Record<string, VenueStat>>({});
  useEffect(() => {
    const load = () =>
      void fetch("/api/health")
        .then((r) => r.json())
        .then((h) => setVstat(venueStats(h.quotes || [])))
        .catch(() => undefined);
    load();
    const id = window.setInterval(load, 10_000);
    return () => window.clearInterval(id);
  }, []);
  const [candleN, setCandleN] = useState(0);
  const [foot, setFootText] = useState(""); // Н-13: «N строк · на чч:мм:сс» Портфеля и Дневника
  useEffect(() => {
    const on = (e: Event) => setFootText(String((e as CustomEvent).detail ?? ""));
    window.addEventListener("arb-foot", on);
    return () => window.removeEventListener("arb-foot", on);
  }, []);
  useWs("ui_candles", (m) => setCandleN(m.n));
  const [notify, setNotify] = useState(() => typeof Notification !== "undefined" && Notification.permission === "granted");
  const [showSettings, setShowSettings] = useState(false);
  const [selSpread, setSelSpread] = useState<CrossSpread | null>(null);
  const [coinRows, setCoinRows] = useState<CoinRow[]>([]);
  const coinKey = selSpread ? `${selSpread.base}|${selSpread.quote}|${selSpread.kind}` : "";
  useEffect(() => {
    setCoinRows([]);
    if (!coinKey) return;
    const [base, quote, kind] = coinKey.split("|");
    let stop = false;
    const load = () =>
      fetch(`/api/coin?base=${encodeURIComponent(base)}&quote=${encodeURIComponent(quote)}&kind=${kind}`)
        .then((r) => r.json())
        .then((d) => !stop && setCoinRows(d.rows || []))
        .catch(() => {});
    void load();
    const id = window.setInterval(load, 1000);
    return () => {
      stop = true;
      window.clearInterval(id);
    };
  }, [coinKey]);
  const [selPair, setSelPair] = useState<PairRow | null>(null);
  const [books, setBooks] = useState<Record<string, OrderBook>>({});
  const [tapes, setTapes] = useState<Record<string, TapeTrade[]>>({});
  const [extraSubs, setExtraSubs] = useState<{ venue: string; symbol: string; kind: string }[]>([]);
  // источник стакана и ленты графика, как feed_src окна: ключ билета demo — demo-биржа этого ключа, иначе живой рынок (V-06)
  const [feed, setFeed] = useState<{ demo?: true; keyId?: string }>({});
  const [zPoints, setZPoints] = useState<{ ts: number; z: number }[] | null>(null);
  const zRef = useRef(zPoints);
  zRef.current = zPoints;
  const pairId = useRef(selPair?.id);
  pairId.current = selPair?.id;
  const histLock = useRef(false);
  const histEnd = useRef(false);
  const [histEma, setHistEma] = useState(true);
  const [research, setResearch] = useState("");
  const [wsOk, setWsOk] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [quoteAt, setQuoteAt] = useState(0);
  const [flash, setFlash] = useState<Record<string, number>>({});
  const [notice, setNotice] = useState<string | null>(null);
  const [orders, setOrders] = useState<LiveOrder[]>([]);
  const [positions, setPositions] = useState<LivePos[]>([]);
  // Закрытие отправлено, ответа ещё нет: кнопка заблокирована, чтобы двойной клик не ушёл вторым ордером.
  const [closing, setClosing] = useState<Set<string>>(new Set());
  // Закрытие позиции: кнопки ждут нового размера с биржи (иначе второе «50%» считается от старого). Ключ → размер до закрытия.
  const closeWait = useRef(new Map<string, number>());
  const unclose = (keys: string[]) => {
    if (!keys.length) return;
    keys.forEach((k) => closeWait.current.delete(k));
    setClosing((c) => {
      const next = new Set(c);
      keys.forEach((k) => next.delete(k));
      return next;
    });
  };
  const posSeen = useRef(new Set<string>());
  const [quote, setQuote] = useState(100);
  // «Стаканы ног» на «Спредах» и мейкер для их лимиток (по умолчанию включён) — помним в браузере, как QSettings окна
  const stored = (k: string, dflt: boolean) => {
    try {
      const v = localStorage.getItem(k);
      return v == null ? dflt : v === "1";
    } catch {
      return dflt;
    }
  };
  const [legOn, setLegOnState] = useState(() => stored("arb.legbooks", false));
  const [legPost, setLegPostState] = useState(() => stored("arb.legPostOnly", true));
  const keep = (k: string, on: boolean) => {
    try {
      localStorage.setItem(k, on ? "1" : "0");
    } catch {
      /* на сеанс */
    }
  };
  const setLegOn = (on: boolean) => { setLegOnState(on); keep("arb.legbooks", on); };
  const setLegPost = (on: boolean) => { setLegPostState(on); keep("arb.legPostOnly", on); };
  const [legKey, setLegKey] = useState<Record<string, string>>({}); // ключ ноги по бирже — выбран явно (ревью H2)
  // Шаг стакана в тиках по рынку (venue|symbol), помним в браузере.
  const [groups, setGroups] = useState<Record<string, number>>(() => {
    try {
      return JSON.parse(localStorage.getItem("arb.group") || "{}");
    } catch {
      return {};
    }
  });
  const setGroup = (key: string, n: number) =>
    setGroups((g) => {
      const next = { ...g, [key]: n };
      try {
        localStorage.setItem("arb.group", JSON.stringify(next));
      } catch {
        /* приватное окно — на сеанс */
      }
      return next;
    });
  const [sound, setSoundState] = useState(() => {
    try {
      return localStorage.getItem("arb.sound") !== "0";
    } catch {
      return true;
    }
  });
  const setSound = (on: boolean) => {
    setSoundState(on);
    try {
      localStorage.setItem("arb.sound", on ? "1" : "0");
    } catch {
      /* на сеанс */
    }
    if (on && typeof Notification !== "undefined" && Notification.permission === "default") void Notification.requestPermission().then((p) => setNotify(p === "granted"));
  };
  const soundRef = useRef(sound);
  soundRef.current = sound;
  const tRef = useRef(t);
  tRef.current = t;
  // сокет открыт один раз — клик по уведомлению берёт свежий openAlert (актуальный список спредов)
  const openAlertRef = useRef<(a: AlertEvent) => void>(() => {});
  const positionsRef = useRef<LivePos[]>([]);
  // Сигнал и уведомление: исполнение ордера, закрытие позиции.
  const ding = (text: string) => {
    setNotice(text);
    if (!soundRef.current) return;
    beep();
    if (document.hidden && typeof Notification !== "undefined" && Notification.permission === "granted") {
      new Notification("ArbDesk", { body: text, tag: "fill" });
    }
  };
  const quoteCcy = "USDT";
  const [keys, setKeys] = useState<KeyRow[]>([]);
  const onKeys = useMemo(() => (rows: KeyRow[]) => setKeys(rows), []);
  const wsRef = useRef<WebSocket | null>(null);
  const watchRef = useRef<{ venue: string; symbol: string; kind: string; tape?: boolean }[]>([]);
  const feedRef = useRef({ at: "", demo: false }); // стакан и лента открытой монеты — только из её источника
  const feedSig = useRef("");
  const prevSpread = useRef(new Map<string, number>());

  useEffect(() => {
    const clock = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(clock);
  }, []);

  // Поиск и фильтры применяет сервер ко всем спредам и фандингу, а не только к присланным верхним строкам.
  useEffect(() => {
    try {
      localStorage.setItem(FILTER_KEY, JSON.stringify(filters));
    } catch {
      /* приватное окно — фильтры просто не запомнятся */
    }
    // «только избранное» при пустом списке — пустая таблица, а не всё подряд
    const only = filters.watchOnly ? (starred.length ? starred : ["\u2205"]) : [];
    viewRef.current = JSON.stringify({ type: "view", q: search, ...filters, only });
    const id = window.setTimeout(() => {
      const ws = wsRef.current;
      if (ws && ws.readyState === 1) ws.send(viewRef.current);
    }, 200);
    return () => window.clearTimeout(id);
  }, [search, filters, starred]);

  // M7: видимость «Спредов»/«Фандинга» — ядру (вкладка приложения и вкладка браузера)
  useEffect(() => {
    const send = () => {
      scanRef.current = JSON.stringify(scanMsg(tab, document.visibilityState));
      const ws = wsRef.current;
      if (ws && ws.readyState === 1) ws.send(scanRef.current);
    };
    send();
    document.addEventListener("visibilitychange", send);
    return () => document.removeEventListener("visibilitychange", send);
  }, [tab]);

  // F-08: уведомления об алертах этой вкладки — ядру; частый опрос алертов только при них (или Telegram)
  useEffect(() => {
    notifyRef.current = JSON.stringify(notifyMsg(notify));
    const ws = wsRef.current;
    if (ws && ws.readyState === 1) ws.send(notifyRef.current);
  }, [notify]);

  useEffect(() => {
    if (!showSettings) return;
    const close = (e: MouseEvent) => {
      if (!tgRef.current?.contains(e.target as Node)) setShowSettings(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setShowSettings(false);
    };
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", onKey);
    };
  }, [showSettings]);

  useEffect(() => {
    void fetch("/api/settings")
      .then((r) => r.json())
      .then(setSettings);
    let ws: WebSocket | null = null;
    let stop = false;
    let retry = 0;
    const open = () => {
      if (stop) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      wsRef.current = ws;
      ws.onopen = () => {
        setWsOk(true);
        setSocket(ws);
        if (watchRef.current.length) ws?.send(JSON.stringify({ type: "books", books: watchRef.current }));
        if (viewRef.current) ws?.send(viewRef.current);
        if (scanRef.current) ws?.send(scanRef.current);
        if (notifyRef.current) ws?.send(notifyRef.current);
      };
      ws.onclose = (ev) => {
        if (ev.code === 4401) return location.reload();  // вход истёк или сброшен: показать форму входа
        setWsOk(false);
        if (!stop) retry = window.setTimeout(open, 1000);
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(String(ev.data)) as {
          type: string;
          rows?: unknown;
          alert?: AlertEvent;
          book?: OrderBook;
          venue?: string;
          symbol?: string;
          trades?: TapeTrade[];
          settings?: Settings;
          alerts?: AlertEvent[];
          research?: { status: string };
          text?: string;
          ok?: boolean;
          side?: string;
          price?: number | null;
          kind?: string;
          keyId?: string;
          big?: { usd: number; share: number };
          demo?: boolean;
        };
        emit(msg);
        if (msg.type === "hello") {
          setBig(msg.big); // порог «крупного ордера» — из ядра, как у окна (ревью N6)
          if (msg.settings) setSettings(msg.settings);
          if (msg.alerts) setAlerts(msg.alerts);
        }
        if (msg.type === "spreads") {
          const rows = msg.rows as CrossSpread[];
          const hit: Record<string, number> = {};
          const at = Date.now();
          for (const r of rows) {
            const old = prevSpread.current.get(r.id);
            if (old != null && Math.abs(old - r.spreadPct) >= 0.0005) hit[r.id] = at;
            prevSpread.current.set(r.id, r.spreadPct);
          }
          if (Object.keys(hit).length) setFlash((f) => ({ ...f, ...hit }));
          setQuoteAt(at);
          setSpreads(rows);
          setSpreadTotal((msg as { total?: number }).total ?? rows.length);
        }
        if (msg.type === "pairs") {
          setPairs(msg.rows as PairRow[]);
          if (msg.research) setResearch(msg.research.status);
        }
        if (msg.type === "funding") setFunding(msg.rows as FundingRow[]);
        if (msg.type === "orders" && msg.keyId && msg.kind) {
          setOrders((prev) => replaceSlice(prev, msg.keyId!, msg.kind!, (msg.rows || []) as LiveOrder[]));
        }
        if (msg.type === "positions" && msg.keyId && msg.kind) {
          posSeen.current.add(`${msg.keyId}|${msg.kind}`);
          const rows = (msg.rows || []) as LivePos[];
          const before = positionsRef.current.filter((p) => p.keyId === msg.keyId && p.kind === msg.kind && p.size > 0);
          before
            .filter((p) => !rows.some((r) => r.symbol === p.symbol && r.side === p.side && r.size > 0))
            .forEach((p) => ding(tRef.current("posClosedNote", { side: p.side || "", symbol: p.symbol })));
          positionsRef.current = replaceSlice(positionsRef.current, msg.keyId!, msg.kind!, rows);
          setPositions((prev) => replaceSlice(prev, msg.keyId!, msg.kind!, rows));
          const changed = [...closeWait.current].filter(([k, size]) => {
            const [keyId, symbol, side] = k.slice(4).split("|");
            if (keyId !== msg.keyId) return false;
            const now = rows.find((r) => r.symbol === symbol && r.side === side);
            return !now || now.size !== size;
          });
          unclose(changed.map(([k]) => k));
        }
        if (msg.type === "order_ack") {
          // Ошибка — разблокируем всё; успех — снимаем только связки, позиции ждут нового размера.
          if (!msg.ok) {
            closeWait.current.clear();
            setClosing(new Set());
          } else setClosing((c) => new Set([...c].filter((k) => closeWait.current.has(k))));
        }
        if (msg.type === "order_ack" && msg.text) setNotice(msg.text);
        if (msg.type === "fill" && msg.symbol) {
          ding(tRef.current("filledNote", { side: msg.side || "", symbol: msg.symbol, px: msg.price != null ? price(msg.price) : "mkt" }));
        }
        if (msg.type === "journal") setJrows((msg.rows as JRow[]) || []);
        if (msg.type === "alert" && msg.alert) {
          setAlerts((a) => [...a.slice(-80), msg.alert!]);
          if (document.hidden && typeof Notification !== "undefined" && Notification.permission === "granted") {
            const a = msg.alert;
            const n = new Notification(srvText(a.title, lang), { body: srvText(a.text, lang), tag: a.kind });
            n.onclick = () => { window.focus(); n.close(); openAlertRef.current(a); };
          }
        }
        const other = (venue?: string, symbol?: string, demo?: unknown) =>
          `${venue}|${symbol}` === feedRef.current.at && !!demo !== feedRef.current.demo; // demo-ключ — только demo-стакан, как окно
        if (msg.type === "book" && msg.book && !other(msg.book.venue, msg.book.symbol, msg.book.demo)) {
          setBooks((b) => ({ ...b, [`${msg.book!.venue}|${msg.book!.symbol}`]: msg.book! }));
        }
        if (msg.type === "tape" && msg.trades && msg.venue && msg.symbol && !other(msg.venue, msg.symbol, msg.demo)) {
          const key = `${msg.venue}|${msg.symbol}`;
          const add = msg.trades;
          setTapes((prev) => {
            const prevRows = prev[key] || [];
            const next = add.length > 8 ? add.slice(-40) : [...prevRows, ...add].slice(-40);
            return { ...prev, [key]: next };
          });
        }
      };
    };
    open();
    return () => {
      stop = true;
      window.clearTimeout(retry);
      ws?.close();
      wsRef.current = null;
      setSocket(null);
    };
  }, []);

  const watch = useMemo(() => {
    if (selSpread) {
      return [
        { venue: selSpread.buyVenue, symbol: selSpread.buySymbol, kind: selSpread.kind },
        { venue: selSpread.sellVenue, symbol: selSpread.sellSymbol, kind: selSpread.kind },
      ];
    }
    if (selPair) {
      return [
        { venue: selPair.yVenue, symbol: selPair.ySymbol, kind: "perp" as MarketKind },
        { venue: selPair.xVenue, symbol: selPair.xSymbol, kind: "perp" as MarketKind },
      ];
    }
    return [];
  }, [selSpread, selPair]);

  useEffect(() => {
    // На «Графиках» и «Торговле» подписываемся и на стакан/ленту выбранной монеты (сервер держит до 4 потоков на окно).
    const subs: { venue: string; symbol: string; kind: string; tape?: boolean }[] =
      tab === "chart" || tab === "trade" ? [...watch.filter((w) => w.venue !== chartTarget.venue || w.symbol !== chartTarget.symbol),
        { venue: chartTarget.venue, symbol: chartTarget.symbol, kind: chartTarget.kind, ...feed }] : [...watch];
    feedRef.current = tab === "chart" || tab === "trade" ? { at: `${chartTarget.venue}|${chartTarget.symbol}`, demo: !!feed.demo } : { at: "", demo: false };
    const at = `${chartTarget.venue}|${chartTarget.symbol}`;
    if (feedSig.current !== `${at}|${!!feed.demo}`) { // источник сменился (demo ↔ живой) — прежний стакан и лента не годятся
      feedSig.current = `${at}|${!!feed.demo}`;
      setBooks(({ [at]: _b, ...rest }) => rest); // eslint-disable-line @typescript-eslint/no-unused-vars
      setTapes(({ [at]: _t, ...rest }) => rest); // eslint-disable-line @typescript-eslint/no-unused-vars
    }
    // доп. графики раскладки — только лента; одна монета на двух графиках — один поток
    if (tab === "chart") extraSubs.forEach((x) => !subs.some((y) => y.venue === x.venue && y.symbol === x.symbol && y.kind === x.kind) && subs.push({ ...x, tape: true }));
    watchRef.current = subs;
    const ws = wsRef.current;
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "books", books: subs }));
  }, [watch, wsOk, tab, chartTarget, extraSubs, feed]);

  useEffect(() => {
    if (!selPair) {
      setZPoints(null);
      return;
    }
    let stop = false;
    histEnd.current = false;
    histLock.current = false;
    const id = selPair.id;
    void fetch(`/api/pairs/${id}`)
      .then((r) => r.json())
      .then((d) => {
        if (!stop) setZPoints(d?.points || null);
      })
      .catch(() => {
        if (!stop) setZPoints(null);
      });
    return () => {
      stop = true;
    };
  }, [selPair]);

  const askOlderZ = useCallback(() => {
    const id = selPair?.id;
    const oldest = zRef.current?.[0]?.ts;
    if (!id || !oldest || histLock.current || histEnd.current) return;
    histLock.current = true;
    const n = zRef.current?.length || 0;
    void fetch(`/api/pairs/${id}?until=${oldest - 1}`)
      .then((r) => r.json())
      .then((d) => {
        if (pairId.current !== id) return;
        const next = (d?.points || []) as { ts: number; z: number }[];
        if (next.length <= n) histEnd.current = true;
        else setZPoints(next);
      })
      .catch(() => {})
      .finally(() => {
        histLock.current = false;
      });
  }, [selPair]);

  const q = search.toUpperCase();
  const [spreadSort, onSpreadSort] = spreadSortState;
  const [pairSort, onPairSort] = pairSortState;
  const [fundSort, onFundSort] = fundSortState;
  const spreadRows = spreads.filter(
    (r) =>
      !q ||
      r.base.includes(q) ||
      VENUE_LABEL[r.buyVenue].toUpperCase().includes(q) ||
      VENUE_LABEL[r.sellVenue].toUpperCase().includes(q),
  );
  const pairRows = sortRows(pairs.filter((r) =>
    (!q || r.y.includes(q) || r.x.includes(q)) &&
    (!filters.venues.length || (filters.venues.includes(r.yVenue) && filters.venues.includes(r.xVenue))) &&
    Math.abs(r.corr) >= filters.pairCorr &&
    Math.abs(r.z) >= filters.pairZ), pairSort, {
    pair: (r) => `${r.y}/${r.x}`,
    corr: (r) => r.corr,
    coint: (r) => r.cointP,
    z: (r) => Math.abs(r.z),
    life: (r) => (r.halfLifeBars >= 999 ? null : r.halfLifeBars),
    payoff: (r) => r.winRate,
  });
  const fundRows = sortRows(funding.filter((r) => !q || r.base.includes(q)), fundSort, {
    venue: (r) => VENUE_LABEL[r.venue as keyof typeof VENUE_LABEL] || r.venue,
    pair: (r) => r.base,
    funding: (r) => r.fundingPct,
    period: (r) => r.intervalH,
    basis: (r) => r.basisPct,
    volume: (r) => r.volumeUsd,
  });
  const fundByLeg = useMemo(() => {
    const map = new Map<string, FundingRow>();
    for (const row of funding) map.set(`${row.venue}|${row.base}|${row.quote}`, row);
    return map;
  }, [funding]);
  const shownSpreads = sortRows(spreadRows, spreadSort, {
    pair: (r) => r.base,
    buy: (r) => VENUE_LABEL[r.buyVenue],
    sell: (r) => VENUE_LABEL[r.sellVenue],
    spread: (r) => r.spreadPct,
    net: (r) => r.netPct,
    volume: (r) => r.volumeUsd,
  });

  const coinBuy = selSpread && coinRows.find((r) => r.venue === selSpread.buyVenue);
  const coinSell = selSpread && coinRows.find((r) => r.venue === selSpread.sellVenue);
  const fee = settings?.slippagePct ?? 0.05;
  const liveSpread = selSpread
    ? spreads.find((r) => r.id === selSpread.id) ||
      (coinBuy && coinSell ? legSpread(selSpread.base, selSpread.quote, selSpread.kind, coinBuy, coinSell, fee) : selSpread)
    : null;
  const chooseLeg = (role: "buy" | "sell", row: CoinRow) => {
    if (!liveSpread) return;
    const buy = role === "buy" ? row : coinRows.find((r) => r.venue === liveSpread.buyVenue);
    const sell = role === "sell" ? row : coinRows.find((r) => r.venue === liveSpread.sellVenue);
    if (!buy || !sell || buy.venue === sell.venue) return;
    const next = legSpread(liveSpread.base, liveSpread.quote, liveSpread.kind, buy, sell, fee);
    setSelSpread(spreads.find((r) => r.id === next.id) || next);
  };
  // Лимитка ноги по цене уровня: тот же place ядра, что у «Графиков» (risk.check, integrity, client_id — там).
  // LIVE — карточкой; крупная (правило ядра BIG_ORDER) — карточкой всегда, и на demo. Как legs.place окна.
  const placeLeg = async (role: "buy" | "sell", leg: Leg, key: KeyRow | undefined, px: number) => {
    const name = VENUE_LABEL[leg.venue as VenueId] || leg.venue;
    if (!key) {
      setNotice(t(keys.filter((k) => k.venue === leg.venue && !k.locked).length > 1 ? "lbPickKey" : "chNoKey", { venue: name }));
      return;
    }
    if (!(px > 0) || !(quote > 0)) return;
    const amount = `${quote} USDT`;
    const text = `${role === "buy" ? t("tBuy") : t("tSell")} ${leg.symbol} @ ${priceGrp(px, lang)} · ${amount} · ${name}`;
    const card = orderCard(t, role, leg, key.demo, priceGrp(px, lang), amount, legPost ? [[t("tPost"), "✓"]] : []);
    if (bigUsd(quote) ? !await ask({ ...card, note: t("opBigAsk"), text: `${t("opBigAsk")}\n${text}?` }) : !await liveOk(key.demo, text, card)) return;
    sendTrade({ type: "place", keyId: key.id, confirmLive: !key.demo, venue: leg.venue, kind: leg.kind, symbol: leg.symbol,
      side: role, price: px, notional: quote, postOnly: legPost });
  };
  const legsShown = tab === "cross" && legOn && !!selSpread;
  // UX-24: последняя связка по выбранной монете — итог виден там же, где её открыли
  const lastPair = liveSpread
    ? jrows.filter((r) => r.base === liveSpread.base && r.quote === liveSpread.quote && r.kind === liveSpread.kind)
        .reduce<JRow | null>((m, r) => (!m || (r.ts || 0) > (m.ts || 0) ? r : m), null)
    : null;
  const leftBook = watch[0] ? books[`${watch[0].venue}|${watch[0].symbol}`] || null : null;
  const rightBook = watch[1] ? books[`${watch[1].venue}|${watch[1].symbol}`] || null : null;
  const buyPx = leftBook?.asks[0]?.price || liveSpread?.buyAsk;
  const sellPx = rightBook?.bids[0]?.price || liveSpread?.sellBid;
  const livePct = buyPx && sellPx ? ((sellPx - buyPx) / buyPx) * 100 : null;
  const age = quoteAt ? Math.max(0, (now - quoteAt) / 1000) : null;
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const sendTrade = (body: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== 1) {
      setNotice(t("wsDown"));
      return;
    }
    ws.send(JSON.stringify(body));
  };
  // Несколько открытых ключей на бирже — пользователь выбирает явно (карточкой), молча не берём ни один.
  const pickKey = async (venue: string) => {
    const mine = keys.filter((row) => row.venue === venue && !row.locked);
    if (mine.length <= 1) return mine[0];
    const i = await choose({ live: false, title: VENUE_LABEL[venue as VenueId] || venue, text: t("pickKeyCard"),
      choices: mine.map((row) => `${row.demo ? "demo" : "LIVE"} · ${row.id}`) });
    return i == null ? undefined : mine[i];
  };
  // Боевой ключ: каждое действие, кроме отмены, — через подтверждение (UX-06: ордер — карточкой с полосой LIVE).
  // Сервер без него откажет.
  const liveOk = async (demo: boolean, text: string, card?: Card) =>
    demo || ask(card ? { ...card, live: true } : { live: true, text: `${t("liveConfirm")}\n${text}` });
  const openPair = async () => {
    if (!liveSpread) return;
    if (keyState(keys, liveSpread.buyVenue) !== "open" || keyState(keys, liveSpread.sellVenue) !== "open") {
      setNotice(t("needKeys"));
      return;
    }
    const kb = await pickKey(liveSpread.buyVenue);
    const ks = kb && await pickKey(liveSpread.sellVenue);
    if (!kb || !ks) return;
    const demo = kb.demo && ks.demo;
    const what = `${liveSpread.base} ${liveSpread.kind}: ${VENUE_LABEL[liveSpread.buyVenue]} → ${VENUE_LABEL[liveSpread.sellVenue]} · ${quote} ${quoteCcy}`;
    // крупная нога — карточка всегда, и на demo (F-04)
    if (!(bigUsd(quote) ? await ask({ live: !demo, text: `${t("opBigAsk")}\n${what}?` }) : await liveOk(demo, what))) return;
    sendTrade({
      type: "pair_open", kind: liveSpread.kind, notional: quote, tolPct, confirmLive: !demo,
      buy: { venue: liveSpread.buyVenue, symbol: liveSpread.buySymbol, keyId: kb.id },
      sell: { venue: liveSpread.sellVenue, symbol: liveSpread.sellSymbol, keyId: ks.id },
    });
  };
  // Нога перпа, по ключу которой позиции уже пришли, а этой нет: закрыли на бирже вручную или ликвидировали.
  const legGone = (row: JRow, l: JLeg) => row.kind === "perp" && posSeen.current.has(`${l.keyId}|perp`)
    && !positions.some((p) => p.keyId === l.keyId && p.symbol === l.symbol && p.size > 0
      && p.side === (l.side === "buy" ? "long" : "short"));
  const dismissPair = (row: JRow) => {
    const failed = row.status === "failed";
    void ask({ live: false, text: t(failed ? "jDropAsk" : "jMarkAsk", { pair: `${row.base}/${row.quote} ${row.kind}` }) })
      .then((ok) => ok && sendTrade({ type: "pair_dismiss", id: row.id }));
  };
  // Клик по алерту (как openAlert окна): связка на «Спредах», если она ещё в списке, иначе график монеты.
  const openAlert = (a: AlertEvent) => {
    const row = a.spread ? spreads.find((r) => r.id === a.spread) : undefined;
    if (row) {
      setSelSpread(row);
      setSelPair(null);
      setTab("cross");
    } else if (a.venue && a.symbol) {
      openChart({ venue: a.venue as VenueId, symbol: a.symbol, kind: (a.market || "perp") as ChartTarget["kind"], base: a.base || a.symbol.split("/")[0] });
    }
  };
  openAlertRef.current = openAlert;
  const pairAct = async (row: JRow, type: "pair_fix" | "pair_close", action?: "chase" | "unwind") => {
    const demo = row.legs.every((l) => l.demo);
    if (type === "pair_close") {
      // Закрытие необратимо — подтверждаем и на demo; на live текст уже содержит предупреждение.
      const legs = row.legs.map((l) => `${VENUE_LABEL[l.venue as VenueId] || l.venue} ${l.side === "buy" ? "sell" : "buy"} ${(l.role === "buy" ? row.qtyBuy : row.qtySell).toPrecision(4)}`).join(" · ");
      const what = t("jCloseAsk", { pair: `${row.base}/${row.quote} ${row.kind}`, legs, tol: row.tolPct });
      if (!(demo ? await ask({ live: false, tone: "close", text: what }) : await liveOk(false, what))) return;
    } else if (!await liveOk(demo, `${row.base}: ${action}`)) return;
    if (type === "pair_close") setClosing((c) => new Set(c).add(`pair:${row.id}`));
    sendTrade({ type, id: row.id, action, confirmLive: !demo });
  };
  // цена и/или объём; что не поменялось — не шлём (bytx сам решит: amend или снять+выставить с тем же тегом)
  const amendOrder = async (row: LiveOrder, price: number, size?: number) => {
    const px = price && price !== row.price ? price : undefined;
    const sz = size && size !== row.size ? size : undefined;
    if (!px && !sz) return;
    const what = [px ? `${row.price} → ${px}` : "", sz ? `${row.size} → ${sz}` : ""].filter(Boolean).join(" · ");
    if (!await liveOk(row.demo, `${row.side === "buy" ? t("tBuy") : t("tSell")} ${row.symbol}: ${what} · ${row.venue}`)) return;
    sendTrade({
      type: "amend",
      keyId: row.keyId,
      confirmLive: !row.demo,
      venue: row.venue,
      kind: row.kind,
      symbol: row.symbol,
      orderId: row.id,
      side: row.side,
      ...(px ? { price: px } : {}),
      ...(sz ? { size: sz } : {}),
    });
  };
  const cancelOrder = (row: LiveOrder) => {
    sendTrade({ type: "cancel", keyId: row.keyId, venue: row.venue, kind: row.kind, symbol: row.symbol, orderId: row.id });
  };
  // Закрытие — без окна подтверждения: позиция уменьшается (reduce-only), скорость важнее. confirmLive сервер всё равно требует.
  const closePos = (row: LivePos, fraction = 1, limitPx?: number) => {
    const key = `pos:${row.keyId}|${row.symbol}|${row.side}`;
    if (closeWait.current.has(key)) return;
    // Лимитка на закрытие сразу размер не меняет — ждём только ответа сервера.
    if (!limitPx) {
      closeWait.current.set(key, row.size);
      window.setTimeout(() => unclose([key]), 4000); // биржа молчит — не держим кнопки вечно
    }
    setClosing((c) => new Set(c).add(key));
    sendTrade({
      type: "close", keyId: row.keyId, confirmLive: !row.demo, fraction,
      venue: row.venue, kind: row.kind, symbol: row.symbol, side: row.side,
      ...(limitPx ? { orderType: "limit", price: limitPx } : {}),
    });
  };
  // C — снять все свои ордера по открытым стаканам (связка или вкладка графика). По коду клавиши — работает и в русской раскладке.
  const cancelOpen = useRef(() => {});
  cancelOpen.current = () => {
    if (tab === "chart" || tab === "trade") return; // на графике и «Торговле» C обрабатывает Scalp: только ключ билета
    const legs: { venue: string; symbol: string; kind: string }[] = watch.filter(Boolean);
    orders.filter((o) => legs.some((l) => o.venue === l.venue && o.symbol === l.symbol && o.kind === l.kind)).forEach(cancelOrder);
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!hit(e, "trade:C") || e.repeat) return;
      if (e.target instanceof Element && e.target.closest("input, textarea, select, [contenteditable]")) return;
      e.preventDefault();
      cancelOpen.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <div className="app">
      <header className="top" ref={topRef}>
        <a className="sign" href="https://byttrade.com" target="_blank" rel="noreferrer">
          <span className="sign-marks" aria-hidden>
            {["binance", "bybit", "okx", "bitget"].map((id) => (
              <img key={id} src={`/logos/${id}.svg`} alt="" />
            ))}
          </span>
          <span className="sign-text">
            {t("signBefore")}<b>{t("signStrong")}</b>
          </span>
        </a>
        <div className="logo">
          <img src="/logos/byt.svg" alt="BYTtrade" />
          <span>Arb<b>Desk</b></span>
        </div>
        <Tabs
          items={TABS.map((id) => ({
            id,
            sep: TAB_SEP.has(id),
            label: t(({ cross: "spreads", pairs: "pairs", funding: "funding", chart: "chart", trade: "tTab", alerts: "alerts", journal: "journal",
              diary: "diary", bots: "bots", portfolio: "pfTitle", screen: "scrTab", fundarb: "faTab" } as const)[id]),
            // ступень 1 шапки — «Дневник» вместо «Дневник и PnL» (CSS)
            ...(id === "diary" ? { short: t("diaryShort") } : {}),
          }))}
          value={tab}
          onChange={(id) => setTab(id as Tab)}
        />
        <label className={`search-box ${search ? "on" : ""}`}>
          <svg viewBox="0 0 24 24" aria-hidden>
            <circle cx="11" cy="11" r="6.5" />
            <path d="m16 16 4.5 4.5" />
          </svg>
          <input
            type="search"
            aria-label={t("search")}
            placeholder={t("searchPh")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && setSearch("")}
          />
          {search && (
            <button type="button" className="search-clear" aria-label="clear" onClick={() => setSearch("")}>
              ×
            </button>
          )}
        </label>
        {/* B1: тесно — только лупа на своём месте; клик — палитра поиска монет и команд (⌘K), как в окне */}
        <button type="button" className="search-lupa" aria-label={t("search")} data-tip={t("searchPh")} onClick={openPalette}>
          <svg viewBox="0 0 24 24" aria-hidden>
            <circle cx="11" cy="11" r="6.5" />
            <path d="m16 16 4.5 4.5" />
          </svg>
        </button>
        <div className="grow" />
        <div className="tools">
        <Palette commands={commands} onPick={openChart} venue={chartTarget.venue} />
        <HelpMenu onTour={(ch) => setShowTour(ch || "")} onQuick={() => setQuick(true)} sound={sound} onSound={setSound} />
        <span className={`chip status ${wsOk ? "" : "off"}`}>
          <i className="dot" />
          <b>{wsOk ? "live" : "off"}</b>
          <span>{t("quotes")}</span>
          <span className="age">{age == null ? "—" : `${age.toFixed(1)}${t("sec")}`}</span>
        </span>
        {liveOne && <span className="live-one" aria-label={`${t("oneClickShort")} · LIVE`} data-tip={`${t("oneClickShort")} · LIVE`}>⚡</span>}
        {keys.some((k) => !k.locked) && <PanicButton onNotice={setNotice} />}
        <Keys onRows={onKeys} onPage={() => setTab("portfolio")} openAsk={keysAsk}
          openOn={(id) => ({ pos: positions.filter((p) => p.keyId === id && p.size > 0).length, ords: orders.filter((o) => o.keyId === id).length })} />
        <div className="wallet" ref={tgRef} data-tour="telegram">
          <button className={`chip ${showSettings ? "on" : ""}`} aria-label="Telegram" data-tip="Telegram" onClick={() => setShowSettings((v) => !v)}>
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path fill="currentColor" d="M21.6 3.4 2.4 10.8c-1.2.5-1.2 1.1-.2 1.4l4.9 1.5 1.9 5.9c.2.7.1 1 .9.9.4 0 .6-.2.8-.4l2.7-2.6 5.4 4c1 .6 1.7.3 2-.9l3.6-16.3c.4-1.4-.5-2.1-1.8-1.6zM8.7 13.6l8.8-5.5c.4-.3.8-.1.5.2l-7.5 6.8-.3 3.2-1.5-4.7z" />
            </svg>
            <span className="tg-text">Telegram</span>
          </button>
          {showSettings && settings && (
            <SettingsSheet
              value={settings}
              onClose={() => setShowSettings(false)}
              onSave={saveSettings}
            />
          )}
        </div>
        </div>
      </header>
      {quick && showTour == null && (
        <QuickStart tab={tab} done={[keys.some((k) => !k.locked), !!selSpread]} onKeys={() => setKeysAsk((n) => n + 1)}
          onTab={(id) => setTab(id as Tab)} onTour={() => { setQuick(false); setShowTour(""); }} onClose={() => setQuick(false)} />
      )}
      <ConfirmHost />
      <TipHost />
      {showTour != null && <Tour key={showTour} tab={tab} chapter={showTour || undefined} onTab={(id) => setTab(id as Tab)} onClose={() => setShowTour(null)} />}

      {tab === "chart" && tester && Tester && (
        <div className="tester-pop">
          <Tester venue={chartTarget.venue} symbol={chartTarget.symbol} kind={chartTarget.kind} tf="4h" onClose={() => setTester(false)} />
        </div>
      )}
      {tab === "diary" ? <Diary /> : tab === "portfolio" ? <PortfolioPage onTrade={openChart} /> : tab === "bots" && Bots ? <div className="diary"><Bots /></div>
        : tab === "screen" && Screener ? <div className="diary"><Screener onOpen={(venue: VenueId, kind: MarketKind, symbol: string) => {
            // окно и вкладка заблокированы — адрес формы в сообщении, его можно открыть вручную
            if (!openScalp({ venue, kind, symbol })) setNotice(`${sc.tx("popupLink")}: ${location.origin}${scalpUrl({ venue, kind, symbol })}`);
          }} /></div>
        : tab === "fundarb" && FundArb ? <div className="diary"><FundArb /></div>
        : tab === "chart" || tab === "trade" ? (
        <Scalp
          mode={tab}
          watch={<MarketWatch target={chartTarget} onPick={openChart} open={mw} onOpen={setMw} />}
          onTester={Tester && (() => setTester((v) => !v))}
          onNotice={setNotice}
          target={chartTarget}
          onTarget={openChart}
          keys={keys}
          positions={positions}
          orders={orders}
          books={books}
          tapes={tapes}
          closing={closing}
          send={sendTrade}
          liveOk={liveOk}
          onClose={closePos}
          onCancel={cancelOrder}
          onAmend={amendOrder}
          group={groups[`${chartTarget.venue}|${chartTarget.symbol}`] || 1}
          onGroup={(n) => setGroup(`${chartTarget.venue}|${chartTarget.symbol}`, n)}
          onExtra={setExtraSubs}
          onLiveOneClick={setLiveOne}
          onFeed={setFeed}
        />
      ) : (
      <div className="main">
        {/* V-10: фильтры над таблицей и панелью связки, во всю ширину, как в окне */}
        <FilterBar tab={tab} f={filters} set={patchFilters} vstat={vstat} />
        <div className={tab === "pairs" ? "left" : legsShown ? "left legs" : "left full"}>
          <div className="table-wrap">
            {tab === "cross" && (
              <table>
                <thead>
                  <tr>
                    <Th id="pair" text sort={spreadSort} onSort={onSpreadSort}>{t("pair")}</Th>
                    <Th id="buy" text sort={spreadSort} onSort={onSpreadSort}>{t("buy")}</Th>
                    <Th id="sell" text sort={spreadSort} onSort={onSpreadSort}>{t("sell")}</Th>
                    <Th id="spread" sort={spreadSort} onSort={onSpreadSort}>{t("spread")}</Th>
                    <Th id="net" sort={spreadSort} onSort={onSpreadSort}>{t("net")}</Th>
                    <Th id="volume" sort={spreadSort} onSort={onSpreadSort}>{t("volume")}</Th>
                  </tr>
                </thead>
                <tbody>
                  {!shownSpreads.length && <tr className="empty-row"><td colSpan={6}>{t(spreadTotal ? "noneFiltered" : "connecting")}</td></tr>}
                  {shownSpreads.map((r) => {
                    const eight = r.kind === "perp" ? eightFund(fundByLeg, r) : null;
                    const both = r.spreadPct > 0 && eight != null && eight > 0.00005;
                    return (
                    <tr
                      key={r.id}
                      className={`${both ? "fund-spread" : ""} ${selSpread?.id === r.id ? "sel" : ""} ${now - (flash[r.id] || 0) < 800 ? "flash" : ""}`}
                      onClick={() => {
                        setSelSpread(r);
                        setSelPair(null);
                      }}
                    >
                      <td className="pair">
                        <button
                          type="button"
                          className={`star ${starred.includes(r.base) ? "on" : ""}`}
                          aria-label={t(starred.includes(r.base) ? "watchDel" : "watchAdd")}
                          data-tip={t(starred.includes(r.base) ? "watchDel" : "watchAdd")}
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleWatch(r.base);
                          }}
                        >
                          {starred.includes(r.base) ? "★" : "☆"}
                        </button>
                        {r.base}/{r.quote} <span className="muted">{t(r.kind === "perp" ? "tFutTag" : "tSpotTag")}</span>
                        {r.transfer && r.transfer !== "ok" && (
                          <span
                            className={`tr-flag ${r.transfer}`}
                            data-tip={r.transfer === "blocked"
                              ? t(r.transferWhy === "withdraw" ? "wdClosed" : "depClosed", { base: r.base, venue: VENUE_LABEL[r.transferVenue as VenueId] || "" })
                              : t("trUnknown")}
                            aria-label={r.transfer === "blocked" ? t(r.transferWhy === "withdraw" ? "wdClosed" : "depClosed", { base: r.base, venue: VENUE_LABEL[r.transferVenue as VenueId] || "" }) : t("trUnknown")}
                          >
                            {r.transfer === "blocked" ? "⛔" : "?"}
                          </span>
                        )}
                      </td>
                      <td className="leg">
                        <div className="leg-top">
                          <button type="button" className="leg-link acts" data-tip={t("legChart")}
                            onClick={(e) => { e.stopPropagation(); setSelSpread(r); setSelPair(null); openChart({ venue: r.buyVenue, symbol: r.buySymbol, kind: r.kind, base: r.base }); }}>
                            <Venue id={r.buyVenue} /> <span className="num">{r.buyAsk}</span>
                          </button>
                        </div>
                        {r.kind === "perp" && (
                          <FundLine
                            map={fundByLeg}
                            venue={r.buyVenue}
                            base={r.base}
                            quote={r.quote}
                            rate={r.buyFundingPct}
                            hours={r.buyIntervalH}
                            hour={t("hour")}
                            title={t("fundHead")}
                          />
                        )}
                      </td>
                      <td className="leg">
                        <div className="leg-top">
                          <button type="button" className="leg-link" data-tip={t("legChart")}
                            onClick={(e) => { e.stopPropagation(); setSelSpread(r); setSelPair(null); openChart({ venue: r.sellVenue, symbol: r.sellSymbol, kind: r.kind, base: r.base }); }}>
                            <Venue id={r.sellVenue} /> <span className="num">{r.sellBid}</span>
                          </button>
                        </div>
                        {r.kind === "perp" && (
                          <FundLine
                            map={fundByLeg}
                            venue={r.sellVenue}
                            base={r.base}
                            quote={r.quote}
                            rate={r.sellFundingPct}
                            hours={r.sellIntervalH}
                            hour={t("hour")}
                            title={t("fundHead")}
                          />
                        )}
                      </td>
                      <td className="leg">
                        <div className="pos">{r.spreadPct.toFixed(3)}%</div>
                        {r.execUsd != null && (
                          <div className={`fund-line ${r.execPct == null ? "neg" : r.execPct > 0 ? "pos" : "neg"}`}>
                            {r.execPct == null ? t("thinBook", { usd: money(r.execUsd) }) : `${t("onSize", { usd: money(r.execUsd) })} ${r.execPct.toFixed(3)}%`}
                          </div>
                        )}
                        {r.ageSec != null && (
                          <div className={`fund-line life ${r.ageSec > 3600 ? "old" : ""}`}>
                            {t("lives", { age: lifeText(r.ageSec, t("min"), t("hour")) })}
                            {r.avgPct != null ? ` · ${t("avg1h", { pct: `${r.avgPct.toFixed(2)}%` })}` : ""}
                          </div>
                        )}
                      </td>
                      <td className="leg">
                        <div
                          className={r.netPct > 0 ? "pos" : "neg"}
                          data-tip={t("feesHint", { fees: (r.feesPct ?? 0).toFixed(3), slip: String(settings?.slippagePct ?? 0) })}
                        >
                          {r.netPct.toFixed(3)}%
                        </div>
                        {r.kind === "perp" && (
                          <div className={`fund-line ${fundClass(eight)}`} data-tip={t("fund8hHead")}>
                            8{t("hour")} {fundText(eight)}
                          </div>
                        )}
                        {r.fundNextPct != null && r.fundNextAt != null && r.fundNextAt > now && (
                          <div className={`fund-line ${fundClass(r.fundNextPct)}`}>
                            {/* FV-16: на узком окне — короткая форма, как З7 в SpreadsView.qml («2ч 13м» → «2ч») */}
                            <span className="pay-full">{t("payIn", { pct: fundText(r.fundNextPct), left: lifeText((r.fundNextAt - now) / 1000, t("min"), t("hour")) })}</span>
                            <span className="pay-short">{t("payInShort", { pct: fundText(r.fundNextPct), left: lifeText((r.fundNextAt - now) / 1000, t("min"), t("hour")).split(" ")[0] })}</span>
                          </div>
                        )}
                      </td>
                      <td>{money(r.volumeUsd)}</td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            {tab === "pairs" && (
              <table>
                <thead>
                  <tr>
                    <Th id="pair" text sort={pairSort} onSort={onPairSort}>Y / X</Th>
                    <Th id="corr" sort={pairSort} onSort={onPairSort}>{t("colCorr")}</Th>
                    <Th id="coint" text sort={pairSort} onSort={onPairSort}>{t("colCoint")}</Th>
                    <Th id="z" sort={pairSort} onSort={onPairSort}>|z|</Th>
                    <Th id="life" text sort={pairSort} onSort={onPairSort}>{t("life")}</Th>
                    <Th id="payoff" sort={pairSort} onSort={onPairSort}>{t("payoff")}</Th>
                  </tr>
                </thead>
                <tbody>
                  {!pairRows.length && (
                    <tr className="empty-row"><td colSpan={6}>{pairs.length ? t("noneFiltered") : `${t("pairsLabel")} ${researchText(research, t)}`}</td></tr>
                  )}
                  {pairRows.map((r) => (
                    <tr
                      key={r.id}
                      className={selPair?.id === r.id ? "sel" : ""}
                      onClick={() => {
                        setSelPair(r);
                        setSelSpread(null);
                      }}
                    >
                      <td>
                        {r.y} / {r.x}
                      </td>
                      <td>{r.corr.toFixed(2)}</td>
                      <td>{r.cointP.toFixed(3)}</td>
                      <td className={Math.abs(r.z) >= 2 ? "neg" : "pos"}>{r.z.toFixed(2)}</td>
                      <td className="pair-life">
                        <span>{t("spreadLife")} {r.halfLifeBars >= 999 ? "—" : ageText(r.halfLifeHours ?? r.halfLifeBars * 4, t("hour"), t("day"))}</span>
                        <span>{t("cointLife")} {r.cointAgeBars == null ? "—" : r.cointAgeBars === 0 ? t("cointNone") : ageText(r.cointAgeBars * 4, t("hour"), t("day"))}</span>
                      </td>
                      <td>
                        {(r.winRate * 100).toFixed(0)}% · {r.trades} · {r.avgHours.toFixed(0)}{t("hour")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {tab === "funding" && (
              <table className="fund-tbl">
                {/* доли колонок как FundingView.qml: 0.2 / 0.16 / 0.16 / 0.14 / 0.16 / 0.18, всё по левому краю */}
                <colgroup><col style={{ width: "20%" }} /><col style={{ width: "16%" }} /><col style={{ width: "16%" }} />
                  <col style={{ width: "14%" }} /><col style={{ width: "16%" }} /><col style={{ width: "18%" }} /></colgroup>
                <thead>
                  <tr>
                    <Th id="venue" text sort={fundSort} onSort={onFundSort}>{t("venue")}</Th>
                    <Th id="pair" text sort={fundSort} onSort={onFundSort}>{t("pair")}</Th>
                    <Th id="funding" sort={fundSort} onSort={onFundSort}>{t("colFunding")}</Th>
                    <Th id="period" text sort={fundSort} onSort={onFundSort}>{t("fundPeriod")}</Th>
                    <Th id="basis" sort={fundSort} onSort={onFundSort}>{t("colBasis")}</Th>
                    <Th id="volume" sort={fundSort} onSort={onFundSort}>{t("volume")}</Th>
                  </tr>
                </thead>
                <tbody>
                  {!fundRows.length && <tr className="empty-row"><td colSpan={6}>{t(spreadTotal || funding.length ? "noneFiltered" : "connecting")}</td></tr>}
                  {fundRows.map((r) => (
                    <tr key={r.id}>
                      <td><Venue id={r.venue} /></td>
                      <td>{r.base}</td>
                      <td className={r.fundingPct >= 0 ? "pos" : "neg"}>{r.fundingPct.toFixed(4)}%</td>
                      <td>{periodText(r.intervalH, t("hour"))}</td>
                      <td className={r.basisPct >= 0 ? "pos" : "neg"}>{r.basisPct.toFixed(3)}%</td>
                      <td>{money(r.volumeUsd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {tab === "journal" && (
              <table className="fund-tbl">
                {/* доли колонок как JournalView.qml */}
                <colgroup>{[8, 13, 27, 10, 8, 9, 8, 17].map((p, i) => <col key={i} style={{ width: `${p}%` }} />)}</colgroup>
                <thead>
                  <tr>
                    <th>{t("jTime")}</th>
                    <th>{t("jPair")}</th>
                    <th>{t("jLegs")}</th>
                    <th>{t("jSize")}</th>
                    <th>{t("jEntry")}</th>
                    <th>{t("jStatus")}</th>
                    <th>PnL</th>
                    <th>{t("jActs")}</th>
                  </tr>
                </thead>
                <tbody>
                  {jrows.length === 0 && (
                    <tr className="empty-row"><td colSpan={8}>{t("noJournal")}</td></tr>
                  )}
                  {jrows.map((r) => (
                    <tr key={r.id}>
                      <td className="muted">{jTime(r.ts, lang)}</td>
                      <td>{r.base}/{r.quote} <span className="muted">{r.kind}{r.legs.every((l) => l.demo) ? " · demo" : " · LIVE"}</span></td>
                      <td className="leg">
                        {r.legs.map((l) => (
                          <div key={l.role} data-tip={l.error || ""} className={l.error ? "neg" : ""}>
                            <Venue id={l.venue} /> {l.side} {l.filled.toPrecision(4)}{l.avg ? ` @ ${price(l.avg)}` : ""}
                            {(r.status === "open" || r.status === "partial") && legGone(r, l) && (
                              <span className="gone" data-tip={t("jGoneHint")}> · {t("jGone")}</span>
                            )}
                          </div>
                        ))}
                      </td>
                      <td>{Math.min(r.qtyBuy, r.qtySell).toPrecision(4)}{Math.abs(r.imbalance) > 0 ? <div className="neg">Δ {r.imbalance.toPrecision(3)}</div> : null}</td>
                      <td>{r.entrySpreadPct == null ? "—" : `${r.entrySpreadPct.toFixed(3)}%`}</td>
                      <td className={`jst ${r.status}`}>{t(JST_KEY[r.status as "open"] || "stOpen")}</td>
                      <td className={r.pnl == null ? "muted" : r.pnl >= 0 ? "pos" : "neg"} data-tip={r.legs.some((l) => l.exit?.outside) ? t("jApproxHint") : undefined}>
                        {r.pnl == null ? "—" : `${r.legs.some((l) => l.exit?.outside) ? "≈ " : ""}${r.pnl >= 0 ? "+" : ""}${r.pnl.toFixed(2)}`}
                      </td>
                      <td className="acts">
                        {r.status === "partial" && (
                          <>
                            <button type="button" className="mini buy" data-tip={t("jChaseHint")} onClick={() => pairAct(r, "pair_fix", "chase")}>{t("jChase")}</button>
                            <button type="button" className="mini" data-tip={t("jUnwindHint")} onClick={() => pairAct(r, "pair_fix", "unwind")}>{t("jUnwind")}</button>
                          </>
                        )}
                        {(r.status === "open" || r.status === "partial") && (
                          <button type="button" className="mini sell" data-tip={t("jCloseHint")} disabled={closing.has(`pair:${r.id}`)} onClick={() => pairAct(r, "pair_close")}>{closing.has(`pair:${r.id}`) ? "…" : t("jClose")}</button>
                        )}
                        {(r.status === "open" || r.status === "partial") && (
                          <button type="button" className={`mini${r.legs.some((l) => legGone(r, l)) ? " warn" : ""}`} data-tip={t("jMarkHint")} onClick={() => dismissPair(r)}>{t("jMark")}</button>
                        )}
                        {r.status === "failed" && (
                          <button type="button" className="mini" data-tip={t("jDropHint")} onClick={() => dismissPair(r)}>{t("jDrop")}</button>
                        )}
                        {r.legs.some((l) => [l, ...(l.fixes || []), l.exit || {}].some((p) => p.unknown && !p.checked)) && (
                          <button type="button" className="mini warn" data-tip={t("jCheckHint")} onClick={() => sendTrade({ type: "pair_check", id: r.id })}>{t("jCheck")}</button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {tab === "alerts" && (
              <div className="alerts">
                {typeof Notification !== "undefined" && (
                  <button
                    type="button"
                    className="mini"
                    disabled={notify}
                    onClick={() => void Notification.requestPermission().then((p) => setNotify(p === "granted"))}
                  >
                    {t(notify ? "notifyOk" : "notifyOn")}
                  </button>
                )}
                {alerts.length === 0 && <div className="empty">{t("noAlerts")}</div>}
                {(() => {
                  const rows = groupAlerts([...alerts].reverse().filter((a) => !filters.alertKind || a.kind === filters.alertKind));
                  if (alerts.length && !rows.length) return <div className="empty">{t("noneFiltered")}</div>;
                  return rows.map(({ a, n }) => (
                    <div className={`alert${a.kind === "threshold" && (a.net ?? 0) < 0 ? " dim" : ""}${a.spread || a.symbol ? " go" : ""}`} key={a.id} data-tip={srvText(`${a.title}\n${a.text}`, lang)}
                      onClick={() => openAlert(a)}>
                      <span className="al-time">{new Date(a.ts).toLocaleTimeString(lang === "ru" ? "ru-RU" : "en-GB", { hour12: false })}</span>
                      <span className={`al-kind ${a.kind}`}>{ALERT_SIGN[a.kind] || "•"}</span>
                      <b>{srvText(a.title, lang)}</b>
                      {n > 1 && <span className="al-n">×{n}</span>}
                      <span className="al-line">{srvText(a.text, lang).split("\n").filter(Boolean).join(" · ")}</span>
                    </div>
                  ));
                })()}
              </div>
            )}
          </div>
          {legsShown && selSpread && (
            <div className="scalp-legs">
              <ScalpButton label={VENUE_LABEL[selSpread.buyVenue]} target={{ venue: selSpread.buyVenue, symbol: selSpread.buySymbol, kind: selSpread.kind, keyId: legKey[selSpread.buyVenue] }} />
              <ScalpButton label={VENUE_LABEL[selSpread.sellVenue]} target={{ venue: selSpread.sellVenue, symbol: selSpread.sellSymbol, kind: selSpread.kind, keyId: legKey[selSpread.sellVenue] }} />
            </div>
          )}
          {legsShown && selSpread && (
            <LegBooks id={selSpread.id} legs={{
              buy: { venue: selSpread.buyVenue, symbol: selSpread.buySymbol, kind: selSpread.kind, base: selSpread.base },
              sell: { venue: selSpread.sellVenue, symbol: selSpread.sellSymbol, kind: selSpread.kind, base: selSpread.base },
            }} books={books} tapes={tapes} orders={orders} positions={positions} keys={keys} legKey={legKey}
              onKey={(venue, id) => setLegKey((m) => ({ ...m, [venue]: id }))} amount={quote} onAmount={setQuote} postOnly={legPost} coin={coinRows}
              closing={closing} onPlace={placeLeg} onCancel={cancelOrder} onAmend={amendOrder} onClose={closePos} />
          )}
          <div className="pair-hist">
            <div className="pair-hist-cap">
              {selPair && zPoints && zPoints.length ? (
                <>
                  <b>{selPair.y} / {selPair.x}</b>
                  <span>{t("spreadLife")} {selPair.halfLifeBars >= 999 ? "—" : ageText(selPair.halfLifeHours ?? selPair.halfLifeBars * 4, t("hour"), t("day"))}</span>
                  <span>{t("cointLife")} {selPair.cointAgeBars == null ? "—" : selPair.cointAgeBars === 0 ? t("cointNone") : ageText(selPair.cointAgeBars * 4, t("hour"), t("day"))}</span>
                  <span>{histDate(zPoints[0].ts, lang)} – {histDate(zPoints[zPoints.length - 1].ts, lang)}</span>
                </>
              ) : (
                <span>{t("pairHist")}</span>
              )}
              <button type="button" className={histEma ? "on" : ""} aria-pressed={histEma} onClick={() => setHistEma((v) => !v)}>
                EMA 200
              </button>
            </div>
            {/* FV-15: без выбранной пары окно не рисует пустые оси — прячем, не размонтируя график */}
            <div className="pair-hist-body" style={{ visibility: selPair && zPoints?.length ? "visible" : "hidden" }}>
              <SpreadChart points={tab === "pairs" ? zPoints : null} ema={histEma} onOlder={askOlderZ} />
            </div>
          </div>
        </div>
        {tab === "cross" && (
        // V-08, V-09, V-11: панель связки как CoinPanel.qml окна — только на «Спредах»; графиков ног и стаканов нет
        <aside className="right coin-panel">
          {!liveSpread ? (
            <div className="pick-how">
              <b>{t("pickTitle")}</b>
              <ol>
                <li>{t("pickHow1")}</li>
                <li>{t("pickHow2")}</li>
                <li>{t("pickHow3")}</li>
              </ol>
            </div>
          ) : (<>
          <div className="arb-banner">
            <div className="leg">
              <b>{t("weBuy")}</b>
              <strong className="pos">
                <Venue id={liveSpread.buyVenue} />
                {buyPx ? <span className="num">{buyPx}</span> : null}
              </strong>
            </div>
            <div className="midpct">
              <b className={livePct == null ? "" : livePct > 0 ? "pos" : "neg"}>{livePct == null ? "—" : `${livePct.toFixed(3)}%`}</b>
              <span>{`${liveSpread.base}/${liveSpread.quote} ${t(liveSpread.kind === "perp" ? "tFutTag" : "tSpotTag")}`}</span>
            </div>
            <div className="leg" style={{ textAlign: "right" }}>
              <b>{t("weSell")}</b>
              <strong className="neg">
                {sellPx ? <span className="num">{sellPx}</span> : null}
                <Venue id={liveSpread.sellVenue} />
              </strong>
            </div>
          </div>
          <SpreadFacts row={liveSpread} livePct={livePct} map={fundByLeg} slip={settings?.slippagePct ?? 0} now={now} />
          <div className="pair-exec">
            <NumField className="pair-usd" positive value={quote} onChange={setQuote} />
            <span className="muted">{quoteCcy}</span>
            <span className="seg" data-tip={t("tol")}>
              {[0.1, 0.2, 0.5, 1].map((v) => (
                <button key={v} type="button" className={v === tolPct ? "on" : ""} onClick={() => setTolPct(v)}>±{v}%</button>
              ))}
            </span>
          </div>
          <button type="button" className="pair-open" data-tip={t("openPairHint")} onClick={openPair}>
            ⇄ {t("openPair", { usd: `${quote} ${quoteCcy}` })}
          </button>
          {/* «Стаканы ног» (блок под таблицей) и мейкер для их лимиток — как флажки CoinPanel.qml окна */}
          <div className="t-flags lb-toggles">
            <label className={`t-flag${legOn ? " on" : ""}`} data-tip={t("lbOnHint")}>
              <input type="checkbox" checked={legOn} onChange={(e) => setLegOn(e.target.checked)} /> {t("lbOn")}
            </label>
            {legOn && (
              <label className={`t-flag${legPost ? " on" : ""}`} data-tip={t("tPost")}>
                <input type="checkbox" checked={legPost} onChange={(e) => setLegPost(e.target.checked)} /> {t("tPostShort")}
              </label>
            )}
          </div>
            {liveSpread && lastPair && (() => {
              const r = lastPair;
              const live = r.status === "open" || r.status === "partial";
              const approx = r.legs.some((l) => l.exit?.outside);
              return (
                <div className={`last-pair${r.status === "partial" ? " warn" : ""}`}>
                  <div className="lp-head">
                    <b>{t("lpTitle")}</b>
                    <span className={`jst ${r.status}`}>{t(JST_KEY[r.status as "open"] || "stOpen")}</span>
                    <span className="muted">{jTime(r.ts, lang)}</span>
                  </div>
                  {r.legs.map((l) => (
                    <div key={l.role} className={l.error ? "neg" : ""} data-tip={l.error || ""}>
                      <Venue id={l.venue} /> {l.side} {l.filled.toPrecision(4)}{l.avg ? ` @ ${price(l.avg)}` : ""}
                      {live && legGone(r, l) && <span className="gone" data-tip={t("jGoneHint")}> · {t("jGone")}</span>}
                    </div>
                  ))}
                  <div className="lp-nums">
                    <span>{t("lpEntry", { got: r.entrySpreadPct == null ? "—" : `${r.entrySpreadPct.toFixed(3)}%`, want: `${liveSpread.spreadPct.toFixed(3)}%` })}</span>
                    <span className={r.pnl == null ? "muted" : r.pnl >= 0 ? "pos" : "neg"}>
                      PnL {r.pnl == null ? "—" : `${approx ? "≈ " : ""}${r.pnl >= 0 ? "+" : ""}${r.pnl.toFixed(2)}`}
                    </span>
                  </div>
                  <div className="lp-acts">
                    {r.status === "partial" && (
                      <>
                        <button type="button" className="mini buy" data-tip={t("jChaseHint")} onClick={() => pairAct(r, "pair_fix", "chase")}>{t("jChase")}</button>
                        <button type="button" className="mini" data-tip={t("jUnwindHint")} onClick={() => pairAct(r, "pair_fix", "unwind")}>{t("jUnwind")}</button>
                      </>
                    )}
                    {live && (
                      <button type="button" className="mini sell" data-tip={t("jCloseHint")} disabled={closing.has(`pair:${r.id}`)} onClick={() => pairAct(r, "pair_close")}>
                        {closing.has(`pair:${r.id}`) ? "…" : t("jClose")}
                      </button>
                    )}
                    <button type="button" className="link" onClick={() => setTab("journal")}>{t("lpAll")}</button>
                  </div>
                </div>
              );
            })()}
          <div className="coin-head">{t("coinAll")}</div>
          <CoinList rows={coinRows} buyVenue={liveSpread.buyVenue} sellVenue={liveSpread.sellVenue} onPick={chooseLeg} />
          </>)}
        </aside>
        )}
      </div>
      )}

      {notice && (
        <div className="toast" role="status">
          <span className="toast-mark warn">
            <svg viewBox="0 0 24 24" aria-hidden>
              <path d="M12 8v5" />
              <path d="M12 16.2h.01" />
            </svg>
          </span>
          <span>{srvText(notice, lang)}</span>
        </div>
      )}
      {/* V-12: слева — что видно на вкладке, как строка состояния окна; справа то, чего у окна нет:
          предупреждение о риске (коротко, полностью — в подсказке), пароль и версия */}
      <footer className="foot">
        <span className="foot-st">{
          tab === "cross" ? (spreads.length || spreadTotal ? `${shownSpreads.length} / ${spreadTotal} ${t("rows")}` : t("connecting"))
          : tab === "pairs" ? `${pairRows.length} ${t("rows")} · ${researchText(research, t)}`
          : tab === "funding" ? `${fundRows.length} ${t("rows")}`
          : tab === "alerts" ? `${alerts.filter((a) => !filters.alertKind || a.kind === filters.alertKind).length} ${t("rows")}`
          : tab === "journal" ? t("stPairs", { n: jrows.length, m: jrows.filter((r) => r.status === "open" || r.status === "partial").length })
          : tab === "bots" ? (bots ? t("stBots", bots) : "")
          : tab === "chart" || tab === "trade" ? `${chartTarget.symbol} · ${candleN} ${t("candles")}`
          : tab === "portfolio" || tab === "diary" ? foot
          : ""
        }</span>
        <span className="risk" data-tip={t("riskText")}>{t("riskText")}</span>
        <Logout />
        <Updates />
      </footer>

    </div>
  );
}

// «На всех биржах» как в окне (CoinPanel.qml): строка — биржа, ask (купить здесь), bid (продать здесь); лучшие подсвечены.
// Клик по цене — сменить ногу связки (только в вебе).
function CoinList({ rows, buyVenue, sellVenue, onPick }: {
  rows: CoinRow[];
  buyVenue: string;
  sellVenue: string;
  onPick: (role: "buy" | "sell", row: CoinRow) => void;
}) {
  const { t } = useI18n();
  const same = rows.filter((r) => !r.odd);
  const minAsk = Math.min(...same.map((r) => r.ask));
  const maxBid = Math.max(...same.map((r) => r.bid));
  return (
    <div className="coin-list">
      {rows.map((r) => (
        <div
          key={r.venue}
          className={`coin-row ${r.venue === buyVenue ? "is-buy" : ""} ${r.venue === sellVenue ? "is-sell" : ""} ${r.ageSec > 10 || r.odd ? "stale" : ""}`}
          data-tip={`${VENUE_LABEL[r.venue] || r.venue} · ${r.ws ? "WS" : "REST"} · ${r.ageSec}s · ${money(r.volumeUsd)}${r.odd ? `\n${t("oddCoin")}` : ""}`}
        >
          <Venue id={r.venue} />
          <button type="button" className={`px ask ${r.ask === minAsk ? "best" : ""}`} disabled={r.venue === sellVenue}
            data-tip={r.venue === sellVenue ? t("sameVenue") : t("buyHere")} onClick={() => onPick("buy", r)}>
            {px10(r.ask)}
          </button>
          <button type="button" className={`px bid ${r.bid === maxBid ? "best" : ""}`} disabled={r.venue === buyVenue}
            data-tip={r.venue === buyVenue ? t("sameVenue") : t("sellHere")} onClick={() => onPick("sell", r)}>
            {px10(r.bid)}
          </button>
        </div>
      ))}
    </div>
  );
}

/** Число своим текстом: «1.» и «0,5» набираются, показывается с точкой, как в окне (V-20); наружу — число. */
function NumField({ value, onChange, positive, className }: { value: number; onChange: (n: number) => void; positive?: boolean; className?: string }) {
  const [text, setText] = useState(String(value));
  useEffect(() => { if (Number(text.replace(",", ".")) !== value) setText(String(value)); }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <input className={className} inputMode="decimal" value={text} onChange={(e) => {
      setText(e.target.value);
      const n = Number(e.target.value.replace(",", "."));
      if (e.target.value.trim() && Number.isFinite(n) && (positive ? n > 0 : n >= 0)) onChange(n);
    }} />
  );
}

function SettingsSheet({
  value,
  onClose,
  onSave,
}: {
  value: Settings;
  onClose: () => void;
  onSave: (s: Settings) => Promise<void>;
}) {
  const { t } = useI18n();
  const [s, setS] = useState(value);
  const [test, setTest] = useState("");
  // R9: как в окне (SettingsDrop.qml) — пороги ботов проверяем до отправки, вне пределов форма не закрывается
  const save = async () => {
    const bad = Object.entries(s.botLimits || {}).some(([k, [lo, hi]]) => {
      const v = s[k as keyof Settings] as number;
      return !(v >= lo && v <= hi);
    });
    if (bad) {
      setTest(t("botLimitErr"));
      return false;
    }
    try {
      await onSave(s);
      return true;
    } catch (e) {
      setTest((e as Error).message);
      return false;
    }
  };
  return (
    <div className="tg-drop">
      <div className="tg-head">
        <b>Telegram</b>
        <button type="button" className="ghost" onClick={onClose}>
          ×
        </button>
      </div>
      <p className="tg-note">{t("tgNote")}</p>
      <label className="field">
        <span>{t("botToken")}</span>
        <input value={s.telegramToken} autoComplete="off" onChange={(e) => setS({ ...s, telegramToken: e.target.value })} />
      </label>
      <label className="field">
        <span>{t("chatId")}</span>
        <input value={s.telegramChatId} autoComplete="off" onChange={(e) => setS({ ...s, telegramChatId: e.target.value })} />
      </label>
      <div className="row2">
        <label className="field">
          <span>{t("spreadMin")}</span>
          <NumField value={s.minSpreadPct} onChange={(v) => setS({ ...s, minSpreadPct: v })} />
        </label>
        <label className="field">
          <span>{t("widen")}</span>
          <NumField value={s.velocityPct} onChange={(v) => setS({ ...s, velocityPct: v })} />
        </label>
      </div>
      <div className="row2">
        <label className="field">
          <span>{t("windowSec")}</span>
          <NumField value={s.velocityWindowSec} onChange={(v) => setS({ ...s, velocityWindowSec: v })} />
        </label>
        <label className="field">
          <span>{t("cooldown")}</span>
          <NumField value={s.cooldownSec} onChange={(v) => setS({ ...s, cooldownSec: v })} />
        </label>
      </div>
      <div className="row2">
        <label className="field">
          <span>{t("minVol")}</span>
          <NumField value={s.minVolumeUsd} onChange={(v) => setS({ ...s, minVolumeUsd: v })} />
        </label>
        <label className="field">
          <span>{t("fundingPct")}</span>
          <NumField value={s.minFundingPct} onChange={(v) => setS({ ...s, minFundingPct: v })} />
        </label>
      </div>
      <div className="row2">
        <label className="field">
          <span>{t("tgMax")}</span>
          <NumField value={s.tgMaxPerMin} onChange={(v) => setS({ ...s, tgMaxPerMin: v })} />
        </label>
        <label className="field">
          <span>{t("quoteAge")}</span>
          <NumField value={s.maxQuoteAgeSec} onChange={(v) => setS({ ...s, maxQuoteAgeSec: v })} />
        </label>
      </div>
      <div className="row2">
        <label className="field">
          <span>{t("slippage")}</span>
          <NumField value={s.slippagePct} onChange={(v) => setS({ ...s, slippagePct: v })} />
        </label>
        <label className="field">
          <span>{t("sizeUsd")}</span>
          <NumField value={s.sizeUsd} onChange={(v) => setS({ ...s, sizeUsd: v })} />
        </label>
      </div>
      <div className="row2">
        <label className="field">
          <span>{t("watchNet")}</span>
          <NumField value={s.watchNetPct} onChange={(v) => setS({ ...s, watchNetPct: v })} />
        </label>
        <label className="field">
          <span>{t("liqAlert")}</span>
          <NumField value={s.liqAlertPct} onChange={(v) => setS({ ...s, liqAlertPct: v })} />
        </label>
      </div>
      {Bots && <><div className="row2">
        <label className="field">
          <span>{t("botMinVol")}</span>
          <NumField value={s.botMinVolumeUsd} onChange={(v) => setS({ ...s, botMinVolumeUsd: v })} />
        </label>
        <label className="field">
          <span>{t("botBand")}</span>
          <NumField value={s.botPriceBandPct} onChange={(v) => setS({ ...s, botPriceBandPct: v })} />
        </label>
      </div>
      <p className="tg-note">{t("botLimitsTip")}</p></>}
      {/* V-20: как в окне (SettingsDrop.qml) — автообновление ядра и bytx */}
      <Seg label={t("autoUpdate")} value={s.autoUpdate || "on"} options={[["on", t("updOn")], ["notify", t("updNotify")], ["off", t("updOff")]]}
        onChange={(autoUpdate) => setS({ ...s, autoUpdate })} />
      {/* R1: как в окне (SettingsDrop.qml) — Python-роботы только в режиме разработчика, ядро проверяет само */}
      {Bots && <label className="flt-check">
        <input type="checkbox" checked={s.robotsDev === true} onChange={(e) => setS({ ...s, robotsDev: e.target.checked })} />
        <span>{t("robotsDev")}</span>
      </label>}
      {Bots && <p className="tg-note dev-warn">{t("robotsDevWarn")}</p>}
      {Hooks && <Hooks />}
      <div className="tg-actions drop-foot">
        <button
          type="button"
          className="ghost"
          onClick={async () => {
            if (!(await save())) return;
            const r = await fetch("/api/telegram/test", { method: "POST" }).then((x) => x.json());
            setTest(r.ok ? t("sent") : r.error || t("error"));
          }}
        >
          {t("test")}
        </button>
        {/* TG-1: как в окне (SettingsDrop.qml) — chat id привязывается только кодом из ядра */}
        <button
          type="button"
          className="ghost"
          onClick={async () => {
            if (!(await save())) return;
            const r = await fetch("/api/telegram/link", { method: "POST" }).then((x) => x.json());
            setTest(r.code ? t("tgLinkHint").replace("{code}", r.code) : t("error"));
          }}
        >
          {t("tgLink")}
        </button>
        <button
          type="button"
          className="save"
          onClick={async () => {
            if (await save()) onClose();
          }}
        >
          {t("save")}
        </button>
      </div>
      {test && <p className="tg-note">{test}</p>}
    </div>
  );
}
