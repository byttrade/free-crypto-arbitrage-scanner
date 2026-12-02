// Раскладки графиков 1/2/4/6 — как в программе: главный график со стаканом и билетом,
// доп. графики — своя монета и таймфрейм, свечи от истории и ленты сделок (поток ядра «tape», без стакана).
import { CandlestickSeries, HistogramSeries, createChart, CrosshairMode,
  type IChartApi, type ISeriesApi, type LogicalRange, type MouseEventParams, type Time, type UTCTimestamp } from "lightweight-charts";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { chartText, look, lookColors, tickFormat } from "./Chart";
import { cssVar, sideColor, useTheme } from "./theme";
import { Venue } from "./Dom";
import { useI18n } from "./i18n";
import { applyTrade, mergeLatest, type Bar } from "./indicators";
import { StudiesMenu, useStudies, useStudyItems, type StudyItem } from "./Studies";
import { VENUE_LABEL, type MarketKind, type TapeTrade, type VenueId } from "./types";

export type ChartTarget = { venue: VenueId; symbol: string; kind: MarketKind; base: string };
export type Tf = "1m" | "5m" | "15m" | "1h" | "4h" | "1d";
export const TFS: Tf[] = ["1m", "5m", "15m", "1h", "4h", "1d"];
export const TF_MS: Record<Tf, number> = { "1m": 6e4, "5m": 3e5, "15m": 9e5, "1h": 36e5, "4h": 144e5, "1d": 864e5 };
export const LAYOUTS: [number, string][] = [[1, "▣"], [2, "◫"], [4, "⊞"], [6, "▦"]];
// как studies.DEFAULT ядра: EMA 9/21, VWAP, RSI (объём — гистограмма самого графика)
export const STUDIES0: StudyItem[] = [{ id: "ema", p: { n: 9 }, c: ["#c8f542"] }, { id: "ema", p: { n: 21 }, c: ["#f5a524"] },
  { id: "vwap" }, { id: "rsi" }];

export type Slot = { target: ChartTarget; tf: Tf };
export type Layout = { n: number; syncTf: boolean; syncCross: boolean; charts: Slot[] };

export function loadLayout(main: Slot): Layout {
  let v: Partial<Layout> = {};
  try {
    v = JSON.parse(localStorage.getItem("arb.layout") || "{}");
  } catch {
    /* по умолчанию */
  }
  const charts = Array.from({ length: 5 }, (_, i) => v.charts?.[i] ?? main);
  return { n: LAYOUTS.some(([k]) => k === v.n) ? v.n! : 1, syncTf: v.syncTf ?? false, syncCross: v.syncCross ?? true, charts };
}
export function saveLayout(l: Layout) {
  try {
    localStorage.setItem("arb.layout", JSON.stringify(l));
  } catch {
    /* приватное окно — на сеанс */
  }
}

/** Перекрестие между графиками: слот → показать время (мс) или убрать. */
export type CrossBus = Map<number, (t: number | null) => void>;
export const crossEmit = (bus: CrossBus, from: number, t: number | null) => bus.forEach((fn, k) => k !== from && fn(t));

export async function fetchBars(t: ChartTarget, tf: Tf, limit: number, until?: number): Promise<Bar[]> {
  const q = new URLSearchParams({ venue: t.venue, symbol: t.symbol, kind: t.kind, tf, limit: String(limit) });
  if (until) q.set("until", String(until));
  const r = await fetch(`/api/candles?${q}`);
  return ((await r.json()).candles || []) as Bar[];
}

