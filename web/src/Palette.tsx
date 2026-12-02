import { useEffect, useRef, useState } from "react";
import { useI18n } from "./i18n";
import type { MarketKind, VenueId } from "./types";
import type { ChartTarget } from "./Scalp";
import { watchItems } from "./MarketWatch";
import "./watch.css";

// Горячие клавиши и палитра команд.
// Команда — id, подпись и клавиша по умолчанию; свою клавишу хранит localStorage, пустая — отключена.
// Команда без run выполняется в своём компоненте (B/S/X/H в Scalp, C в App) через hit(e, id).
export type Command = { id: string; title: string; key: string; run?: () => void; global?: boolean };

const STORE = "arb.keys";
const registry = new Map<string, Command>();
let over: Record<string, string> = (() => {
  try {
    return JSON.parse(localStorage.getItem(STORE) || "{}");
  } catch {
    return {};
  }
})();

function save() {
  try {
    localStorage.setItem(STORE, JSON.stringify(over));
  } catch {
    /* без хранилища — до перезагрузки */
  }
}

const MAC = /Mac|iPhone|iPad/.test(navigator.platform);

/** Сочетание из события: «Ctrl+Shift+M»; Ctrl — это и Cmd на Mac. Буквы и цифры — по физической клавише (любая раскладка). */
export function eventKey(e: KeyboardEvent | React.KeyboardEvent): string {
  if (["Shift", "Control", "Alt", "Meta"].includes(e.key)) return "";
  const c = e.code;
  const k = c.startsWith("Key") ? c.slice(3) : c.startsWith("Digit") ? c.slice(5) : e.key.length === 1 ? e.key.toUpperCase() : e.key;
  return [e.ctrlKey || e.metaKey ? "Ctrl" : "", e.altKey ? "Alt" : "", e.shiftKey ? "Shift" : "", k].filter(Boolean).join("+");
}

export function keyOf(id: string): string {
  return over[id] ?? registry.get(id)?.key ?? "";
}

/** Нажата клавиша команды id (для обработчиков в своих компонентах). */
export function hit(e: KeyboardEvent, id: string): boolean {
  const k = keyOf(id);
  return !!k && k === eventKey(e);
}

/** Подпись клавиши: на Mac — ⌘ ⌥ ⇧. */
export function showKey(k: string): string {
  return MAC ? k.replace("Ctrl+", "⌘").replace("Alt+", "⌥").replace("Shift+", "⇧") : k;
}

const inField = (t: EventTarget | null) => t instanceof Element && !!t.closest("input, textarea, select, [contenteditable]");

/** Монета на график: первый рынок base/kind из /api/coin, по возможности на бирже venue (как findCoin в Scalp). */
export function openCoin(base: string, kind: MarketKind, venue: string, onPick: (t: ChartTarget) => void) {
  const b = base.trim().toUpperCase();
  if (!b) return;
  fetch(`/api/coin?${new URLSearchParams({ base: b, kind })}`)
    .then((r) => r.json())
    .then((d) => {
      const rows = (d.rows || []) as { venue: VenueId; symbol: string }[];
      const r = rows.find((x) => x.venue === venue) || rows[0];
      if (r) onPick({ venue: r.venue, symbol: r.symbol, kind, base: b });
    })
    .catch(() => {});
}

/** Открыть палитру (лупа свёрнутого поиска в шапке, как в окне). */
export const openPalette = () => registry.get("palette")?.run?.();

/** Регистрирует команды и слушает их клавиши. Команды без run только регистрируются. */
export function useHotkeys(commands: Command[]) {
  commands.forEach((c) => registry.set(c.id, c));
  const ref = useRef(commands);
  ref.current = commands;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = eventKey(e);
      if (!k || e.repeat) return;
      const c = ref.current.find((x) => x.run && keyOf(x.id) === k);
      if (!c || (!c.global && inField(e.target))) return;
      e.preventDefault();
      c.run!();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}

