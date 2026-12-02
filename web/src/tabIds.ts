// Вкладки веба — как окно: 10 штук, группы Р2; ⌘1…⌘0 окна у веба — Alt+1…Alt+0.
export const TAB_IDS = ["cross", "pairs", "funding", "alerts", "chart", "trade", "journal", "portfolio", "diary", "bots", "screen", "fundarb"] as const;
export type Tab = (typeof TAB_IDS)[number];
export const TAB_SEP = new Set<Tab>(["chart", "diary"]); // черта перед пунктом
export const tabKey = (i: number) => (i < 10 ? `Alt+${(i + 1) % 10}` : ""); // 11-я — без клавиши
// M7: ядро опрашивает биржи часто, пока «Спреды» или «Фандинг» видны хоть в одном окне или вкладке браузера.
export const scanMsg = (tab: string, visibility: string) =>
  ({ type: "visible", scan: visibility === "visible" && (tab === "cross" || tab === "funding") });
// F-08: частый опрос алертов (раз в 3 с) ядру нужен, только пока хоть у одной вкладки включены уведомления (или Telegram).
export const notifyMsg = (on: boolean) => ({ type: "notify", on });
