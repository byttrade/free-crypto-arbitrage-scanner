// Тексты тура по панели: главы по вкладкам, в каждой — шаги с подсвечиваемым блоком.
import tour from "../../arbdesk/i18n/tour.json";
import type { Lang } from "./i18n";

export type Step = {
  tab?: string; // вкладка, на которую тур переключает перед шагом
  sel?: string; // блок для подсветки; нет на экране — карточка по центру
  prep?: [click: string, unless: string]; // кликнуть первое (выбрать строку), если второго ещё нет
  title: string;
  body: string;
};
export type Chapter = { id: string; title: string; steps: Step[] };

// Шаги, написанные под окно программы (UX-23: главы «Торговля», «Портфель и Паника», «Роботы»): вкладки те же (tabIds.ts),
// а блоки у веба называются по-своему. Нет алиаса и блока на экране — карточка по центру.
const TAB: Record<string, string> = {};
const SEL: Record<string, string> = {
  ".book-tape": ".ladder-mini",
  ".trade-book": ".ladder-mini",
  ".trade-form": ".t-form",
  ".trade-bottom": ".t-bottom",
  ".pos-card": ".mine", // «Мои» под стаканом «Графиков»
  ".pf-exposure": ".pw",
  ".pf-risk": ".rk",
  ".bot-mode": ".bots-col .seg",
  ".bot-start": ".bots-col .save",
  ".lang": "[data-tour=help]", // Р3: язык — в меню «☰»
};

// V-08: графиков ног, стаканов и списка ордеров в панели связки больше нет (как в окне) — их шаги пропускаем,
// как WEB_ONLY в strings.py.
const GONE = new Set([".minis-wrap", ".books", ".blotter", ".split-x"]);

// Тексты общие с desktop-программой: правьте arbdesk/i18n/tour.json.
export const CHAPTERS = Object.fromEntries(
  Object.entries(tour.chapters as Record<Lang, Chapter[]>).map(([lang, chapters]) => [lang, chapters.map((c) => ({
    ...c,
    steps: c.steps.filter((s) => !GONE.has(s.sel || "")).map((s) => ({ ...s, tab: s.tab && (TAB[s.tab] ?? s.tab), sel: s.sel && (SEL[s.sel] ?? s.sel) })),
  }))]),
) as Record<Lang, Chapter[]>;
