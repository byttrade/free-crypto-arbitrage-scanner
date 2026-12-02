// Индикаторы графика: каталог и ряды считает ядро (arbdesk/studies.py — тот же реестр, что у программы, эталон TradingView).
// Здесь — только меню (добавить, убрать, параметры, цвета, уровни) и отрисовка рядов на графике lightweight-charts.
import { HistogramSeries, LineSeries, LineStyle, type IChartApi, type ISeriesApi, type SeriesType, type UTCTimestamp } from "lightweight-charts";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { useWs, wsSend } from "./bus";
import { useI18n } from "./i18n";
import { ink, sideColor, useTheme } from "./theme";
import "./studies.css";

export type StudyItem = { id: string; p?: Record<string, number>; c?: string[]; lv?: number[] };
export type StudyQuery = { venue: string; symbol: string; kind: string; tf: string };
type Param = { k: string; d: number; min: number; max: number };
type Spec = { id: string; name: string; group: string; pane: "main" | "sub"; p: Param[]; o: { k: string; c: string; s: string }[];
  levels: number[]; rng: [number, number] | null };
type Out = { k: string; c: string; s: "line" | "dash" | "dots" | "hist"; v: (number | null)[] };
type Row = { id: string; label: string; pane: "main" | "sub"; lv: number[]; rng: [number, number] | null; out: Out[]; err?: string };
type Res = { t: number[]; items: Row[] };

const REFRESH_MS = 5000; // текущая свеча — не на каждую сделку; закрытие свечи — сразу (смена последнего времени)
const MAX_ITEMS = 16;    // как studies.MAX_ITEMS
let reqN = 0;

/** Выбранные индикаторы графика — в localStorage этого браузера. */
export function useStudyItems(key: string, init: StudyItem[] = []) {
  const [items, setItems] = useState<StudyItem[]>(() => {
    try {
      const v = localStorage.getItem(key);
      return v ? (JSON.parse(v) as StudyItem[]) : init;
    } catch {
      return init;
    }
  });
  const set = useCallback((next: StudyItem[]) => {
    setItems(next);
    try {
      localStorage.setItem(key, JSON.stringify(next));
    } catch {
      /* приватное окно — на сеанс */
    }
  }, [key]);
  return [items, set] as const;
}

const precision = (vals: (number | null)[]) => {
  const abs = vals.reduce<number>((m, v) => (v == null ? m : Math.max(m, Math.abs(v))), 0);
  const p = abs >= 100 ? 2 : abs >= 1 ? 4 : abs >= 0.01 ? 6 : 8;
  return { type: "price" as const, precision: p, minMove: 10 ** -p };
};