/** Свечи монеты: история с биржи, живая свеча из ленты, догрузка истории влево. */
export function useBars(target: ChartTarget, tf: Tf, trades: TapeTrade[] | undefined) {
  const [bars, setBars] = useState<Bar[]>([]);
  const barsRef = useRef<Bar[]>([]);
  barsRef.current = bars;
  const lastTrade = useRef(0);
  const older = useRef({ busy: false, end: false });
  useEffect(() => {
    let stop = false;
    setBars([]);
    older.current = { busy: false, end: false };
    lastTrade.current = Date.now();
    fetchBars(target, tf, 500).then((b) => !stop && setBars(b)).catch(() => {});
    // Биржа — источник истины: раз в 10 с подтягиваем последние свечи поверх собранных из ленты.
    const timer = window.setInterval(() => {
      fetchBars(target, tf, 3).then((b) => !stop && setBars((prev) => (prev.length ? mergeLatest(prev, b) : prev))).catch(() => {});
    }, 10_000);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [target, tf]);
  useEffect(() => {
    if (!trades?.length || !barsRef.current.length) return;
    const fresh = trades.filter((x) => x.ts > lastTrade.current);
    if (!fresh.length) return;
    lastTrade.current = Math.max(...fresh.map((x) => x.ts));
    setBars((prev) => fresh.reduce((acc, x) => applyTrade(acc, TF_MS[tf], x.ts, x.price, x.size), prev));
  }, [trades, tf]);
  const askOlder = useCallback(() => {
    const first = barsRef.current[0];
    if (!first || older.current.busy || older.current.end) return;
    older.current.busy = true;
    fetchBars(target, tf, 500, first.t - 1)
      .then((b) => {
        const add = b.filter((x) => x.t < first.t);
        if (!add.length) older.current.end = true;
        else setBars((prev) => [...add, ...prev]);
      })
      .catch(() => {})
      .finally(() => (older.current.busy = false));
  }, [target, tf]);
  return { bars, barsRef, askOlder };
}

/** Биржи монеты (/api/coin); pickFirst — сразу открыть ту же биржу или первую. */
export function useCoin(target: ChartTarget, onTarget: (t: ChartTarget) => void) {
  const [venues, setVenues] = useState<{ venue: VenueId; symbol: string }[]>([]);
  const findCoin = useCallback((base: string, kind: MarketKind, pickFirst: boolean) => {
    const b = base.trim().toUpperCase();
    if (!b) return;
    fetch(`/api/coin?${new URLSearchParams({ base: b, kind })}`)
      .then((r) => r.json())
      .then((d) => {
        const rows = (d.rows || []) as { venue: VenueId; symbol: string }[];
        setVenues(rows);
        if (pickFirst && rows.length) {
          const same = rows.find((r) => r.venue === target.venue) || rows[0];
          onTarget({ venue: same.venue, symbol: same.symbol, kind, base: b });
        }
      })
      .catch(() => {});
  }, [target.venue, onTarget]);
  useEffect(() => findCoin(target.base, target.kind, false), [target.base, target.kind]); // eslint-disable-line react-hooks/exhaustive-deps
  return { venues, findCoin };
}

/** Свечной график lightweight-charts с объёмом; crosshair → bus (только от мыши: программная установка не эхом). */
export function useCandleChart(box: React.RefObject<HTMLDivElement | null>, lang: "en" | "ru", slot: number, bus: CrossBus,
  syncCross: boolean, onOlder: () => void) {
  const chartRef = useRef<IChartApi | null>(null);
  const [api, setApi] = useState<{ chart: IChartApi; candle: ISeriesApi<"Candlestick">; vol: ISeriesApi<"Histogram"> } | null>(null);
  const olderRef = useRef(onOlder);
  olderRef.current = onOlder;
  const sync = useRef(syncCross);
  sync.current = syncCross;
  useEffect(() => {
    if (!box.current) return;
    const own: { chart: IChartApi | null } = { chart: null }; // подпись оси знает свой x (у края — без подписи)
    const base = { ...look, ...chartText(lang, own), crosshair: { ...look.crosshair, mode: CrosshairMode.Normal } };
    const chart = createChart(box.current, {
      ...base,
      layout: { ...base.layout, panes: { separatorHoverColor: "rgba(200,245,66,.25)", enableResize: true } },
      rightPriceScale: { ...look.rightPriceScale, scaleMargins: { top: 0.06, bottom: 0.2 } },
    });
    const candle = chart.addSeries(CandlestickSeries, { borderVisible: false });
    const vol = chart.addSeries(HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    chart.timeScale().subscribeVisibleLogicalRangeChange((range: LogicalRange | null) => {
      if (range && range.from < 5) olderRef.current();
    });
    chart.subscribeCrosshairMove((p: MouseEventParams<Time>) => {
      if (!p.sourceEvent || !sync.current) return;
      crossEmit(bus, slot, typeof p.time === "number" ? p.time * 1000 : null);
    });
    own.chart = chart;
    // lightweight-charts кэширует текст подписи времени по метке: подпись, отформатированная вдали от края, остаётся при
    // сдвиге к краю (срезанное «20» вместо «13:20»). Сброс кэша при сдвиге — подпись у края пересчитывается и пропадает.
    let edgeFrame = 0;
    chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
      if (edgeFrame) return;
      edgeFrame = requestAnimationFrame(() => { edgeFrame = 0; chart.applyOptions({ timeScale: {} }); });
    });
    chartRef.current = chart;
    setApi({ chart, candle, vol });
    return () => {
      cancelAnimationFrame(edgeFrame);
      chart.remove();
      chartRef.current = null;
      setApi(null);
    };
  }, [lang]); // eslint-disable-line react-hooks/exhaustive-deps
  const theme = useTheme();
  useEffect(() => {
    api?.chart.applyOptions({ ...lookColors(), layout: { ...lookColors().layout, panes: { separatorColor: cssVar("--line") } } });
    const up = sideColor(true), down = sideColor(false);
    api?.candle.applyOptions({ upColor: up, downColor: down, wickUpColor: up, wickDownColor: down });
  }, [api, theme]);
  return { chartRef, api };
}

