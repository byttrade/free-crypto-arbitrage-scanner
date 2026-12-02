// Окно выбора пары — фильтр, порядок и строки, общие с окном программы:
// одни данные — один порядок и одни тексты (tests/test_pairpick.py сверяет обе стороны).
// Без импортов React/i18n: модуль собирается esbuild и запускается node в тестах.

export type MarketRow = { symbol: string; base: string; last: number; pct: number | null; vol: number; listed: number | null };
export type Tab = "fav" | "vol" | "gain" | "loss" | "new";
export type Col = "base" | "last" | "pct" | "vol";
type Key = Col | "listed";

export const TABS: Tab[] = ["fav", "vol", "gain", "loss", "new"];
export const COLS: Col[] = ["base", "last", "pct", "vol"];
const TAB_SORT: Record<Tab, [Key, boolean]> = { fav: ["vol", true], vol: ["vol", true], gain: ["pct", true], loss: ["pct", false], new: ["listed", true] };

const cmp = (a: string | number, b: string | number) => (a < b ? -1 : a > b ? 1 : 0);

/** Фильтр и порядок: поиск по монете (точное, начало, вхождение); колонка важнее вкладки; пустые внизу; равные — А→Я. */
export function order(rows: MarketRow[], q = "", tab: Tab = "vol", col: Col | "" = "", desc = true, favs: Iterable<string> = []): MarketRow[] {
  const Q = q.trim().toUpperCase().split("/")[0];
  const fav = new Set(favs);
  let out = Q ? rows.filter((r) => r.base.toUpperCase().includes(Q)) : [...rows];
  if (tab === "fav") out = out.filter((r) => fav.has(r.symbol));
  else if (tab === "new") out = out.filter((r) => r.listed); // без даты листинга «новизну» не знаем
  const [key, rev] = col && COLS.includes(col) ? [col, desc] : TAB_SORT[tab] || TAB_SORT.vol;
  const rank = (r: MarketRow) => (!Q ? 0 : r.base.toUpperCase() === Q ? 0 : r.base.toUpperCase().startsWith(Q) ? 1 : 2);
  const blank = (r: MarketRow) => (r[key] == null ? 1 : 0);
  return out.sort((a, b) => rank(a) - rank(b) || blank(a) - blank(b)
    || (blank(a) ? 0 : cmp(a[key] as string | number, b[key] as string | number) * (rev ? -1 : 1))
    || cmp(a.base, b.base) || cmp(a.symbol, b.symbol));
}

/** Цвет кружка монеты (логотипов монет нет) — как CoinBadge.qml и pairpick.hue. */
export const hue = (base: string) => [...base].reduce((h, c, i) => h + c.charCodeAt(0) * (i + 1), 0) * 37 % 360;

/** Цена как fmt.price_grp окна: 10 значащих, без экспоненты, разделитель тысяч sep. */
export function priceText(p: number, sep = ","): string {
  const s = p.toLocaleString("en-US", { maximumSignificantDigits: 10, useGrouping: false });
  const [whole, frac] = s.split(".");
  const w = whole.replace("-", "").length <= 3 ? whole : Number(whole).toLocaleString("en-US").replace(/,/g, sep);
  return frac ? `${w}.${frac}` : w;
}

/** Объём как fmt.money окна. */
export const money = (n: number) =>
  n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}K` : n.toFixed(0);

const p2 = (n: number) => String(n).padStart(2, "0");
export const dateText = (ms: number | null) => {
  if (!ms) return "";
  const d = new Date(ms);
  return `${p2(d.getUTCDate())}.${p2(d.getUTCMonth() + 1)}.${d.getUTCFullYear()}`;
};

export type ViewRow = { symbol: string; base: string; label: string; quote: string; last: string; pct: string; up: boolean;
  vol: string; date: string; fav: boolean; hue: number };

export function viewRow(r: MarketRow, favs: Iterable<string> = [], dates = false, sep = ","): ViewRow {
  const label = r.symbol.split(":")[0];
  return {
    symbol: r.symbol, base: r.base, label, quote: label.split("/")[1] || "",
    last: r.last ? priceText(r.last, sep) : "—",
    pct: r.pct != null ? `${r.pct >= 0 ? "+" : ""}${r.pct.toFixed(2)}%` : "—", up: r.pct != null && r.pct >= 0,
    vol: r.vol ? money(r.vol) : "—", date: dates ? dateText(r.listed) : "", fav: new Set(favs).has(r.symbol), hue: hue(r.base),
  };
}
