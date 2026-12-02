// Раскладка формы «Скальпинг» — один расчёт для окна и веба: те же формулы дают те же
// прямоугольники при том же размере, отсюда совпадение склеек окно|веб. Чистые функции — tests/scalp.check.ts.
//
//  ┌──────────────────────────── HEAD ────────────────────────────┐
//  │ кластеры (растягивается) │ профиль │ стакан │ лента          │  ← шапка колонок COL_HEAD, дальше общие строки ROW_H
//  └──────────────────────────── FOOT ────────────────────────────┘
// Кластеры, профиль и стакан делят одну ценовую ось: строка = rowTicks × tick (`row` из flow.clusters).

export const HEAD = 36; // шапка: монета, ключ, интервал, фильтры ленты, «спидометр»
export const FOOT = 26; // низ: рабочие объёмы, позиция, статус
export const COL_HEAD = 32; // шапка колонок: у кластеров — время и дельта столбца
export const ROW_H = 16; // строка ценовой оси
export const COL_W = 52; // столбец кластеров: «12.3k» шрифтом 10 px
export const TAPE_ROW = 16;
/** Шаг ряда оси в тиках (rowTicks) — выбор в шапке; тот же ряд в окне. */
export const ROWT = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000];

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export type Rect = { x: number; y: number; w: number; h: number };
export type Layout = { head: Rect; foot: Rect; clusters: Rect; profile: Rect; ladder: Rect; tape: Rect; rows: number; cols: number };

/** Прямоугольники панелей по размеру окна w×h (px). Ширины — доля окна в пределах, кластеры берут остаток. */
export function layout(w: number, h: number): Layout {
  const tapeW = clamp(Math.round(w * 0.17), 170, 260);
  const ladderW = clamp(Math.round(w * 0.2), 220, 300);
  const profW = clamp(Math.round(w * 0.07), 64, 110);
  const clW = Math.max(0, w - tapeW - ladderW - profW);
  const bodyH = Math.max(0, h - HEAD - FOOT);
  const y = HEAD;
  return {
    head: { x: 0, y: 0, w, h: HEAD },
    foot: { x: 0, y: h - FOOT, w, h: FOOT },
    clusters: { x: 0, y, w: clW, h: bodyH },
    profile: { x: clW, y, w: profW, h: bodyH },
    ladder: { x: clW + profW, y, w: ladderW, h: bodyH },
    tape: { x: clW + profW + ladderW, y, w: tapeW, h: bodyH },
    rows: gridRowsFit(bodyH),
    cols: Math.max(0, Math.floor(clW / COL_W)),
  };
}

/** Строк ценовой оси под шапкой колонок: чётно, не меньше 10 (как ladder.fitRows). */
export const gridRowsFit = (bodyH: number) => {
  const n = Math.max(10, Math.floor((bodyH - COL_HEAD) / ROW_H));
  return n - (n % 2);
};

const EPS = 1e-7;
/** Номер ряда кластеров/профиля: нижняя граница, floor(price / row) — как ядро (scalp.md §4.2). */
export const rowIdx = (price: number, row: number) => Math.floor(price / row + EPS);

/** Y верхнего края строки с номером i в сетке, где center — номер ряда в середине (сверху rows/2 − 1 выше центра). */
export const rowY = (i: number, center: number, rows: number) => COL_HEAD + (center + Math.floor(rows / 2) - 1 - i) * ROW_H;

/** Номер ряда под точкой y панели (обратное к rowY); вне сетки — null. */
export function rowAt(y: number, center: number, rows: number): number | null {
  const k = Math.floor((y - COL_HEAD) / ROW_H);
  return k < 0 || k >= rows ? null : center + Math.floor(rows / 2) - 1 - k;
}

/** Какие столбцы кластеров видны: последние `cols` по времени (новые справа). */
export const visibleCols = (times: number[], cols: number) => (cols > 0 ? times.slice(-cols) : []);

/** X левого края столбца k из n видимых: прижаты к правому краю панели (новый — у профиля). */
export const colX = (k: number, n: number, width: number) => width - (n - k) * COL_W;