/** Данные свечей и объёма; при смене монеты/ТФ — хвост в видимой области. */
export function useCandleData(api: ReturnType<typeof useCandleChart>["api"], bars: Bar[], vol: boolean) {
  const theme = useTheme();
  useEffect(() => {
    if (!api) return;
    const time = (b: Bar) => (b.t / 1000) as UTCTimestamp;
    if (bars.length) api.candle.applyOptions({ priceFormat: tickFormat(bars[bars.length - 1].c) });
    api.candle.setData(bars.map((b) => ({ time: time(b), open: b.o, high: b.h, low: b.l, close: b.c })));
    api.vol.setData(vol ? bars.map((b) => ({ time: time(b), value: b.v || 0, color: sideColor(b.c >= b.o, 0.35) })) : []);
  }, [api, bars, vol, theme]);
}

/** Слот получает чужое перекрестие: вертикаль по времени (с округлением к своему ТФ). */
export function useCrossTarget(api: ReturnType<typeof useCandleChart>["api"], bus: CrossBus, slot: number,
  barsRef: React.RefObject<Bar[]>, tf: Tf) {
  useEffect(() => {
    if (!api) return;
    bus.set(slot, (t) => {
      const at = t == null ? -1 : Math.floor(t / TF_MS[tf]) * TF_MS[tf];
      const b = barsRef.current?.find((x) => x.t === at);
      if (b) api.chart.setCrosshairPosition(b.c, (b.t / 1000) as UTCTimestamp, api.candle);
      else api.chart.clearCrosshairPosition();
    });
    return () => {
      bus.delete(slot);
    };
  }, [api, bus, slot, tf, barsRef]);
}

/** Доп. график раскладки: монета, рынок, биржа, ТФ, свои индикаторы; «⇄» — поменять с главным. */
// UX-19: постоянный порядок бирж без ключа
const VENUE_ORDER = ["binance", "bybit", "okx", "bitget", "bingx", "gate", "kucoin", "mexc", "htx", "hyperliquid", "blofin"];
/** UX-19: биржи с открытым ключом первыми, по порядку ключей, остальные — в постоянном порядке. */
export function byKey<T extends { venue: VenueId }>(venues: T[], keyedIds: VenueId[]) {
  const rank = (v: VenueId) => { const i = keyedIds.indexOf(v); return i >= 0 ? i : keyedIds.length + (VENUE_ORDER.indexOf(v) + 1 || VENUE_ORDER.length + 1); };
  return [...venues].sort((a, b) => rank(a.venue) - rank(b.venue));
}

