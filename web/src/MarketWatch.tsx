import { useEffect, useRef, useState } from "react";
import { useWs, wsSend } from "./bus";
import { price } from "./Dom";
import { srvText, useI18n, type Msg } from "./i18n";
import type { ChartTarget } from "./Scalp";
import { VENUE_LABEL, type VenueId } from "./types";
import "./watch.css";

// Обзор рынка: свои списки монет с ценой, спредом,
// изменением за сутки и тик-графиком; щелчок — монета на график; ⓘ — окно символа (спецификация с биржи).
// Котировки — из общего опроса бирж в ядре (команда mwatch), спрашиваем раз в секунду, пока окно открыто.
type Lists = Record<string, ChartTarget[]>;
type Row = { venue: string; kind: string; symbol: string; bid: number; ask: number; ts: number; pct: number | null; spreadPct: number | null };
type Spec = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

const STORE = "arb.mwatch";
const EVT = "arb-mwatch";
const TICKS = 120;
const MAX_ITEMS = 60;
const DEFAULT: Lists = {
  Main: ["BTC", "ETH", "SOL", "LINK"].map((b) => ({ venue: "binance" as VenueId, kind: "perp" as const, symbol: `${b}/USDT:USDT`, base: b })),
};
const key = (x: { venue: string; kind: string; symbol: string }) => `${x.venue}|${x.kind}|${x.symbol}`;

function load(): { lists: Lists; cur: string } {
  try {
    const s = JSON.parse(localStorage.getItem(STORE) || "{}");
    if (s.lists && Object.keys(s.lists).length) return { lists: s.lists, cur: s.lists[s.cur] ? s.cur : Object.keys(s.lists)[0] };
  } catch {
    /* битое или недоступное хранилище — список по умолчанию */
  }
  return { lists: DEFAULT, cur: "Main" };
}

function store(lists: Lists, cur: string) {
  try {
    localStorage.setItem(STORE, JSON.stringify({ lists, cur }));
  } catch {
    /* без хранилища — до перезагрузки */
  }
  window.dispatchEvent(new Event(EVT));
}

/** Монеты текущего списка (для палитры). */
export function watchItems(): ChartTarget[] {
  const s = load();
  return s.lists[s.cur] || [];
}

/** Добавить монету в текущий список (команда «Добавить график в обзор»). */
export function addToWatch(t: ChartTarget) {
  const { lists, cur } = load();
  const items = lists[cur] || [];
  if (!t.symbol || items.length >= MAX_ITEMS || items.some((x) => key(x) === key(t))) return;
  store({ ...lists, [cur]: [...items, { venue: t.venue, kind: t.kind, symbol: t.symbol, base: t.base }] }, cur);
}

/** ★ окна выбора пары: есть в текущем списке — убрать, нет — добавить (как MarketWatch.toggle окна). */
export function toggleWatch(t: ChartTarget) {
  const { lists, cur } = load();
  const items = lists[cur] || [];
  if (items.some((x) => key(x) === key(t))) store({ ...lists, [cur]: items.filter((x) => key(x) !== key(t)) }, cur);
  else addToWatch(t);
}

/** Подписка на смену списков «Обзора рынка» (другой компонент или вкладка поменяли избранное). */
export function onWatch(fn: () => void) {
  window.addEventListener(EVT, fn);
  return () => window.removeEventListener(EVT, fn);
}

function Spark({ ticks, up }: { ticks: number[]; up: boolean }) {
  if (ticks.length < 2) return <svg className="mw-spark" />;
  const lo = Math.min(...ticks);
  const hi = Math.max(...ticks);
  const pts = ticks.map((m, i) => `${((i * 70) / (ticks.length - 1)).toFixed(1)},${(21 - (hi > lo ? (m - lo) / (hi - lo) : 0.5) * 20).toFixed(1)}`);
  return (
    <svg className="mw-spark" viewBox="0 0 70 22" aria-hidden>
      <polyline points={pts.join(" ")} fill="none" stroke={up ? "var(--bid)" : "var(--ask)"} strokeWidth="1.2" />
    </svg>
  );
}