/** Ряды индикаторов от ядра на график chart. times — времена свечей графика (сек): точки вне них не рисуем. */
export function useStudies(chart: RefObject<IChartApi | null>, q: StudyQuery | null, items: StudyItem[], times: number[]) {
  const [res, setRes] = useState<Res | null>(null);
  const [error, setError] = useState("");
  const req = useRef(0);
  const n = times.length;
  const last = times[n - 1] ?? 0;
  const sig = JSON.stringify([q, items]);
  const ask = useCallback(() => {
    if (!q || !items.length || !n) {
      req.current = 0;
      setRes(null);
      return;
    }
    if (document.hidden) return;
    req.current = ++reqN;
    wsSend({ type: "studies", req: req.current, ...q, limit: Math.min(1000, Math.max(n, 100)), items });
  }, [sig, n]); // eslint-disable-line react-hooks/exhaustive-deps
  useWs("studies", (m) => {
    if (!req.current || m.req !== req.current) return;
    setError(m.error || "");
    if (!m.error) setRes({ t: m.t, items: m.items });
  }, ask);
  useEffect(() => {
    ask();
    const id = window.setInterval(ask, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [ask, last]);

  // свои серии: пересоздаются, когда меняется состав (индикаторы, панели, цвета, уровни), иначе — только данные
  const own = useRef<{ chart: IChartApi | null; shape: string; ser: ISeriesApi<SeriesType>[][] }>({ chart: null, shape: "", ser: [] });
  const timesRef = useRef(times);
  timesRef.current = times;
  const theme = useTheme();
  useEffect(() => {
    const c = chart.current;
    if (!c) return;
    const rows = res?.items ?? [];
    const shape = theme + JSON.stringify(rows.map((r) => [r.id, r.pane, r.lv, r.rng, r.out.map((o) => [o.c, o.s])]));
    const o = own.current;
    if (o.chart !== c || o.shape !== shape) {
      if (o.chart === c) {
        o.ser.flat().forEach((s) => c.removeSeries(s));
        for (let i = c.panes().length - 1; i > 0; i--) if (!c.panes()[i].getSeries().length) c.removePane(i);
      }
      let pane = c.panes().length;
      o.ser = rows.map((r) => {
        const at = r.pane === "sub" ? pane++ : 0;
        const ser = r.out.map((x, k) => {
          const base = { priceLineVisible: false, lastValueVisible: at > 0 && x.s !== "hist", crosshairMarkerVisible: false,
            ...(at > 0 && r.rng && k === 0 ? { autoscaleInfoProvider: () => ({ priceRange: { minValue: r.rng![0], maxValue: r.rng![1] } }) } : {}) };
          if (x.s === "hist") return c.addSeries(HistogramSeries, base, at) as ISeriesApi<SeriesType>;
          return c.addSeries(LineSeries, { ...base, color: ink(x.c), lineWidth: 1, lineStyle: x.s === "dash" ? LineStyle.Dashed : LineStyle.Solid,
            lineVisible: x.s !== "dots", pointMarkersVisible: x.s === "dots", pointMarkersRadius: 1.5 }, at) as ISeriesApi<SeriesType>;
        });
        // FV-04: шкала с границами (RSI 0…100) без полей сверху и снизу — иначе автомасштаб рисует метки ниже 0
        if (at > 0 && r.rng) ser[0]?.priceScale().applyOptions({ scaleMargins: { top: 0.04, bottom: 0.04 } });
        if (at > 0) r.lv.forEach((price) => ser[0]?.createPriceLine({ price, color: "#3a4654", lineWidth: 1, lineStyle: LineStyle.Dashed,
          axisLabelVisible: false, title: "" }));
        return ser;
      });
      c.panes().forEach((p, i) => i > 0 && p.setStretchFactor(1));
      if (pane > 1) c.panes()[0]?.setStretchFactor(3);
      o.chart = c;
      o.shape = shape;
    }
    if (!res) return;
    const have = new Set(timesRef.current);
    rows.forEach((r, j) => r.out.forEach((x, k) => {
      const s = o.ser[j]?.[k];
      if (!s) return;
      const pts = x.v.flatMap((v, i) => {
        const time = Math.floor(res.t[i] / 1000) as UTCTimestamp;
        if (v == null || !have.has(time)) return [];
        return [x.s === "hist" ? { time, value: v, color: sideColor(v >= 0, 0.6) } : { time, value: v }];
      });
      if (r.pane === "sub") s.applyOptions({ priceFormat: precision(x.v) });
      s.setData(pts);
    }));
  }, [chart, res, theme]);
  useEffect(() => () => {
    const o = own.current;
    try {
      o.ser.flat().forEach((s) => o.chart?.removeSeries(s));
    } catch {
      /* график уже удалён вместе с сериями */
    }
    o.ser = [];
    o.shape = "";
  }, []);

  return { rows: res?.items ?? [], times: res?.t ?? [], error };
}

/** Меню индикаторов: каталог из ядра, у элемента — параметры, цвета выходов, уровни панели. */
type Tpl = { vol: boolean; items: StudyItem[] };
const TPL_KEY = "arb.studies.tpl"; // шаблоны индикаторов — общие для графиков, как tpl/<имя> окна
function loadTpl(): Record<string, Tpl> {
  try {
    return JSON.parse(localStorage.getItem(TPL_KEY) || "{}") as Record<string, Tpl>;
  } catch {
    return {};
  }
}

/** vol/onVol/onReset — полное меню, как IndicatorsDrop окна: объём, шаблоны, «Сбросить». */
export function StudiesMenu({ items, onChange, rows = [], error = "", vol, onVol, onReset }: {
  items: StudyItem[]; onChange: (next: StudyItem[]) => void; rows?: Row[]; error?: string;
  vol?: boolean; onVol?: (on: boolean) => void; onReset?: () => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [tpl, setTpl] = useState(loadTpl);
  const [tplName, setTplName] = useState("");
  const putTpl = (next: Record<string, Tpl>) => {
    setTpl(next);
    try {
      localStorage.setItem(TPL_KEY, JSON.stringify(next));
    } catch {
      /* приватное окно — на сеанс */
    }
  };
  const [cat, setCat] = useState<Spec[]>([]);
  const [folder, setFolder] = useState("");
  const req = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  useWs("studies_catalog", (m) => {
    if (m.req !== req.current || !m.rows) return;
    setCat(m.rows);
    setFolder(m.folder || "");
  });
  useEffect(() => {
    if (!open) return;
    req.current = ++reqN;
    wsSend({ type: "studies_catalog", req: req.current }); // при каждом открытии: свои индикаторы могли появиться
    const off = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);
  const spec = (id: string) => cat.find((s) => s.id === id);
  const patch = (j: number, p: Partial<StudyItem>) => onChange(items.map((it, i) => (i === j ? { ...it, ...p } : it)));

  return (
    <div className="ind-wrap" ref={box}>
      <button type="button" className={`ghost${open ? " on" : ""}${error ? " st-bad" : ""}`} data-tip={error || undefined} onClick={() => setOpen((v) => !v)}>
        ƒ {t("chInd")}
      </button>
      {open && (
        <div className="ind-menu st-menu" role="dialog" aria-label={t("chInd")}>
          <div className="tg-head">
            <b>{t("chInd")}</b>
            <button type="button" className="ghost" aria-label="×" onClick={() => setOpen(false)}>×</button>
          </div>
          {onVol && (
            <label className="ind-row st-vol">
              <input type="checkbox" checked={!!vol} onChange={(e) => onVol(e.target.checked)} /> {t("chVolume")}
            </label>
          )}
          <select value="" disabled={items.length >= MAX_ITEMS}
            onChange={(e) => e.target.value && onChange([...items, { id: e.target.value }])}>
            <option value="">+ {t("chAddInd")}</option>
            {cat.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          {items.map((it, j) => {
            const s = spec(it.id);
            const err = rows[j]?.id === it.id ? rows[j].err : undefined;
            return (
              <div key={`${j}${JSON.stringify(it)}`} className="st-item">
                <div className="ind-row">
                  <b>{s?.name ?? it.id}</b>
                  <span className="st-cols">
                    {(s?.o ?? []).map((o, k) => (
                      <input key={o.k} type="color" aria-label={o.k} value={it.c?.[k] ?? o.c}
                        onChange={(e) => {
                          const c = (s?.o ?? []).map((x, i) => it.c?.[i] ?? x.c);
                          c[k] = e.target.value;
                          patch(j, { c });
                        }} />
                    ))}
                  </span>
                  <button type="button" className="mini sell" aria-label={t("jDrop")} data-tip={t("jDrop")}
                    onClick={() => onChange(items.filter((_, i) => i !== j))}>×</button>
                </div>
                {s && s.p.length > 0 && (
                  <div className="ind-row st-params">
                    {s.p.map((p) => (
                      <label key={p.k}>
                        {p.k}
                        <input type="number" min={p.min} max={p.max} step={Number.isInteger(p.d) ? 1 : "any"}
                          defaultValue={it.p?.[p.k] ?? p.d}
                          onBlur={(e) => e.target.value !== "" && patch(j, { p: { ...it.p, [p.k]: Number(e.target.value) } })}
                          onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
                      </label>
                    ))}
                  </div>
                )}
                {s?.pane === "sub" && (
                  <label className="ind-row">
                    {t("chLevels")}
                    <input defaultValue={(it.lv ?? s.levels).join(", ")}
                      onBlur={(e) => patch(j, { lv: e.target.value.split(/[ ,;]+/).filter(Boolean).map(Number).filter(Number.isFinite).slice(0, 4) })} />
                  </label>
                )}
                {err && <small className="st-err">{err}</small>}
              </div>
            );
          })}
          {error && <small className="st-err">{error}</small>}
          {onVol && (
            <>
              <b className="muted st-tpl-h">{t("chTemplates")}</b>
              {Object.keys(tpl).sort().map((k) => (
                <div key={k} className="prof-row">
                  <button type="button" onClick={() => { onChange(tpl[k].items || []); onVol(tpl[k].vol ?? true); }}>{k}</button>
                  <button type="button" className="ghost" aria-label="×" onClick={() => { const { [k]: _gone, ...rest } = tpl; putTpl(rest); }}>×</button>
                </div>
              ))}
              <form className="prof-save st-tpl-save" onSubmit={(e) => {
                e.preventDefault();
                const n = tplName.trim().slice(0, 40);
                if (n) putTpl({ ...tpl, [n]: { vol: !!vol, items } });
                setTplName("");
              }}>
                <label className="field">
                  <span>{t("chTplName")}</span>
                  <input value={tplName} onChange={(e) => setTplName(e.target.value)} />
                </label>
                <button type="submit" className="ghost">{t("chTplSave")}</button>
              </form>
            </>
          )}
          {/* окно открывает папку в Finder; браузер не может — путь в подсказке, щелчок копирует его */}
          {folder && <button type="button" className="ghost wide" data-tip={folder} onClick={() => navigator.clipboard?.writeText(folder).catch(() => {})}>{t("chUserFolder")}</button>}
          {onReset && <button type="button" className="ghost wide" onClick={onReset}>{t("chReset")}</button>}
        </div>
      )}
    </div>
  );
}
