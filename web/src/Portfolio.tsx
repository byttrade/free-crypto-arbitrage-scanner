import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ChartTarget } from "./Layouts";
import { setFoot, useWs, wsSend } from "./bus";
import { amount, fix, usd, useI18n } from "./i18n";
import { RiskPanel } from "./Risk";
import { liqText, mergeVenues, pfBlocks, venueCoins, type Mkt, type PfCoin, type PfRow } from "./pfrows";
import { VENUE_LABEL, type VenueId } from "./types";

// Портфель по открытым ключам (arbdesk/portfolio.py): сумма в USD, по биржам (с монетами) и по монетам (по биржам),
// нереализованный PnL. Расчёт — ядро; здесь только вид, как PortfolioDrop.qml программы.
type Coin = PfCoin; // по счетам (spotFree…), когда биржа дала
type PosRow = { symbol: string; side: string; size: number; entry: number | null; mark: number | null; upl: number | null; leverage: number | null; liq: number | null; liqPct?: number | null };
type Expo = { coin: string; holdUsd: number; longUsd: number; shortUsd: number; netUsd: number; grossUsd: number; venues: VenueId[];
  liqPct: number | null; liqAt: string; complete: boolean };
type Venue = {
  keyId: string; venue: VenueId; demo: boolean; unified: boolean; totalUsd: number | null; futUsd: number | null;
  spotUsd: number | null; uplUsd: number | null; positions: number; coins: Coin[]; issues: string[]; posRows: PosRow[];
};
export type PortfolioMsg = {
  type: "portfolio"; ts: number; totalUsd: number | null; uplUsd: number; complete: boolean; unpriced: string[];
  venues: Venue[]; exposure?: Expo[]; coins: { coin: string; amount: number; usd: number | null; venues: { venue: VenueId; amount: number; usd: number | null }[] }[];
};

export { usd };
const pnl = (n: number | null | undefined) =>
  !n ? "0" : (n > 0 ? "+" : "−") + fix(Math.abs(n));

