// Рисунки на графике — как в программе: горизонталь, луч, трендовая, канал,
// Фибоначчи, прямоугольник, текст, измеритель. Точки — (время свечи в мс, цена): переживают догрузку истории, масштаб и ТФ.
// Хранятся в localStorage по бирже, рынку и символу тем же списком, что у программы. Слой — SVG поверх lightweight-charts.
import type { IChartApi, ISeriesApi, Logical } from "lightweight-charts";
import { useCallback, useEffect, useRef, useState, type MouseEvent as RMouseEvent, type ReactElement } from "react";
import { price as fmt } from "./Dom";
import { useI18n, type Msg } from "./i18n";
import { ink, sideColor, useTheme } from "./theme";
import type { Bar } from "./indicators";

export type DrawKind = "hline" | "ray" | "trend" | "channel" | "fib" | "rect" | "text" | "measure";
export type Drawing = { id: string; kind: DrawKind; pts: [number, number][]; color: string; alert: boolean; text?: string };
type Target = { venue: string; kind: string; symbol: string };

const NEED: Record<DrawKind, number> = { hline: 1, ray: 2, trend: 2, channel: 3, fib: 2, rect: 2, text: 1, measure: 2 };
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1, 1.272, 1.618];
const COLORS = ["#1e90ff", "#f5a524", "#e879f9", "#22d3ee", "#c8f542", "#f31260", "#17c964", "#e2e8f0"];
const TOOLS: [DrawKind | "", string, Msg][] = [["", "↖", "drCursor"], ["hline", "—", "drHline"], ["ray", "↗", "drRay"],
  ["trend", "╱", "drTrend"], ["channel", "⫽", "drChannel"], ["fib", "F", "drFib"], ["rect", "▭", "drRect"],
  ["text", "T", "drText"], ["measure", "⇕", "drMeasure"]];

const storeKey = (t: Target) => `arb.draw.${t.venue}|${t.kind}|${t.symbol}`;

function load(t: Target): Drawing[] {
  try {
    const raw = JSON.parse(localStorage.getItem(storeKey(t)) || "[]");
    return Array.isArray(raw) ? raw.filter((d) => d && NEED[d.kind as DrawKind] && d.pts?.length === NEED[d.kind as DrawKind]) : [];
  } catch {
    return [];
  }
}

function save(t: Target, items: Drawing[]) {
  try {
    const keep = items.filter((d) => d.kind !== "measure");
    if (keep.length) localStorage.setItem(storeKey(t), JSON.stringify(keep));
    else localStorage.removeItem(storeKey(t));
  } catch {
    /* приватное окно — рисунки на сеанс */
  }
}

/** Рисунки монеты, выбранный инструмент, выделение и магнит. */
export function useDraw(target: Target) {
  const k = storeKey(target);
  const [items, setItems] = useState<Drawing[]>(() => load(target));
  const [sel, setSel] = useState("");
  const [tool, setTool] = useState<DrawKind | "">("");
  const [magnet, setMagnet] = useState(true);
  const tgt = useRef(target);
  tgt.current = target;
  useEffect(() => {
    setItems(load(tgt.current));
    setSel("");
  }, [k]);
  const commit = useCallback((next: Drawing[]) => {
    setItems(next);
    save(tgt.current, next);
  }, []);
  const add = (kind: DrawKind, pts: [number, number][]) => {
    const n = items.length;
    const d: Drawing = { id: `${Date.now().toString(16)}${n.toString(16)}`, kind, pts, color: COLORS[n % COLORS.length], alert: false,
      ...(kind === "text" ? { text: "Text" } : {}) };
    commit([...items.filter((x) => kind !== "measure" || x.kind !== "measure"), d]); // измеритель — один, не сохраняется
    setSel(kind === "measure" ? "" : d.id);
    setTool("");
  };
  const persist = () => setItems((xs) => {
    save(tgt.current, xs); // после перетаскивания: точки уже в состоянии
    return xs;
  });
  const patchSel = (p: Partial<Drawing>) => commit(items.map((d) => (d.id === sel ? { ...d, ...p } : d)));
  const remove = () => {
    if (!sel) return;
    commit(items.filter((d) => d.id !== sel));
    setSel("");
  };
  return { items, setItems, commit, persist, sel, setSel, tool, setTool, magnet, setMagnet, add, patchSel, remove };
}
export type Draw = ReturnType<typeof useDraw>;