/** Строки окна символа — как _spec_rows в программе. */
function specRows(s: Spec, t: (k: Msg, v?: Record<string, string | number>) => string, lang: string): [string, string][] {
  const num = (x: number | null | undefined, pct = false) => (x == null ? "—" : pct ? `${+(x * 100).toPrecision(4)}%` : String(+x.toPrecision(10)));
  const demo = s.demo || {};
  const val = (k: string, pct = false) => num(s[k], pct) + (k in demo ? `  · demo ${num(demo[k], pct)}` : "");
  const f = s.funding || {};
  const rows: [string, string][] = [
    [t("spSymbol"), `${s.symbol} · ${s.id} · ${VENUE_LABEL[s.venue as VenueId] || s.venue}`],
    [t("spPriceStep"), s.priceStep != null ? val("priceStep") : s.priceDigits ? t("spDigits", { n: s.priceDigits }) : "—"],
    [t("spAmountStep"), val("amountStep")],
    [t("spMinAmount"), val("minAmount")],
    [t("spMinCost"), val("minCost")],
    [t("spContract"), val("contractSize")],
    [t("spLeverage"), (s.maxLeverage ? `×${s.maxLeverage}` : "—") + (demo.maxLeverage ? `  · demo ×${demo.maxLeverage}` : "")],
    [t("spMaker"), val("makerFee", true)],
    [t("spTaker"), val("takerFee", true)],
  ];
  const acc = s.accountFee;
  if (acc) rows.push([t("spAccountFee"), `maker ${num(acc.maker, true)} · taker ${num(acc.taker, true)}${acc.demo ? "  (demo)" : ""}`]);
  if (s.kind === "perp") {
    const rate = f.rate != null ? `${f.rate >= 0 ? "+" : ""}${f.rate.toFixed(4)}%` : "—";
    rows.push([t("spFunding"), rate + (f.rate != null && f.intervalH ? ` / ${f.intervalH} ${lang === "ru" ? "ч" : "h"}` : "")]);
  }
  return rows;
}

/**
 * Кнопка «Обзор рынка» и выпадашка. open: null — закрыто, "list" — список, "spec" — сразу окно символа графика.
 * onPick — открыть монету на графике; target — монета графика (для «+ график» и «Символ»).
 */