/** Последний снимок портфеля (общий для чипа ключей и панели). */
export function usePortfolio(active: boolean) {
  const [pf, setPf] = useState<PortfolioMsg | null>(null);
  const [busy, setBusy] = useState(false);
  const ask = (force: boolean) => {
    if (wsSend({ type: "portfolio", force })) setBusy(true);
  };
  useWs("portfolio", (m: PortfolioMsg) => {
    setPf(m);
    setBusy(false);
  }, () => active && ask(false));
  useEffect(() => {
    if (!active) {
      setPf(null);
      return;
    }
    ask(true);
    const id = window.setInterval(() => ask(false), 60_000);
    return () => window.clearInterval(id);
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps
  return { pf, busy, refresh: () => ask(true) };
}

export function Portfolio({ pf, busy, refresh, onClose, onPage }: {
  pf: PortfolioMsg | null; busy: boolean; refresh: () => void; onClose: () => void; onPage?: () => void;
}) {
  const { t } = useI18n();
  const [mode, setMode] = useState<"venues" | "coins">("venues");
  const label = (v: string) => VENUE_LABEL[v as VenueId] || v;
  return (
    <div className="pf" data-tour="portfolio">
      <div className="pf-head">
        <b>{t("pfTitle")}</b>
        <button type="button" className="ghost" onClick={onClose}>×</button>
      </div>
      <div className="pf-total">
        <strong>{pf ? usd(pf.totalUsd) : "—"}</strong>
        {pf && <span className={pf.uplUsd > 0 ? "pos" : pf.uplUsd < 0 ? "neg" : "muted"}>{t("pfUpl")} {pnl(pf.uplUsd)}</span>}
      </div>
      <div className="pf-bar">
        <div className="mode">
          <button type="button" className={mode === "venues" ? "on" : ""} onClick={() => setMode("venues")}>{t("pfVenues")}</button>
          <button type="button" className={mode === "coins" ? "on" : ""} onClick={() => setMode("coins")}>{t("pfCoins")}</button>
        </div>
        <span className="muted">{busy ? t("pfLoading") : pf ? `${t("pfAt")} ${new Date(pf.ts).toLocaleTimeString()}` : ""}</span>
        {!busy && <button type="button" className="link" onClick={refresh}>{t("pfRefresh")}</button>}
        {onPage && <button type="button" className="link" onClick={onPage}>{t("pwOpen")} →</button>}
      </div>
      {pf && !pf.complete && (
        <p className="warn">{t("pfPartial")}{pf.unpriced.length ? ` · ${t("pfNoPrice")}: ${pf.unpriced.join(", ")}` : ""}</p>
      )}
      {pf && mode === "venues" && pf.venues.map((v) => {
        const fut = v.unified ? t("pfUnified") : t("pfFut");
        const split = [v.futUsd != null && `${fut} ${usd(v.futUsd)}`, v.spotUsd != null && `${t("pfSpot")} ${usd(v.spotUsd)}`].filter(Boolean).join(" · ");
        return (
          <div className="pf-venue" key={v.keyId}>
            <div className="pf-row">
              <span className="pf-name"><img src={`/logos/${v.venue}.svg`} alt="" />{label(v.venue)}</span>
              <strong>{usd(v.totalUsd)}</strong>
            </div>
            <div className="muted mono">
              {v.demo ? "demo · " : ""}{split}
              {v.positions ? ` · ${v.positions} ${t("pfPos")} · PnL ${pnl(v.uplUsd)}` : ""}
            </div>
            {v.coins.map((c) => (
              <div className="pf-coin" key={c.coin}>
                <span className="mono">{c.coin}  {amount(c.amount)}</span>
                <span className="muted">{[c.spot && `${t("pfSpot")} ${amount(c.spot)}`, c.fut && `${fut} ${amount(c.fut)}`].filter(Boolean).join(" · ")}</span>
                <span className="mono muted">{usd(c.usd)}</span>
              </div>
            ))}
            {v.issues.length > 0 && <p className="warn small">{v.issues.join("\n")}</p>}
          </div>
        );
      })}
      {pf && mode === "coins" && pf.coins.map((c) => (
        <div className="pf-venue" key={c.coin}>
          <div className="pf-row"><b className="mono">{c.coin}  {amount(c.amount)}</b><strong className="mono">{usd(c.usd)}</strong></div>
          <div className="muted">{c.venues.map((x) => `${label(x.venue)} ${amount(x.amount)}`).join(" · ")}</div>
        </div>
      ))}
      <p className="muted small">{t("pfNote")}</p>
    </div>
  );
}

// Вкладка «Портфель»: слева биржи, справа страница выбранной (монеты, позиции) или сводка «Все биржи».
const STABLE = new Set(["USDT", "USDC", "USD", "BUSD", "FDUSD", "DAI", "USDE", "VST"]); // как STABLE в arbdesk/portfolio.py
const pct = (n: number | null | undefined) => (n == null ? "—" : (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n).toFixed(2) + "%");
const num = (x: number | null | undefined) => (x == null ? "—" : amount(x));
const sign = (n: number | null | undefined) => (n == null || !n ? "muted" : n > 0 ? "pos" : "neg");

type Sort = { key: string; dir: 1 | -1 } | null;
function useSorted<T>(rows: T[], get: Record<string, (r: T) => number | string | null>) {
  const [sort, setSort] = useState<Sort>(null);
  const sorted = useMemo(() => {
    const f = sort && get[sort.key];
    if (!sort || !f) return rows;
    return [...rows].sort((a, b) => {
      const x = f(a), y = f(b);
      if (x == null) return 1; // пустые всегда внизу
      if (y == null) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * sort.dir;
    });
  }, [rows, sort]); // eslint-disable-line react-hooks/exhaustive-deps
  const th = (key: string, label: string, cls = "r") => {
    const on = sort?.key === key;
    const first = cls.split(" ")[0] === "r" ? -1 : 1; // числа — сначала по убыванию, текст — по алфавиту
    return (
      <th key={key} className={`sortable ${cls} ${on ? "on" : ""}`} aria-sort={on ? (sort!.dir === 1 ? "ascending" : "descending") : "none"}
        onClick={() => setSort((p) => (!p || p.key !== key ? { key, dir: first } : p.dir === first ? { key, dir: -first as 1 | -1 } : null))}>
        {label}<i>{on ? (sort!.dir === 1 ? "▲" : "▼") : "↕"}</i>
      </th>
    );
  };
  return { sorted, th };
}

const loadDust = () => {
  try {
    return localStorage.getItem("arb.pfDust") !== "0";
  } catch {
    return true;
  }
};

const loadMkt = (): Mkt => {
  try {
    const v = localStorage.getItem("arb.pfMkt");
    return v === "spot" || v === "fut" ? v : "all";
  } catch {
    return "all";
  }
};
const save = (k: string, v: string) => {
  try {
    localStorage.setItem(k, v);
  } catch {
    /* без хранилища — на сеанс */
  }
};

export function PortfolioPage({ onTrade }: { onTrade: (t: ChartTarget) => void }) {
  const { t } = useI18n();
  const { pf, busy, refresh } = usePortfolio(true);
  const [sel, setSel] = useState<string>("all");
  const [dust, setDustState] = useState(loadDust);
  const [mkt, setMktState] = useState<Mkt>(loadMkt);
  const setDust = (v: boolean) => { setDustState(v); save("arb.pfDust", v ? "1" : "0"); };
  const setMkt = (m: Mkt) => { setMktState(m); save("arb.pfMkt", m); };
  const label = (v: string) => VENUE_LABEL[v as VenueId] || v;
  const venue = pf?.venues.find((v) => v.keyId === sel);
  return (
    <div className="pw">
      <aside className="pw-side">
        <button type="button" className={`pw-venue ${!venue ? "on" : ""}`} onClick={() => setSel("all")}>
          <span>{t("pwAll")}</span>
          <strong>{pf ? usd(pf.totalUsd) : "—"}</strong>
          {pf && <small className={sign(pf.uplUsd)}>PnL {pnl(pf.uplUsd)}</small>}
        </button>
        {pf?.venues.map((v) => (
          <button type="button" key={v.keyId} className={`pw-venue ${venue?.keyId === v.keyId ? "on" : ""}`} onClick={() => setSel(v.keyId)}>
            <span className="pf-name"><img src={`/logos/${v.venue}.svg`} alt="" />{label(v.venue)}{v.demo && <em>demo</em>}</span>
            <strong>{usd(v.totalUsd)}</strong>
            {(v.issues.length > 0 || v.totalUsd == null) && <small className="warn">!</small>}
          </button>
        ))}
      </aside>
      <section className="pw-main">
        {!pf && <p className="muted pw-empty">{busy ? t("pfLoading") : t("pwNoKeys")}</p>}
        {pf && <Page key={venue?.keyId || "all"} pf={pf} v={venue} mkt={mkt} setMkt={setMkt} dust={dust} setDust={setDust}
          busy={busy} refresh={refresh} onTrade={onTrade} />}
      </section>
    </div>
  );
}

const isDust = (usdVal: number | null) => usdVal != null && Math.abs(usdVal) < 1; // без цены не прячем — непонятно, пыль ли

// V-07: страница как PortfolioView.qml — шапка (сумма, счета, рынок, пыль, время, экспорт) не прокручивается,
// монеты, экспозиция и позиции — каждая своей прокруткой.
function Page({ pf, v, mkt: want, setMkt, dust, setDust, busy, refresh, onTrade }: {
  pf: PortfolioMsg; v?: Venue; mkt: Mkt; setMkt: (m: Mkt) => void; dust: boolean; setDust: (v: boolean) => void;
  busy: boolean; refresh: () => void; onTrade: (t: ChartTarget) => void;
}) {
  const { t } = useI18n();
  const all = !v;
  const mkt: Mkt = v?.unified ? "all" : want; // Bybit UTA, OKX: один счёт — делить не на что
  const venues = v ? [v] : pf.venues;
  const fut = v?.unified ? t("pfUnified") : t("pfFut");
  // средняя цена покупки спота по своим сделкам ключа (ядро pf_cost); «*» — история не покрывает весь остаток
  const [cost, setCost] = useState<Record<string, { avg: number | null; complete: boolean }>>({});
  const spotCoins = useMemo(() => v ? Object.fromEntries(v.coins.filter((c) => c.spot && !STABLE.has(c.coin)).map((c) => [c.coin, c.spot])) : {}, [v]);
  const spotKey = JSON.stringify(spotCoins);
  useEffect(() => {
    if (v && Object.keys(spotCoins).length) wsSend({ type: "pf_cost", keyId: v.keyId, coins: spotCoins });
  }, [v?.keyId, spotKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useWs("pf_cost", (m: { keyId: string; rows: { coin: string; avg: number | null; complete: boolean }[]; error?: string }) => {
    if (v && m.keyId === v.keyId && !m.error) setCost(Object.fromEntries(m.rows.map((r) => [r.coin, r])));
  });
  const rows = useMemo(() => (v ? venueCoins(v, mkt) : mergeVenues(pf.venues, mkt)).sort((a, b) => (b.usd || 0) - (a.usd || 0)), [pf, v, mkt]);
  const avgOf = (c: PfRow) => (!all && mkt !== "fut" && c.spotAmt && cost[c.coin]?.avg) || null;
  const pnlOf = (c: PfRow) => { const a = avgOf(c); return a && c.price != null ? (c.price - a) * c.spotAmt : null; };
  const star = (c: PfRow) => (cost[c.coin] && !cost[c.coin].complete ? "*" : "");
  const shown = dust ? rows.filter((c) => !isDust(c.usd)) : rows;
  const footText = `${shown.length} ${t("rows")} · ${t("pfAt")} ${new Date(pf.ts).toLocaleTimeString()}`;
  useEffect(() => setFoot(footText), [footText]);
  useEffect(() => () => setFoot(""), []);
  const base = (v || pf).totalUsd;
  const share = (c: PfRow) => (c.usd != null && base ? (c.usd / base) * 100 : null);
  const coins = useSorted(shown, {
    coin: (c) => c.coin, amount: (c) => c.amount, free: (c) => c.free, used: (c) => c.used,
    price: (c) => c.price, usd: (c) => c.usd, share, chg: (c) => c.chg, avg: avgOf, pnl: pnlOf,
  });
  const exportCsv = () => {
    const head = ["coin", "amount", "free", "used", "price", "usd", "share", "chg", "avg", "pnl", "venue"];
    const lines = coins.sorted.map((c) => [c.coin, c.amount, c.free, c.used, c.price, c.usd, share(c), c.chg, avgOf(c), pnlOf(c), c.venue]
      .map((x) => (x == null ? "" : String(x))).join(","));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([[head.join(","), ...lines].join("\n") + "\n"], { type: "text/csv" }));
    a.download = `portfolio-${v ? v.venue : "all"}-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const posRows = venues.flatMap((x) => x.posRows.map((p) => ({ ...p, venue: x.venue })));
  const pos = useSorted(posRows, {
    venue: (p) => p.venue, symbol: (p) => p.symbol, side: (p) => p.side, size: (p) => p.size, entry: (p) => p.entry, mark: (p) => p.mark,
    liq: (p) => p.liq, lev: (p) => p.leverage, liqPct: (p) => p.liqPct ?? null, upl: (p) => p.upl,
  });
  const sum = (k: "futUsd" | "spotUsd") => pf.venues.reduce((s, x) => s + (x[k] ?? 0), 0);
  const issues = v ? v.issues : pf.venues.flatMap((x) => x.issues.map((i) => `${VENUE_LABEL[x.venue] || x.venue}: ${i}`));
  const unpriced = v ? v.coins.filter((c) => c.usd == null).map((c) => c.coin) : pf.unpriced;
  const partial = v ? issues.length > 0 || v.totalUsd == null : !pf.complete;
  // UX-26: «В ордерах» везде 0 — на узком окне (< 1366) колонки «Свободно» и «В ордерах» прячет CSS
  const slim = !rows.some((c) => c.used);
  const where = (c: PfRow) => c.parts.map((x) => `${VENUE_LABEL[x.venue as VenueId] || x.venue} ${amount(x.amount)}`).join(" · ");
  const expo = all ? pf.exposure || [] : [];
  // FV-17: высоты блоков — по размеру страницы, как PortfolioView.qml (rowsH)
  const pageRef = useRef<HTMLDivElement>(null);
  const headRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ h: 0, head: 0 });
  useLayoutEffect(() => {
    const page = pageRef.current, head = headRef.current;
    if (!page || !head) return;
    const ro = new ResizeObserver(() => setBox({ h: page.clientHeight, head: head.getBoundingClientRect().bottom - page.getBoundingClientRect().top }));
    ro.observe(page);
    ro.observe(head);
    return () => ro.disconnect();
  }, []);
  const blocks = pfBlocks(box.h, box.head, expo.length, pos.sorted.length);
  return (
    <div className="pw-page diary" ref={pageRef}>
      <div className="pw-head" ref={headRef}>
        {v ? <h2 className="pf-name"><img src={`/logos/${v.venue}.svg`} alt="" />{VENUE_LABEL[v.venue] || v.venue}{v.demo && <em>demo</em>}</h2>
          : <h2>{t("pwAll")}</h2>}
        <div className="pw-stats">
          <div><span className="muted">{t("tTotal")}</span><strong>{usd((v || pf).totalUsd)}</strong></div>
          <div><span className="muted">{fut}</span><b>{usd(v ? v.futUsd : sum("futUsd"))}</b></div>
          {!v?.unified && <div><span className="muted">{t("pfSpot")}</span><b>{usd(v ? v.spotUsd : sum("spotUsd"))}</b></div>}
          <div><span className="muted">{t("pfUpl")}</span><b className={sign((v || pf).uplUsd)}>{pnl((v || pf).uplUsd)}</b></div>
          {v ? <div><span className="muted">{t("tPositions")}</span><b>{v.positions}</b></div>
            : <div><span className="muted">{t("pfVenues")}</span><b>{pf.venues.length}</b></div>}
        </div>
        {(partial || unpriced.length > 0) && (
          <p className="warn pw-warn">
            {t("pwIncomplete")}
            {unpriced.length ? ` · ${t("pfNoPrice")}: ${unpriced.join(", ")}` : ""}
            {issues.length ? " · " + issues.join(" · ") : ""}
          </p>
        )}
        <div className="dactions">
          {!v?.unified && (
            <div className="seg">
              {([["all", t("pvAllMkts")], ["spot", t("tSpot")], ["fut", t("tFut")]] as [Mkt, string][]).map(([m, text]) => (
                <button key={m} type="button" className={mkt === m ? "on" : ""} onClick={() => setMkt(m)}>{text}</button>
              ))}
            </div>
          )}
          <label className="pw-dust">
            <input type="checkbox" checked={dust} onChange={(e) => setDust(e.target.checked)} />
            {t("pwHideDust")}{dust && rows.length > shown.length ? <span className="muted"> · {t("pvDustHidden")} {rows.length - shown.length}</span> : null}
          </label>
          <span className="muted small">{busy ? t("pfLoading") : `${t("pfAt")} ${new Date(pf.ts).toLocaleTimeString()}`}</span>
          {!busy && <button type="button" className="pw-refresh" onClick={refresh}>{t("pfRefresh")}</button>}
          <button type="button" className="mini pw-export" onClick={exportCsv}>{t("pvExport")}</button>
        </div>
        <p className="muted pw-note">{t("pvNoFundingAcct")}</p>
        {v && <p className="muted pw-note">{t("pvAvgNote")}</p>}
        {v && <RiskPanel keyId={v.keyId} />}
      </div>
      <div className={`dtable pw-coins${slim ? " pw-slim" : ""}`}>
        <table>
          <thead>
            <tr>
              {coins.th("coin", t("pvCoin"), "")}
              {coins.th("amount", t("tAmount"))}
              {coins.th("free", t("tFree"), "r fu")}
              {coins.th("used", t("tInOrders"), "r fu")}
              {coins.th("price", t("tPrice"))}
              {coins.th("usd", t("pvValue"))}
              {coins.th("share", t("pvShare"))}
              {coins.th("chg", t("pvChg"))}
              {!all && coins.th("avg", t("pvAvg"))}
              {!all && coins.th("pnl", t("pvPnl"))}
              {all ? <th>{t("pvWhere")}</th> : <th />}
            </tr>
          </thead>
          <tbody>
            {coins.sorted.map((c) => (
              // UX-26: клик по строке (кроме стейблкоинов) — торговля монетой, при наведении справа «↗ График»
              <tr key={c.coin} className={STABLE.has(c.coin) ? "" : "pw-go"}
                onClick={STABLE.has(c.coin) ? undefined : () => onTrade({ venue: c.venue as VenueId, symbol: `${c.coin}/USDT`, kind: "spot", base: c.coin })}>
                <td><b>{c.coin}</b></td>
                <td className="r">{amount(c.amount)}</td>
                <td className="r fu">{num(c.free)}</td>
                <td className="r fu">{num(c.used)}</td>
                <td className="r">{num(c.price)}</td>
                <td className="r">{usd(c.usd)}</td>
                <td className="r">{share(c) == null ? "—" : `${share(c)!.toFixed(1)}%`}</td>
                <td className={`r ${sign(c.chg)}`}>{pct(c.chg)}</td>
                {!all && <td className="r">{avgOf(c) ? num(avgOf(c)) + star(c) : "—"}</td>}
                {!all && <td className={`r ${sign(pnlOf(c))}`}>{pnlOf(c) == null ? "—" : pnl(pnlOf(c)) + star(c)}</td>}
                {all ? (
                  // «По биржам» с логотипами и суммами — только в вебе (в окне строка текстом)
                  <td className="pw-where" data-tip={where(c)}>
                    {c.parts.map((x, i) => (
                      <span key={i}><img src={`/logos/${x.venue}.svg`} alt="" />{VENUE_LABEL[x.venue as VenueId] || x.venue} <span className="mono">{amount(x.amount)}</span>
                        <span className="muted"> {usd(x.usd)}</span></span>
                    ))}
                  </td>
                ) : <td className="r pw-hint">{!STABLE.has(c.coin) && <span>↗ {t("pvChart")}</span>}</td>}
              </tr>
            ))}
            {!coins.sorted.length && <tr className="empty-row"><td colSpan={all ? 9 : 11}>{t("pvNoCoins")}</td></tr>}
          </tbody>
        </table>
      </div>
      {expo.length > 0 && <Exposure rows={expo} h={box.h ? blocks.expo : 0} />}
      {pos.sorted.length > 0 && (
        <div className="pw-box pw-pos" style={box.h ? { height: blocks.pos } : undefined}>
          <h3 className="pw-h">{t("tPositions")} · {pos.sorted.length}</h3>
          <div className="dtable">
            <table>
              <thead>
                <tr>
                  {all && pos.th("venue", t("pvVenue"), "")}
                  {pos.th("symbol", t("tSymbol"), "")}
                  {pos.th("side", t("tSide"), "")}
                  {pos.th("size", t("tSize"))}
                  {pos.th("entry", t("tEntry"))}
                  {pos.th("mark", t("tMark"))}
                  {pos.th("liq", t("tLiq"))}
                  {pos.th("lev", t("tLeverage"))}
                  {pos.th("liqPct", t("pvLiqDist"))}
                  {pos.th("upl", t("tPnl"))}
                  <th />
                </tr>
              </thead>
              <tbody>
                {pos.sorted.map((p) => (
                  <tr key={`${p.venue}|${p.symbol}|${p.side}`} className="pw-go"
                    onClick={() => onTrade({ venue: p.venue, symbol: p.symbol, kind: "perp", base: p.symbol.split("/")[0] })}>
                    {all && <td>{VENUE_LABEL[p.venue] || p.venue}</td>}
                    <td><b>{p.symbol}</b></td>
                    <td className={p.side === "long" || p.side === "buy" ? "pos" : "neg"}>
                      {p.side === "long" || p.side === "buy" ? t("tLong") : t("tShort")}
                    </td>
                    <td className="r">{num(p.size)}</td>
                    <td className="r">{num(p.entry)}</td>
                    <td className="r">{num(p.mark)}</td>
                    <td className="r">{num(p.liq)}</td>
                    <td className="r small">{p.leverage ? `${p.leverage}×` : "—"}</td>
                    <td className={`r ${liqTone(p.liqPct)}`}>{liqText(p.liqPct)}</td>
                    <td className={`r ${sign(p.upl)}`}>{p.upl == null ? "—" : pnl(p.upl)}</td>
                    <td className="r pw-hint"><span>↗ {t("pvChart")}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

// красный — до ликвидации меньше 5 %, жёлтый — меньше 15 %
const liqTone = (d: number | null | undefined) => (d == null ? "" : d < 5 ? "neg" : d < 15 ? "warn" : "");

function Exposure({ rows, h }: { rows: Expo[]; h: number }) {
  const { t } = useI18n();
  const ex = useSorted(rows, {
    coin: (r) => r.coin, hold: (r) => r.holdUsd, long: (r) => r.longUsd, short: (r) => r.shortUsd, net: (r) => r.netUsd, liq: (r) => r.liqPct,
  });
  return (
    <div className="pw-box pw-expo" style={h ? { height: h } : undefined}>
      <div className="pw-box-head">
        <h3 className="pw-h">{t("pvExposure")}</h3>
        <span className="muted" data-tip={t("pvExposureNote")}>{t("pvExposureNote")}</span>
      </div>
      <div className="dtable">
        <table>
          <thead>
            <tr>
              {ex.th("coin", t("pvCoin"), "")}
              {ex.th("hold", t("pvHold"))}
              {ex.th("long", t("pvLong"))}
              {ex.th("short", t("pvShort"))}
              {ex.th("net", t("pvNet"))}
              {ex.th("liq", t("pvToLiq"), "r pw-liq")}
              <th>{t("pvWhere")}</th>
            </tr>
          </thead>
          <tbody>
            {ex.sorted.map((r) => (
              <tr key={r.coin}>
                <td><b>{r.coin}</b>{r.complete ? "" : " *"}</td>
                <td className="r">{r.holdUsd ? usd(r.holdUsd) : "—"}</td>
                <td className="r pos">{r.longUsd ? usd(r.longUsd) : "—"}</td>
                <td className="r neg">{r.shortUsd ? usd(r.shortUsd) : "—"}</td>
                <td className={`r ${sign(r.netUsd)}`}><b>{usd(r.netUsd)}</b></td>
                <td className={`r pw-liq ${liqTone(r.liqPct)}`} data-tip={r.liqAt || undefined}>{liqText(r.liqPct)}</td>
                <td className="pw-where" data-tip={r.venues.map((v) => VENUE_LABEL[v] || v).join(" · ")}>{r.venues.map((v) => <span key={v}><img src={`/logos/${v}.svg`} alt="" />{VENUE_LABEL[v] || v}</span>)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