/** Полоса инструментов слева от графика. */
export function DrawTools({ d }: { d: Draw }) {
  const { t } = useI18n();
  return (
    <div className="dr-tools">
      {TOOLS.map(([k, icon, label]) => (
        <button key={k} type="button" className={d.tool === k ? "on" : ""} data-tip={t(label)} aria-label={t(label)}
          onClick={() => d.setTool(k)}>{icon}</button>
      ))}
      <i />
      <button type="button" className={d.magnet ? "on" : ""} data-tip={t("drMagnet")} aria-label={t("drMagnet")}
        onClick={() => d.setMagnet(!d.magnet)}>⊙</button>
      {d.items.some((x) => x.kind !== "measure") && (
        <button type="button" data-tip={t("drClear")} aria-label={t("drClear")} onClick={() => {
          d.commit([]);
          d.setSel("");
        }}>✕</button>
      )}
    </div>
  );
}

type Pending = { kind: DrawKind; pts: [number, number][] };

/** SVG-слой рисунков над верхней панелью графика: перерисовка на прокрутку, масштаб и движение мыши. */
export function DrawLayer({ d, chart, series, bars, tfMs }: {
  d: Draw; chart: IChartApi | null; series: ISeriesApi<"Candlestick"> | null; bars: Bar[]; tfMs: number;
}) {
  const { t } = useI18n();
  useTheme(); // перерисовка цветов при смене темы
  const svg = useRef<SVGSVGElement>(null);
  const [, setFrame] = useState(0);
  const [pending, setPending] = useState<Pending | null>(null);
  const [cursor, setCursor] = useState<[number, number] | null>(null);
  const press = useRef<{ x: number; y: number } | null>(null);
  const drag = useRef<{ id: string; i: number; start: [number, number]; orig: [number, number][] } | null>(null);

  useEffect(() => {
    if (!chart) return;
    let raf = 0;
    const redraw = () => {
      if (!raf) raf = requestAnimationFrame(() => {
        raf = 0;
        setFrame((f) => f + 1);
      });
    };
    const off = () => {
      d.setSel("");
      d.setItems((xs) => (xs.some((x) => x.kind === "measure") ? xs.filter((x) => x.kind !== "measure") : xs));
    };
    const ts = chart.timeScale();
    ts.subscribeVisibleLogicalRangeChange(redraw);
    ts.subscribeSizeChange(redraw);
    chart.subscribeCrosshairMove(redraw);
    chart.subscribeClick(off);
    return () => {
      cancelAnimationFrame(raf);
      ts.unsubscribeVisibleLogicalRangeChange(redraw);
      ts.unsubscribeSizeChange(redraw);
      chart.unsubscribeCrosshairMove(redraw);
      chart.unsubscribeClick(off);
    };
  }, [chart]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!d.tool) setPending(null);
  }, [d.tool]);

  // время ↔ логический индекс свечи (между свечами и за краями — по шагу таймфрейма), как _k_of_t/_t_of_k программы
  const T = bars.map((b) => b.t);
  const n = T.length;
  const kOfT = (x: number) => {
    if (!n) return 0;
    if (x >= T[n - 1]) return n - 1 + (x - T[n - 1]) / tfMs;
    if (x <= T[0]) return (x - T[0]) / tfMs;
    let lo = 0;
    let hi = n - 1;
    while (hi - lo > 1) {
      const m = (lo + hi) >> 1;
      if (T[m] <= x) lo = m;
      else hi = m;
    }
    return lo + (x - T[lo]) / Math.max(T[lo + 1] - T[lo], 1);
  };
  const tOfK = (k: number) => {
    if (k >= n - 1) return T[n - 1] + (k - (n - 1)) * tfMs;
    if (k <= 0) return T[0] + k * tfMs;
    const i = Math.floor(k);
    return T[i] + (k - i) * (T[i + 1] - T[i]);
  };
  if (!chart || !series || !n) return null;
  const ts = chart.timeScale();
  const W = svg.current?.clientWidth ?? 0;
  const plotW = Math.max(0, W - chart.priceScale("right").width());
  const H = chart.panes()[0]?.getHeight() ?? 0;
  const xOf = (x: number) => ts.logicalToCoordinate(kOfT(x) as Logical) ?? NaN;
  const yOf = (p: number) => series.priceToCoordinate(p) ?? NaN;

  /** Точка под курсором: время свечи; цена — с магнитом к O/H/L/C ближе 14 px. */
  const point = (e: { clientX: number; clientY: number }): [number, number] | null => {
    const r = svg.current?.getBoundingClientRect();
    if (!r) return null;
    const x = e.clientX - r.left;
    const y = e.clientY - r.top;
    const lg = ts.coordinateToLogical(x);
    let p: number | null = series.coordinateToPrice(y);
    if (lg == null || p == null) return null;
    const k = Math.round(lg);
    const b = bars[k];
    if (d.magnet && b) {
      const near = [b.o, b.h, b.l, b.c].map((v) => [Math.abs(yOf(v) - y), v]).sort((a, c) => a[0] - c[0])[0];
      if (near[0] <= 14) p = near[1];
    }
    return [Math.round(tOfK(k)), p];
  };

  const addPoint = (pt: [number, number]) => {
    const kind = (pending?.kind ?? d.tool) as DrawKind;
    const pts = [...(pending?.pts ?? []), pt];
    if (pts.length >= NEED[kind]) {
      setPending(null);
      d.add(kind, pts);
    } else setPending({ kind, pts });
  };

  const startDrag = (e: RMouseEvent, id: string, i: number) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const pt = point(e);
    const item = d.items.find((x) => x.id === id);
    if (!pt || !item) return;
    if (item.kind !== "measure") {
      d.setSel(id);
      d.setItems((xs) => xs.filter((x) => x.kind !== "measure"));
    }
    drag.current = { id, i, start: pt, orig: item.pts.map((q) => [...q] as [number, number]) };
    const move = (ev: MouseEvent) => {
      const g = drag.current;
      const now = g && point(ev);
      if (!g || !now) return;
      const pts: [number, number][] = g.i >= 0
        ? g.orig.map((q, j) => (j === g.i ? now : q))
        : g.orig.map(([tm, p]) => {
          const dk = kOfT(now[0]) - kOfT(g.start[0]); // всё тело: сдвиг на столько же свечей и цены
          return [Math.round(tOfK(kOfT(tm) + dk)), p + now[1] - g.start[1]];
        });
      d.setItems((xs) => xs.map((x) => (x.id === g.id ? { ...x, pts } : x)));
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      drag.current = null;
      d.persist();
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };
  const items: (Drawing & { preview?: boolean })[] = [...d.items];
  if (pending && cursor) items.push({ id: "", kind: pending.kind, pts: [...pending.pts, cursor], color: "#94a3b8", alert: false, text: "Text", preview: true });

  const render = (x: Drawing & { preview?: boolean }) => {
    const pts = x.pts.map(([tm, p]) => [xOf(tm), yOf(p)] as [number, number]);
    if (pts.some(([a, b]) => !Number.isFinite(a) || !Number.isFinite(b))) return null;
    const sel = x.id !== "" && x.id === d.sel;
    const grab = (i: number) => (e: RMouseEvent) => !x.preview && startDrag(e, x.id, i);
    const body = grab(-1);
    let col = ink(x.color);
    const els: ReactElement[] = [];
    const seg = (x1: number, y1: number, x2: number, y2: number, key: string, op = 1) => {
      els.push(<line key={key} x1={x1} y1={y1} x2={x2} y2={y2} stroke={col} strokeOpacity={op} strokeWidth={sel ? 1.6 : 1} />);
      els.push(<line key={`${key}h`} x1={x1} y1={y1} x2={x2} y2={y2} className="dr-hit" onMouseDown={body} />);
    };
    const tag = (x0: number, y0: number, s: string, key: string, bg = col) => {
      const w = s.length * 6.6 + 12;
      els.push(<g key={key} className="dr-tag" onMouseDown={body}><rect x={x0} y={y0} width={w} height={18} rx={3} fill={bg} />
        <text x={x0 + 6} y={y0 + 13}>{s}</text></g>);
      return w;
    };
    const [x1, y1] = pts[0];
    if (x.kind === "hline") {
      seg(0, y1, plotW, y1, "l");
      tag(plotW, y1 - 9, fmt(x.pts[0][1]), "t");
    } else if (pts.length === 1) {
      /* предпросмотр многоточечных: одна точка */
    } else if (x.kind === "ray" || x.kind === "trend" || x.kind === "channel") {
      let [x2, y2] = pts[1];
      if (x.kind === "ray") {
        const end = x2 >= x1 ? plotW : 0;
        [x2, y2] = x2 !== x1 ? [end, y1 + ((y2 - y1) * (end - x1)) / (x2 - x1)] : [x1, y2 < y1 ? 0 : H];
      }
      seg(x1, y1, x2, y2, "l");
      if (x.kind === "channel" && pts.length === 3) {
        const dy = pts[2][1] - (y1 + (y2 - y1) * (x2 !== x1 ? (pts[2][0] - x1) / (x2 - x1) : 0));
        seg(x1, y1 + dy, x2, y2 + dy, "l2");
        els.unshift(<polygon key="f" points={`${x1},${y1} ${x2},${y2} ${x2},${y2 + dy} ${x1},${y1 + dy}`} fill={col} fillOpacity={0.12} />);
      }
    } else if (x.kind === "fib") {
      const [x2] = pts[1];
      const xa = Math.min(x1, x2);
      const xb = Math.max(x1, x2) - xa < 40 ? plotW : Math.max(x1, x2);
      const [p1, p2] = [x.pts[0][1], x.pts[1][1]];
      FIB.forEach((lv) => {
        const p = p2 - (p2 - p1) * lv; // 0 — вторая точка, 1 — первая
        const y = yOf(p);
        if (!Number.isFinite(y) || y < -20 || y > H + 20) return;
        seg(xa, y, xb, y, `f${lv}`, lv === 0 || lv === 0.5 || lv === 1 ? 1 : 0.6);
        tag(xa, y - 19, `${lv}  ${fmt(p)}`, `ft${lv}`);
      });
    } else if (x.kind === "rect" || x.kind === "measure") {
      const [x2, y2] = pts[1];
      const dp = x.pts[1][1] - x.pts[0][1];
      if (x.kind === "measure") col = sideColor(dp >= 0);
      els.push(<rect key="r" x={Math.min(x1, x2)} y={Math.min(y1, y2)} width={Math.abs(x2 - x1)} height={Math.abs(y2 - y1)}
        fill={col} fillOpacity={x.kind === "measure" ? 0.15 : 0.12} stroke={col} strokeWidth={sel ? 1.6 : 1} className="dr-body" onMouseDown={body} />);
      if (x.kind === "measure") {
        const nBars = Math.abs(Math.round(kOfT(x.pts[1][0]) - kOfT(x.pts[0][0])));
        const s = `${dp >= 0 ? "+" : "−"}${fmt(Math.abs(dp))} (${dp / x.pts[0][1] * 100 >= 0 ? "+" : ""}${(dp / x.pts[0][1] * 100).toFixed(2)}%) · ${nBars}`;
        const w = s.length * 6.6 + 12;
        tag((x1 + x2) / 2 - w / 2, Math.max(y1, y2) + 4, s, "m");
      }
    }
    if (x.kind === "text") tag(x1, y1 - 9, x.text || "Text", "tx");
    if (!x.preview) {
      pts.forEach(([hx, hy], i) => els.push(
        <rect key={`p${i}`} x={hx - 4} y={hy - 4} width={8} height={8} className={`dr-pt${sel ? " on" : ""}`} onMouseDown={grab(i)} />,
      ));
    }
    return <g key={x.id || "preview"} opacity={x.preview ? 0.8 : 1}>{els}</g>;
  };

  const selD = d.items.find((x) => x.id === d.sel);
  return (
    <>
      <svg ref={svg} className="dr-layer" style={{ height: H }}>
        <defs><clipPath id="dr-clip"><rect x={0} y={0} width={plotW} height={H} /></clipPath></defs>
        <g clipPath="url(#dr-clip)">{items.filter((x) => x.kind !== "hline").map(render)}</g>
        {items.filter((x) => x.kind === "hline").map(render)}
        {d.tool && (
          <rect className="dr-catch" x={0} y={0} width={plotW} height={H}
            onMouseDown={(e) => {
              if (e.button !== 0) return;
              e.preventDefault();
              const pt = point(e);
              press.current = { x: e.clientX, y: e.clientY };
              if (pt) addPoint(pt);
            }}
            onMouseMove={(e) => setCursor(point(e))}
            onMouseUp={(e) => {
              const p0 = press.current;
              press.current = null;
              // протяжка: вторая точка — там, где отпустили
              if (p0 && pending?.pts.length === 1 && Math.abs(e.clientX - p0.x) + Math.abs(e.clientY - p0.y) > 6) {
                const pt = point(e);
                if (pt) addPoint(pt);
              }
            }}
            onMouseLeave={() => setCursor(null)} />
        )}
      </svg>
      {selD && (
        <div className="dr-sel">
          <button type="button" className="dr-color" style={{ background: selD.color }} aria-label={t("drColor")} data-tip={t("drColor")}
            onClick={() => d.patchSel({ color: COLORS[(COLORS.indexOf(selD.color) + 1) % COLORS.length] })} />
          {selD.kind === "text" && (
            <input key={selD.id} defaultValue={selD.text || ""} maxLength={80} aria-label={t("drText")}
              onBlur={(e) => d.patchSel({ text: e.target.value.slice(0, 80) || "Text" })}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
          )}
          <button type="button" className="mini sell" onClick={d.remove}>{t("drDelete")}</button>
        </div>
      )}
    </>
  );
}

/** Esc — снять инструмент, Delete/Backspace — удалить выделенный рисунок (не в полях ввода). */
export function useDrawKeys(d: Draw) {
  const ref = useRef(d);
  ref.current = d;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof Element && e.target.closest("input, textarea, select")) return;
      const x = ref.current;
      if (e.key === "Escape" && x.tool) x.setTool("");
      else if ((e.key === "Delete" || e.key === "Backspace") && x.sel) x.remove();
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