export function MarketWatch({ target, onPick, open, onOpen }: {
  target: ChartTarget; onPick: (t: ChartTarget) => void; open: null | "list" | "spec"; onOpen: (v: null | "list" | "spec") => void;
}) { // V-12: кнопка — в панели «Графиков», как mwBtn окна (ChartView.qml)
  const { t, lang } = useI18n();
  const [st, setSt] = useState(load);
  const [rows, setRows] = useState<Record<string, Row>>({});
  const ticks = useRef<Record<string, { ts: number; mid: number }[]>>({});
  const [spec, setSpec] = useState<{ loading?: boolean; error?: string; spec?: Spec | null } | null>(null);
  const [name, setName] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const items = st.lists[st.cur] || [];
  const itemsRef = useRef(items);
  itemsRef.current = items;

  const save = (lists: Lists, cur: string) => store(lists, cur); // store шлёт событие — состояние перечитается
  useEffect(() => {
    const re = () => setSt(load());
    window.addEventListener(EVT, re);
    return () => window.removeEventListener(EVT, re);
  }, []);

  const ask = () => itemsRef.current.length && wsSend({ type: "mwatch", items: itemsRef.current });
  useWs("mwatch", (m: { rows: Row[] }) => {
    const next: Record<string, Row> = {};
    for (const r of m.rows || []) {
      const k = key(r);
      next[k] = r;
      const tk = (ticks.current[k] ||= []);
      if (!tk.length || tk[tk.length - 1].ts !== r.ts) {
        tk.push({ ts: r.ts, mid: (r.bid + r.ask) / 2 });
        if (tk.length > TICKS) tk.shift();
      }
    }
    setRows((prev) => ({ ...prev, ...next }));
  }, () => open && ask());
  useWs("symbol_spec", (m: { spec: Spec | null; error?: string }) => setSpec(m));

  useEffect(() => {
    if (!open) return;
    ask();
    const id = window.setInterval(ask, 1000);
    return () => window.clearInterval(id);
  }, [open, st.cur]); // eslint-disable-line react-hooks/exhaustive-deps

  const askSpec = (x: { venue: string; kind: string; symbol: string }) => {
    if (wsSend({ type: "symbol_spec", venue: x.venue, kind: x.kind, symbol: x.symbol })) setSpec({ loading: true });
  };
  useEffect(() => {
    if (open === "spec") askSpec(target);
  }, [open, target]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && onOpen(null);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onOpen(null);
    document.addEventListener("mousedown", off);
    window.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", off);
      window.removeEventListener("keydown", esc);
    };
  }, [open, onOpen]);

  const names = Object.keys(st.lists);
  const remove = (i: number) => save({ ...st.lists, [st.cur]: items.filter((_, j) => j !== i) }, st.cur);
  const newList = () => {
    const n = name.trim().slice(0, 30);
    if (n && !st.lists[n]) save({ ...st.lists, [n]: [] }, n);
    setName("");
  };
  const deleteList = () => {
    if (names.length < 2) return;
    const { [st.cur]: _gone, ...rest } = st.lists; // eslint-disable-line @typescript-eslint/no-unused-vars
    save(rest, Object.keys(rest)[0]);
  };

  return (
    <div className="wallet" ref={ref} data-tour="mwatch">
      <button type="button" className={`ghost ${open ? "on" : ""}`} onClick={() => onOpen(open ? null : "list")}>
        {t("chWatch")}
      </button>
      {open && (
        <div className="wallet-drop mw-drop">
          <div className="mw-bar">
            <div className="tray mw-lists">
              {names.map((n) => (
                <button key={n} type="button" className={n === st.cur ? "on" : ""} onClick={() => save(st.lists, n)}>{n}</button>
              ))}
            </div>
            <button type="button" className="ghost" onClick={() => addToWatch(target)}>{t("mwAdd")}</button>
          </div>
          <div className="mw-bar">
            <input value={name} placeholder={t("mwNew")} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && newList()} />
            <button type="button" className="ghost" onClick={newList}>+</button>
            <button type="button" className="ghost" disabled={names.length < 2} onClick={deleteList}>{t("mwDelete")}</button>
          </div>
          {items.length === 0 ? <p className="muted">{t("mwEmpty")}</p> : <div className="mw-cols muted">{t("mwCols")}</div>}
          {items.map((it, i) => {
            const r = rows[key(it)];
            const up = r?.pct != null && r.pct >= 0;
            return (
              <div key={key(it)} className="mw-row" role="button" tabIndex={0}
                onClick={() => (onPick(it), onOpen(null))} onKeyDown={(e) => e.key === "Enter" && (onPick(it), onOpen(null))}>
                <span className="mw-name">
                  <b>{it.base} {it.kind}</b>
                  <span className="muted">{VENUE_LABEL[it.venue] || it.venue}</span>
                </span>
                <span className="mono pos">{r ? price(r.bid) : "—"}</span>
                <span className="mono neg">{r ? price(r.ask) : "—"}</span>
                <span className="mono muted">{r?.spreadPct != null ? `${r.spreadPct.toFixed(3)}%` : "—"}</span>
                <span className={`mono ${r?.pct == null ? "muted" : up ? "pos" : "neg"}`}>{r?.pct != null ? `${up ? "+" : ""}${r.pct.toFixed(2)}%` : "—"}</span>
                <Spark ticks={(ticks.current[key(it)] || []).map((x) => x.mid)} up={up} />
                <span className="mw-act">
                  <button type="button" className="ghost" aria-label={t("mwSpec")} data-tip={t("mwSpec")} onClick={(e) => (e.stopPropagation(), askSpec(it))}>ⓘ</button>
                  <button type="button" className="ghost" aria-label="×" onClick={(e) => (e.stopPropagation(), remove(i))}>×</button>
                </span>
              </div>
            );
          })}
          <button type="button" className="ghost wide mw-spec-btn" onClick={() => askSpec(target)}>{t("mwSpec")}: {target.symbol}</button>
          {spec?.loading && <p className="muted mono">…</p>}
          {spec?.error && <p className="neg">{srvText(spec.error, lang)}</p>}
          {spec?.spec && (
            <div className="mw-spec">
              <b>{t("spTitle")}</b>
              {specRows(spec.spec, t, lang).map(([k, v]) => (
                <div key={k} className="mw-spec-row"><span className="muted">{k}</span><span className="mono">{v}</span></div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