/** Редактор клавиш: щелчок по полю и сочетание; Backspace — отключить. */
export function KeysEditor({ onClose }: { onClose: () => void }) {
  const { t } = useI18n();
  const [, redraw] = useState(0);
  const [err, setErr] = useState("");
  const set = (id: string, k: string) => {
    const other = k && [...registry.values()].find((c) => c.id !== id && keyOf(c.id) === k);
    if (other) return setErr(t("cmdBusy", { cmd: other.title }));
    over = { ...over, [id]: k };
    save();
    setErr("");
    redraw((n) => n + 1);
  };
  const reset = () => {
    over = {};
    save();
    setErr("");
    redraw((n) => n + 1);
  };
  return (
    <div className="tour" role="dialog" aria-modal="true" aria-labelledby="hk-title" onClick={onClose}>
      <div className="tour-dim" />
      <div className="tour-card keys-card hk-card" onClick={(e) => e.stopPropagation()}>
        <h3 id="hk-title">{t("cmdKeys")}</h3>
        <p className="muted">{t("cmdKeysNote")}</p>
        {[...registry.values()].map((c) => (
          <label key={c.id} className="hk-row">
            <span>{c.title}</span>
            <input
              readOnly
              value={showKey(keyOf(c.id)) || "—"}
              onKeyDown={(e) => {
                if (e.key === "Tab") return;
                e.preventDefault();
                e.stopPropagation();
                if (e.key === "Escape") return (e.target as HTMLInputElement).blur();
                if (e.key === "Backspace" || e.key === "Delete") return set(c.id, "");
                const k = eventKey(e);
                if (k) set(c.id, k);
              }}
            />
          </label>
        ))}
        {err && <p className="neg">{err}</p>}
        <div className="tour-nav">
          <button type="button" className="link" onClick={reset}>{t("cmdReset")}</button>
          <span className="grow" />
          <button type="button" className="primary" onClick={onClose}>OK</button>
        </div>
      </div>
    </div>
  );
}

type Item = { id: string; title: string; key: string; run: () => void };

/**
 * Палитра команд (Ctrl/Cmd+K, клавиша настраивается): монета → на график, команды по словам; ↑ ↓ Enter, Esc.
 * commands — действия App; onPick и venue — открыть монету на графике (предпочтительно на текущей бирже).
 */
export function Palette({ commands, onPick, venue }: { commands: Command[]; onPick: (t: ChartTarget) => void; venue: string }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [editor, setEditor] = useState(false);
  const [q, setQ] = useState("");
  const [cur, setCur] = useState(0);
  useHotkeys([{ id: "palette", title: t("cmdPalette"), key: "Ctrl+K", global: true, run: () => (setQ(""), setCur(0), setOpen((v) => !v)) }, ...commands]);

  const text = q.trim().toLowerCase();
  const found: Item[] = [];
  const coin = text.toUpperCase().replace("/", "").replace("USDT", "");
  if (coin && /^[A-Z0-9]{1,12}$/.test(coin)) {
    for (const kind of ["perp", "spot"] as const) {
      found.push({ id: `coin:${kind}`, title: t("cmdOpenCoin", { coin, kind }), key: "", run: () => openCoin(coin, kind, venue, onPick) });
    }
  }
  if (text) {
    for (const it of watchItems()) {
      if (it.base.toLowerCase().includes(text)) {
        found.push({ id: `sym:${it.venue}|${it.kind}|${it.symbol}`, title: `${it.base} ${it.kind} · ${it.venue}`, key: "", run: () => onPick(it) });
      }
    }
  }
  const words = text.split(/\s+/).filter(Boolean);
  for (const c of commands) {
    if (c.run && words.every((w) => c.title.toLowerCase().includes(w) || c.id.includes(w))) {
      found.push({ id: c.id, title: c.title, key: keyOf(c.id), run: c.run });
    }
  }
  if (!text) found.push({ id: "keys", title: t("cmdKeys"), key: "", run: () => setEditor(true) });
  const list = found.slice(0, 30);

  const go = (i: number) => {
    const it = list[i];
    if (!it) return;
    setOpen(false);
    it.run();
  };

  return (
    <>
      {open && (
        <div className="tour" role="dialog" aria-modal="true" aria-label={t("cmdPalette")} onClick={() => setOpen(false)}>
          <div className="tour-dim" />
          <div className="pal" onClick={(e) => e.stopPropagation()}>
            <input
              autoFocus
              value={q}
              placeholder={t("cmdHint")}
              onChange={(e) => (setQ(e.target.value), setCur(0))}
              onKeyDown={(e) => {
                if (e.key === "ArrowDown") setCur((n) => Math.min(n + 1, list.length - 1));
                else if (e.key === "ArrowUp") setCur((n) => Math.max(n - 1, 0));
                else if (e.key === "Enter") go(cur);
                else if (e.key === "Escape") setOpen(false);
                else return;
                e.preventDefault();
                e.stopPropagation();
              }}
            />
            <div className="pal-list">
              {list.map((it, i) => (
                <button
                  key={it.id}
                  type="button"
                  className={`pal-row ${i === cur ? "on" : ""}`}
                  ref={(el) => { if (i === cur) el?.scrollIntoView({ block: "nearest" }); }}
                  onMouseEnter={() => setCur(i)}
                  onClick={() => go(i)}
                >
                  <span>{it.title}</span>
                  <kbd>{showKey(it.key)}</kbd>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
      {editor && <KeysEditor onClose={() => setEditor(false)} />}
    </>
  );
}
