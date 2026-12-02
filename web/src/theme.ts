import { useSyncExternalStore } from "react";

// Тема как в окне (Theme.qml): system | light | dark; на <html> — итоговая data-theme="light|dark".
export type ThemeMode = "system" | "light" | "dark";

const KEY = "arb.theme";
const light = window.matchMedia("(prefers-color-scheme: light)");

// Окно программы открывает лабораторию с ?theme=light|dark — тема окна важнее темы ОС и сохранённой.
const fixed = new URLSearchParams(location.search).get("theme");

export function themeMode(): ThemeMode {
  if (fixed === "light" || fixed === "dark") return fixed;
  try {
    const v = localStorage.getItem(KEY);
    if (v === "light" || v === "dark") return v;
  } catch { /* приватное окно — системная */ }
  return "system";
}

function apply() {
  const mode = themeMode();
  const dark = mode === "dark" || (mode === "system" && !light.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  window.dispatchEvent(new Event("arb-theme"));
}

export function setThemeMode(mode: ThemeMode) {
  try {
    if (mode === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, mode);
  } catch { /* не запомнится — тема всё равно сменится */ }
  apply();
}

apply();
light.addEventListener("change", apply);

const subscribe = (cb: () => void) => {
  window.addEventListener("arb-theme", cb);
  return () => window.removeEventListener("arb-theme", cb);
};

/** Итоговая тема ("light" | "dark") — для графиков, которым нужны цвета, а не CSS. */
export const useTheme = () => useSyncExternalStore(subscribe, () => document.documentElement.dataset.theme || "dark");
/** Выбор пользователя (Система/Светлая/Тёмная) — для меню. */
export const useThemeMode = () => useSyncExternalStore(subscribe, themeMode);

/** Цвет из CSS-переменной текущей темы (styles.css). */
export const cssVar = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** Цвета сторон текущей темы (светлая — темнее, как Theme.qml); a — прозрачность для объёмов/гистограмм. */
export const sideColor = (up: boolean, a = 1) => withAlpha(cssVar(up ? "--bid" : "--ask"), a);

function rgbOf(c: string): [number, number, number] | null {
  const h = c.trim().match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i)?.[1];
  if (h) {
    const f = h.length === 3 ? h.split("").map((x) => x + x).join("") : h;
    return [0, 2, 4].map((i) => parseInt(f.slice(i, i + 2), 16)) as [number, number, number];
  }
  const m = c.match(/rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/i);
  return m ? [+m[1], +m[2], +m[3]] : null;
}

function withAlpha(c: string, a: number) {
  const v = rgbOf(c);
  return a >= 1 || !v ? c : `rgba(${v.join(",")},${a})`;
}

const lum = ([r, g, b]: number[]) => {
  const ch = (x: number) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; };
  return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b);
};

/** Цвет пользователя (рисунок, индикатор) только для отрисовки: почти сливается с фоном графика (#e2e8f0 на светлом) —
 *  смешиваем с цветом текста темы; сохранённый цвет не меняется. */
export function ink(c: string, bg = cssVar("--surface")) {
  const a = rgbOf(c), b = rgbOf(bg), t = rgbOf(cssVar("--text"));
  if (!a || !b || !t) return c;
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  if ((hi + 0.05) / (lo + 0.05) >= 1.6) return c;
  return `rgb(${a.map((x, i) => Math.round(x * 0.4 + t[i] * 0.6)).join(",")})`;
}
