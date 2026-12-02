// Клавиши формы «Скальпинг» (scalp.md §7.2): запись как QKeySequence.toString() окна, Meta (Cmd) = Ctrl.
// По физической клавише (e.code) — работает и в русской раскладке. Чистые функции — tests/scalp.check.ts.

type KeyLike = { code: string; key: string; ctrlKey: boolean; metaKey: boolean; altKey: boolean; shiftKey: boolean };

const NAMED: Record<string, string> = {
  Space: "Space", ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right", Tab: "Tab", Enter: "Return",
  NumpadEnter: "Enter", Escape: "Esc", Backspace: "Backspace", Delete: "Del", Insert: "Ins", Home: "Home", End: "End",
  PageUp: "PgUp", PageDown: "PgDown", Equal: "=", Minus: "-", BracketLeft: "[", BracketRight: "]", Semicolon: ";", Quote: "'",
  Comma: ",", Period: ".", Slash: "/", Backslash: "\\", Backquote: "`", NumpadAdd: "+", NumpadSubtract: "-",
};

/** Клавиша события в записи ядра ("Shift+X", "Ctrl+1"); одиночный модификатор — null. */
export function keyName(e: KeyLike): string | null {
  let k: string | undefined;
  const c = e.code;
  if (/^Key[A-Z]$/.test(c)) k = c.slice(3);
  else if (/^Digit\d$/.test(c)) k = c.slice(5);
  else if (/^Numpad\d$/.test(c)) k = c.slice(6);
  else if (/^F([1-9]|1[0-2])$/.test(c)) k = c;
  else if (NAMED[c]) k = NAMED[c];
  else if (e.key.length === 1 && e.key !== " ") k = e.key.toUpperCase();
  if (!k) return null;
  const mods = [e.ctrlKey || e.metaKey ? "Ctrl" : "", e.altKey ? "Alt" : "", e.shiftKey ? "Shift" : ""].filter(Boolean);
  return [...mods, k].join("+");
}

/** Команда формы по клавише (keys из scalp.settings); нет — null. */
export function cmdOf(keys: Record<string, string>, name: string | null): string | null {
  if (!name) return null;
  for (const [cmd, k] of Object.entries(keys)) if (k && k === name) return cmd;
  return null;
}

/** Зарезервированы за программой (§7.2): в форме не назначаются и не перехватываются. */
export const RESERVED = new Set(["Ctrl+K", "Ctrl+W", "Ctrl+Q"]);

/** Порядок команд в настройках (как DEFAULTS ядра arbdesk/flow/cfg.py). */
export const CMDS = ["buyMarket", "sellMarket", "buyLimit", "sellLimit", "closePos", "closeHalf", "cancelAll", "cancelBuys", "cancelSells",
  "reverse", "vol1", "vol2", "vol3", "vol4", "vol5", "center", "rowsUp", "rowsDown", "moveUp", "moveDown"] as const;
export const SOUNDS = ["fill", "placed", "bigTrade", "densEaten", "densPulled", "alert"] as const;
export type SoundId = (typeof SOUNDS)[number];
export type Sound = { on: boolean; vol: number; hz: number; ms: number };
export type ScalpSettings = { ver: number; keys: Record<string, string>; volumes: number[]; sounds: Record<string, Sound>;
  dens: { mult: number; minAgeMs: number; auto: boolean }; coins: Record<string, { minUsdt?: number; bigUsdt?: number }> };

/** Не чаще одного звука вида в 150 мс (§7.3): true — играть. */
export function soundGate(last: Map<string, number>, id: string, now: number, gap = 150): boolean {
  if (now - (last.get(id) ?? -Infinity) < gap) return false;
  last.set(id, now);
  return true;
}

/** Кнопка мыши по уровню стакана, как BookTape.qml окна: правая — меню уровня (Shift — снять свои на стороне),
 *  средняя или Ctrl/⌘ — снять свои на уровне, левая — дальше по rungAct (свой ордер — снять, иначе лимитка). */
export function ladderMouse(button: number, e: { ctrl: boolean; shift: boolean }): "menu" | "cancelSide" | "cancel" | "click" {
  if (button === 2) return e.shift ? "cancelSide" : "menu";
  if (button === 1 || e.ctrl) return "cancel";
  return "click";
}
