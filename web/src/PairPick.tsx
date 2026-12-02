import { useEffect, useMemo, useRef, useState } from "react";
import { useWs, wsSend } from "./bus";
import { useI18n } from "./i18n";
import { byKey, type ChartTarget } from "./Layouts";
import { onWatch, toggleWatch, watchItems } from "./MarketWatch";
import { hue, order, viewRow, type Col, type MarketRow, type Tab } from "./pairorder";
import { VENUE_LABEL, type MarketKind, type VenueId } from "./types";
import "./pairpick.css";

// Шапка «Торговли» и «Графиков», как MarketPick.qml окна: биржа выпадающим списком и пара кнопкой — по нажатию окно
// выбора рынка (поиск, Спот/Фьючерсы, ★ / Объём / Рост / Падение / Новые, сортировка по заголовку). Логика — pairorder.ts.
// Строки — команда ядра markets: котировки, которые ядро уже знает, раз в 3 с, пока окно открыто.
const REFRESH_MS = 3000;

export function CoinBadge({ base }: { base: string }) {
  return <i className="coin-badge" style={{ "--h": hue(base) } as React.CSSProperties}>{(base || "?")[0]}</i>;
}

export function MarketPick({ target, onTarget, venues, keyedIds }: {
  target: ChartTarget; onTarget: (t: ChartTarget) => void; venues: { venue: VenueId; symbol: string }[]; keyedIds: VenueId[];
}) {
  const { t, lang } = useI18n();
  const [venueOpen, setVenueOpen] = useState(false);
  const [pickVenue, setPickVenue] = useState<VenueId | null>(null); // окно выбора открыто — для этой биржи
  const all = byKey((Object.keys(VENUE_LABEL) as VenueId[]).map((v) => ({ venue: v, symbol: venues.find((x) => x.venue === v)?.symbol || "" })), keyedIds);
  const chooseVenue = (v: { venue: VenueId; symbol: string }) => {
    setVenueOpen(false);
    if (v.symbol) onTarget({ venue: v.venue, symbol: v.symbol, kind: target.kind, base: target.base });
    else setPickVenue(v.venue); // монеты на этой бирже нет — сразу выбор пары
  };
  return (
    <div className="mpick">
      <div className="wallet venue-pick">
        <button type="button" className={`mpick-btn${venueOpen ? " on" : ""}`} onClick={() => setVenueOpen(!venueOpen)}>
          <img src={`/logos/${target.venue}.svg`} alt="" /><b>{VENUE_LABEL[target.venue] || target.venue}</b><span className="caret">▾</span>
        </button>
        {venueOpen && (
          <>
            <div className="lv-menu-back" onClick={() => setVenueOpen(false)} />
            <div className="mpick-venues" onKeyDown={(e) => e.key === "Escape" && setVenueOpen(false)}>
              {all.map((v) => (
                <button key={v.venue} type="button" className={`${v.venue === target.venue ? "on" : ""}${v.symbol ? "" : " dim"}`}
                  data-tip={v.symbol ? undefined : t("ppNoCoin", { base: target.base })} onClick={() => chooseVenue(v)}>
                  <img src={`/logos/${v.venue}.svg`} alt="" /><span>{VENUE_LABEL[v.venue]}</span>
                  {keyedIds.includes(v.venue) && <em><i />{t("venueHasKey")}</em>}
                </button>
              ))}
            </div>
          </>
        )}
      </div>
      <div className="wallet coin-pick">
        <button type="button" className={`mpick-btn${pickVenue ? " on" : ""}`} data-tip={pickVenue ? undefined : t("ppPick")}
          onClick={() => setPickVenue(pickVenue ? null : target.venue)}>
          <CoinBadge base={target.base} /><b className="mono">{target.symbol.split(":")[0]}</b>
          <span className="muted">{t(target.kind === "spot" ? "tSpot" : "tFutShort")}</span><span className="caret">▾</span>
        </button>
        {pickVenue && <Picker venue={pickVenue} kind0={target.kind} lang={lang} onClose={() => setPickVenue(null)}
          onPick={(x) => { onTarget(x); setPickVenue(null); }} />}
      </div>
    </div>
  );
}