export function ExtraChart({ slot, value, onChange, onSwap, tapes, bus, syncCross, keyedIds }: {
  slot: number; value: Slot; onChange: (s: Slot) => void; onSwap: () => void;
  tapes: Record<string, TapeTrade[]>; bus: CrossBus; syncCross: boolean; keyedIds: VenueId[];
}) {
  const { t, lang } = useI18n();
  const { target, tf } = value;
  const setTarget = useCallback((next: ChartTarget) => onChange({ target: next, tf }), [onChange, tf]);
  const { venues, findCoin } = useCoin(target, setTarget);
  const [coin, setCoin] = useState(target.base);
  useEffect(() => setCoin(target.base), [target.base]);
  const { bars, barsRef, askOlder } = useBars(target, tf, tapes[`${target.venue}|${target.symbol}`]);
  const box = useRef<HTMLDivElement>(null);
  const { chartRef, api } = useCandleChart(box, lang, slot, bus, syncCross, askOlder);
  useCandleData(api, bars, true);
  useCrossTarget(api, bus, slot, barsRef, tf);
  const [studies, setStudies] = useStudyItems(`scalp.studies.${slot}`, STUDIES0);
  const q = useMemo(() => ({ venue: target.venue, symbol: target.symbol, kind: target.kind, tf }), [target, tf]);
  const times = useMemo(() => bars.map((b) => b.t / 1000), [bars]);
  const ind = useStudies(chartRef, q, studies, times);

  return (
    <div className="ly-cell">
      <div className="ly-head">
        <form className="coin-pick" onSubmit={(e) => {
          e.preventDefault();
          findCoin(coin, target.kind, true);
        }}>
          <input value={coin} onChange={(e) => setCoin(e.target.value.toUpperCase())} aria-label={t("chCoin")} placeholder="BTC" />
        </form>
        <button type="button" className="mini" onClick={() => findCoin(target.base, target.kind === "perp" ? "spot" : "perp", true)}>{target.kind}</button>
        <div className="venue-pick by-key">
          {byKey(venues, keyedIds).map((v) => (
            <button key={v.venue} type="button" className={`${v.venue === target.venue ? "on" : ""}${keyedIds.includes(v.venue) ? " keyed" : ""}`}
              data-tip={`${VENUE_LABEL[v.venue]} · ${v.symbol}${keyedIds.includes(v.venue) ? ` · ${t("venueHasKey")}` : ""}`}
              onClick={() => setTarget({ venue: v.venue, symbol: v.symbol, kind: target.kind, base: target.base })}>
              <Venue id={v.venue} />
            </button>
          ))}
        </div>
        <div className="grow" />
        <div className="tf-bar">
          {TFS.map((x) => <button key={x} type="button" className={x === tf ? "on" : ""} onClick={() => onChange({ target, tf: x })}>{x}</button>)}
        </div>
        <StudiesMenu items={studies} onChange={setStudies} rows={ind.rows} error={ind.error} />
        <button type="button" className="mini" data-tip={t("lySwap")} aria-label={t("lySwap")} onClick={onSwap}>⇄</button>
      </div>
      <div className="scalp-main" ref={box}>
        {!bars.length && <span className="muted chart-wait">{t("chLoading")}</span>}
      </div>
    </div>
  );
}

type Profile = { layout: Layout; tf: Tf; target: ChartTarget };
const PROFILES = "arb.profiles";
const loadProfiles = (): Record<string, Profile> => {
  try {
    return JSON.parse(localStorage.getItem(PROFILES) || "{}");
  } catch {
    return {};
  }
};

/** «Профиль» панели графика, как profDrop в ChartView.qml: общий ТФ, общее перекрестие и сохранённые рабочие столы. */
export function ProfileMenu({ layout, setLayout, bus, tf, target, onLoad }: {
  layout: Layout; setLayout: (l: Layout) => void; bus: CrossBus; tf: Tf; target: ChartTarget; onLoad: (p: Profile) => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(loadProfiles);
  const [name, setName] = useState("");
  const put = (next: Record<string, Profile>) => {
    setAll(next);
    try {
      localStorage.setItem(PROFILES, JSON.stringify(next));
    } catch {
      /* приватное окно — на сеанс */
    }
  };
  const saveAs = () => {
    const n = name.trim().slice(0, 40);
    if (!n) return;
    put({ ...all, [n]: { layout, tf, target } });
    setName("");
  };
  return (
    <div className="wallet">
      <button type="button" className={`ghost${open ? " on" : ""}`} onClick={() => setOpen(!open)}>{t("lyProfile")}</button>
      {open && (
        <>
          <div className="lv-menu-back" onClick={() => setOpen(false)} />
          <div className="wallet-drop prof-drop" onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
            <b>{t("lyProfiles")}</b>
            <label className="ly-sync">
              <input type="checkbox" checked={layout.syncTf} onChange={(e) => {
                const on = e.target.checked;
                setLayout({ ...layout, syncTf: on, charts: on ? layout.charts.map((c) => ({ ...c, tf })) : layout.charts });
              }} /> {t("lySyncTf")}
            </label>
            <label className="ly-sync">
              <input type="checkbox" checked={layout.syncCross} onChange={(e) => {
                setLayout({ ...layout, syncCross: e.target.checked });
                if (!e.target.checked) bus.forEach((fn) => fn(null));
              }} /> {t("lySyncCross")}
            </label>
            {Object.keys(all).sort().map((k) => (
              <div key={k} className="prof-row">
                <button type="button" onClick={() => { const p = all[k]; setLayout(p.layout); onLoad(p); setOpen(false); }}>{k}</button>
                <button type="button" className="ghost" aria-label="×" onClick={() => { const { [k]: _gone, ...rest } = all; put(rest); }}>×</button>
              </div>
            ))}
            <form className="prof-save" onSubmit={(e) => { e.preventDefault(); saveAs(); }}>
              <input value={name} placeholder={t("lyProfName")} aria-label={t("lyProfName")} onChange={(e) => setName(e.target.value)} />
              <button type="submit" className="ghost">{t("chTplSave")}</button>
            </form>
          </div>
        </>
      )}
    </div>
  );
}