function Picker({ venue, kind0, lang, onClose, onPick }: {
  venue: VenueId; kind0: MarketKind; lang: string; onClose: () => void; onPick: (t: ChartTarget) => void;
}) {
  const { t } = useI18n();
  const [kind, setKind] = useState<MarketKind>(kind0);
  const [q, setQ] = useState("");
  const [tab, setTab] = useState<Tab>("vol");
  const [sort, setSort] = useState<{ col: Col | ""; desc: boolean }>({ col: "", desc: true });
  const [data, setData] = useState<{ rows: MarketRow[]; listed: boolean } | null>(null);
  const [, setWatchN] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const ask = () => wsSend({ type: "markets", venue, kind });
  useWs("markets", (m: { venue: string; kind: string; rows: MarketRow[]; listed: boolean }) => {
    if (m.venue === venue && m.kind === kind) setData({ rows: m.rows || [], listed: !!m.listed });
  }, ask);
  useEffect(() => {
    setData(null);
    ask();
    const id = window.setInterval(ask, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [venue, kind]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onWatch(() => setWatchN((n) => n + 1)), []);
  useEffect(() => {
    const off = (e: MouseEvent) => !box.current?.parentElement?.contains(e.target as Node) && onClose();
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [onClose]);

  const favs = watchItems().filter((x) => x.venue === venue && x.kind === kind).map((x) => x.symbol);
  const sep = lang === "ru" ? " " : ",";
  const rows = useMemo(() => order(data?.rows || [], q, tab, sort.col, sort.desc, favs).map((r) => viewRow(r, favs, tab === "new", sep)),
    [data, q, tab, sort, favs.join("|"), sep]); // eslint-disable-line react-hooks/exhaustive-deps
  const pick = (i: number) => { const r = rows[i]; if (r) onPick({ venue, symbol: r.symbol, kind, base: r.base }); };
  const setCol = (col: Col) => setSort((s) => (s.col === col ? { col, desc: !s.desc } : { col, desc: col !== "base" }));
  const note = !data ? "…" : tab === "new" && !data.listed && data.rows.length ? t("ppNoListing")
    : !data.rows.length ? t("ppEmpty") : tab === "fav" && !q.trim() ? t("ppNoFav") : t("ppNone");
  const cols: [Col, string][] = [["base", t("ppPair")], ["last", t("ppLast")], ["pct", t("ppChg")], ["vol", t("ppVol24")]];
  return (
    <div className="mpick-drop" ref={box}>
      <div className="mpick-top">
        <label className="mpick-search">
          <svg viewBox="0 0 24 24" aria-hidden><path d="M17.5 11a6.5 6.5 0 1 1-13 0a6.5 6.5 0 1 1 13 0M16 16l4.5 4.5" /></svg>
          <input autoFocus value={q} placeholder={`${t("ppSearch")} · ${VENUE_LABEL[venue]}`} aria-label={t("ppSearch")}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") pick(0); else if (e.key === "Escape") onClose(); }} />
        </label>
        <div className="seg">
          {(["spot", "perp"] as MarketKind[]).map((k) => (
            <button key={k} type="button" className={k === kind ? "on" : ""} onClick={() => setKind(k)}>{t(k === "spot" ? "tSpot" : "tFut")}</button>
          ))}
        </div>
      </div>
      <div className="mpick-tabs">
        {([["fav", "★"], ["vol", t("ppVol")], ["gain", t("ppGain")], ["loss", t("ppLoss")], ["new", t("ppNew")]] as [Tab, string][]).map(([k, label]) => (
          <button key={k} type="button" className={k === tab ? "on" : ""} data-tip={k === "fav" ? t("ppFav") : undefined}
            onClick={() => { setTab(k); setSort({ col: "", desc: true }); }}>{label}</button>
        ))}
      </div>
      <div className="mpick-row mpick-head">
        <span />
        {cols.map(([c, label]) => (
          <button key={c} type="button" className={sort.col === c ? "on" : ""} onClick={() => setCol(c)}>
            {label}{sort.col === c ? (sort.desc ? " ▼" : " ▲") : ""}</button>
        ))}
      </div>
      <div className="mpick-list">
        {rows.map((r, i) => (
          <div key={r.symbol} className={`mpick-row${i === 0 && q.trim() ? " first" : ""}`} role="button" tabIndex={-1} onClick={() => pick(i)}>
            <button type="button" className={`star${r.fav ? " on" : ""}`} aria-label="★"
              onClick={(e) => { e.stopPropagation(); toggleWatch({ venue, kind, symbol: r.symbol, base: r.base }); }}>{r.fav ? "★" : "☆"}</button>
            <span className="pair"><CoinBadge base={r.base} /><b>{r.base}<span className="muted">/{r.quote}</span></b>
              {r.date && <span className="muted mono date">{r.date}</span>}</span>
            <span className="mono">{r.last}</span>
            <span className={`mono ${r.pct === "—" ? "muted" : r.up ? "pos" : "neg"}`}>{r.pct}</span>
            <span className="mono">{r.vol}</span>
          </div>
        ))}
        {!rows.length && <p className="muted mpick-note">{note}</p>}
      </div>
    </div>
  );
}
