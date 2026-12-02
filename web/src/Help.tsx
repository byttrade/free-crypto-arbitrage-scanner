// Справка: быстрый старт при первом запуске, интерактивный тур по панели, меню «☰» (язык, справка) и окно горячих клавиш.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { setThemeMode, useThemeMode } from "./theme";
import { useI18n, type Lang } from "./i18n";
import { CHAPTERS } from "./tour";
import { tourSpot } from "./tourSpot";
import { UpdatesMenu } from "./Updates";
import tour from "../../arbdesk/i18n/tour.json";  // тексты справки общие с desktop
import { KeysEditor, keyOf, showKey } from "./Palette";

const SEEN = "arb.tour";

const UI = tour.ui;

const HOTKEYS = tour.hotkeys as Record<Lang, [string, string][][]>;
const GROUP: Record<Lang, string[]> = tour.groups;

/** Первый запуск: тур ещё не пройден и не пропущен. */
export function tourSeen(): boolean {
  try {
    return localStorage.getItem(SEEN) === "1";
  } catch {
    return true; // хранилище недоступно — не навязываем тур на каждом открытии
  }
}

function markSeen() {
  try {
    localStorage.setItem(SEEN, "1");
  } catch {
    /* приватное окно — тур просто покажется снова */
  }
}

// Карточка тура стоит на одной из двух стоянок (tourSpot — как app.tourSpot окна): по центру внизу, а если блок шага
// заходит под неё — по центру под шапкой. Видна, только когда место вычислено: вкладка шага открыта и блок найден
// (или его точно нет). Смена шага: текст сменяется коротким проявлением, карточка и рамка плавно переезжают.
export function Tour({ tab, chapter, onTab, onClose }: { tab: string; chapter?: string; onTab: (tab: string) => void; onClose: () => void }) {
  const { lang } = useI18n();
  const steps = CHAPTERS[lang].filter((c) => !chapter || c.id === chapter).flatMap((c) => c.steps.map((s) => ({ ...s, ch: c.title })));
  const ui = UI[lang];
  const [i, setI] = useState(0);
  const [shown, setShown] = useState(-1); // шаг на карточке: сменяется, когда найдено место нового (−1 — ещё не показана)
  const [box, setBox] = useState<DOMRect | null>(null);
  const [cardH, setCardH] = useState(0);
  const [seen, setSeen] = useState(false); // карточка уже показана — дальше переезжает плавно
  const [, setWin] = useState(0);
  const start = useRef(tab);
  const card = useRef<HTMLDivElement>(null);
  const step = steps[i];
  const view = steps[Math.max(shown, 0)];

  const finish = () => {
    markSeen();
    onTab(start.current);
    onClose();
  };

  useEffect(() => {
    if (step.tab && step.tab !== tab) onTab(step.tab);
  }, [i]); // eslint-disable-line react-hooks/exhaustive-deps

  // Блок появляется после смены вкладки — ищем его несколько кадров; потом следим за его размером
  // (стакан и график дорисовываются после загрузки) и за размером окна.
  useLayoutEffect(() => {
    if (step.tab && step.tab !== tab) return; // вкладка шага ещё не открыта — ждём её, а не рисуем по старому месту
    let raf = 0;
    let tries = 0;
    const ro = new ResizeObserver(() => measure());
    let el: Element | null = null;
    const measure = () => el && setBox(el.getBoundingClientRect());
    const onResize = () => { measure(); setWin((n) => n + 1); };
    const find = () => {
      // шагу нужна выбранная строка (связка, пара) — выбираем первую, если пользователь ещё не выбрал
      if (step.prep && !document.querySelector(step.prep[1])) (document.querySelector(step.prep[0]) as HTMLElement | null)?.click();
      el = step.sel ? document.querySelector(step.sel) : null;
      if (el && el.getBoundingClientRect().width > 0) {
        el.scrollIntoView({ block: el.getBoundingClientRect().height > window.innerHeight * 0.6 ? "start" : "nearest" }); // высокий блок «nearest» не прокручивает
        measure();
        setShown(i);
        ro.observe(el);
      } else if (step.sel && tries++ < 30) {
        raf = requestAnimationFrame(find);
      } else {
        el = null;
        setBox(null);
        setShown(i);
      }
    };
    find();
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", measure, true); // плавная прокрутка к блоку и прокрутка пользователем
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", measure, true);
    };
  }, [i, tab, step.sel]);

  const W = Math.min(420, window.innerWidth - 32);
  // высота карточки — по тексту показанного шага, до отрисовки: место считается с ней
  useLayoutEffect(() => setCardH(card.current?.offsetHeight || 0), [shown, W, lang]);
  const ready = shown >= 0 && cardH > 0;
  useEffect(() => { if (ready) setSeen(true); }, [ready]);

  useEffect(() => {
    card.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") finish();
      else if (e.key === "ArrowRight") setI((n) => Math.min(n + 1, steps.length - 1));
      else if (e.key === "ArrowLeft") setI((n) => Math.max(n - 1, 0));
      else return;
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const top = (document.querySelector("header.top")?.getBoundingClientRect().bottom ?? 48) + 12;
  const bottom = (document.querySelector("footer.foot")?.getBoundingClientRect().height ?? 22) + 16;
  const spot = tourSpot(box && { x: box.left, y: box.top, w: box.width, h: box.height }, window.innerWidth, window.innerHeight, W, cardH, top, bottom);
  const pos: React.CSSProperties = { left: (window.innerWidth - W) / 2, top: spot === "top" ? top : window.innerHeight - cardH - bottom, width: W };
  const pad = 4; // как tourRing окна: рамка на 4 px шире блока
  const last = i === steps.length - 1;

  return (
    <div className="tour" role="dialog" aria-modal="true" aria-labelledby="tour-title">
      {ready && (box ? (
        <div className="tour-hole" style={{ left: box.left - pad, top: box.top - pad, width: box.width + pad * 2, height: box.height + pad * 2 }} />
      ) : (
        <div className="tour-dim" />
      ))}
      <div className={"tour-card" + (ready ? " on" : "") + (seen ? " glide" : "")} ref={card} tabIndex={-1} style={pos}>
        <div className="tour-text" key={shown}>
          <div className="tour-count">{view.ch} · {Math.max(shown, 0) + 1} {ui.of} {steps.length}</div>
          <h3 id="tour-title">{view.title}</h3>
          <p>{view.body}</p>
        </div>
        <div className="tour-nav">
          {!last && <button type="button" className="link" onClick={finish}>{ui.skip}</button>}
          <span className="grow" />
          {i > 0 && <button type="button" onClick={() => setI(i - 1)}>{ui.back}</button>}
          <button type="button" className="primary" onClick={() => (last ? finish() : setI(i + 1))}>{last ? ui.done : ui.next}</button>
        </div>
      </div>
    </div>
  );
}

// клавиши справки, которые настраиваются (Palette.tsx): показываем текущую, отключённая — «—»
const TRADE = new Set(["B", "S", "X", "H", "C"]);
function keyText(k: string) {
  const id = k.replace(/^Shift \+ /, "");
  if (TRADE.has(id)) return showKey(keyOf(`trade:${id}`)) || "—";
  // ⌘1…⌘0 окна: в браузере эти сочетания заняты вкладками, у веба — Alt+1…Alt+0 (tabIds.ts)
  return k.startsWith("⌘1") ? `${showKey("Alt+1")}…${showKey("Alt+0")}` : k;
}

function Hotkeys({ onClose, onEdit }: { onClose: () => void; onEdit: () => void }) {
  const { lang, t } = useI18n();
  const ui = UI[lang];
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="tour" role="dialog" aria-modal="true" aria-labelledby="keys-title" onClick={onClose}>
      <div className="tour-dim" />
      <div className="tour-card keys-card" onClick={(e) => e.stopPropagation()}>
        <h3 id="keys-title">{ui.keys}</h3>
        {HOTKEYS[lang].map((rows, g) => (
          <div key={g} className="keys-group">
            <div className="muted">{GROUP[lang][g]}</div>
            {rows.map(([k, what]) => (
              <div key={k} className="keys-row"><kbd>{keyText(k)}</kbd><span>{what}</span></div>
            ))}
          </div>
        ))}
        <p className="muted">{lang === "ru" ? "Буквы работают в любой раскладке." : "Letter keys work in any keyboard layout."}</p>
        <div className="tour-nav"><button type="button" className="link" onClick={onEdit}>{t("cmdKeys")}</button><span className="grow" /><button type="button" className="primary" onClick={onClose}>{ui.close}</button></div>
      </div>
    </div>
  );
}

/** Р3: меню «☰» — тема, язык, тур (целиком, быстрый старт, по главам) и горячие клавиши. */
export function HelpMenu({ onTour, onQuick, sound, onSound }: { onTour: (chapter?: string) => void; onQuick: () => void; sound: boolean; onSound: (on: boolean) => void }) {
  const { lang, setLang, t } = useI18n();
  const theme = useThemeMode();
  const ui = UI[lang];
  const [open, setOpen] = useState(false);
  const [keys, setKeys] = useState(false);
  const [edit, setEdit] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", off);
    return () => document.removeEventListener("mousedown", off);
  }, [open]);
  const go = (f: () => void) => () => { setOpen(false); f(); };
  return (
    <div className="wallet" ref={ref} data-tour="help">
      <button type="button" className={`chip help-btn ${open ? "on" : ""}`} data-tip={t("menuTip")} aria-label={t("menuTitle")} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        ☰
      </button>
      {open && (
        <div className="wallet-drop help-drop">
          <div className="help-title"><b>{t("menuTitle")}</b><button type="button" className="ghost" aria-label="×" onClick={() => setOpen(false)}>×</button></div>
          <div className="lang">
            {([["light", "☀ " + t("themeLight")], ["dark", "☾ " + t("themeDark")], ["system", t("themeAuto")]] as const).map(([id, name]) => (
              <button key={id} type="button" className={theme === id ? "on" : ""} onClick={() => setThemeMode(id)}>{name}</button>
            ))}
          </div>
          <div className="lang">
            {([["ru", "Русский"], ["en", "English"]] as const).map(([id, name]) => (
              <button key={id} type="button" className={lang === id ? "on" : ""} onClick={() => setLang(id)}>{name}</button>
            ))}
          </div>
          <hr />
          <button type="button" className="ghost strong" onClick={go(() => onTour())}>▶ {ui.tour}</button>
          <button type="button" className="ghost" onClick={go(onQuick)}>✓ {ui.quick}</button>
          <button type="button" className="ghost strong" onClick={go(() => setKeys(true))}>⌨ {ui.keys}</button>
          {/* звук исполнения: у окна — пункт меню трея (traySound), в меню — после «Горячих клавиш», как в окне */}
          <label className="help-check"><input type="checkbox" checked={sound} onChange={(e) => onSound(e.target.checked)} /> {t("traySound")}</label>
          <UpdatesMenu />
          <span className="muted help-sub">{ui.chapters}</span>
          {CHAPTERS[lang].map((c) => (
            <button key={c.id} type="button" className="ghost" onClick={go(() => onTour(c.id))}>{c.title}</button>
          ))}
        </div>
      )}
      {keys && <Hotkeys onClose={() => setKeys(false)} onEdit={() => { setKeys(false); setEdit(true); }} />}
      {edit && <KeysEditor onClose={() => setEdit(false)} />}
    </div>
  );
}

/** UX-23: первый запуск — три шага с галочками (ключ, связка, стакан) вместо полного тура. */
export function QuickStart({ tab, done, onKeys, onTab, onTour, onClose }: {
  tab: string;
  done: [key: boolean, pair: boolean];
  onKeys: () => void;
  onTab: (tab: string) => void;
  onTour: () => void;
  onClose: () => void;
}) {
  const { lang, t } = useI18n();
  const ui = UI[lang];
  const [chartSeen, setChartSeen] = useState(tab === "chart");
  useEffect(() => { if (tab === "chart") setChartSeen(true); }, [tab]);
  const ok = [...done, chartSeen];
  const all = ok.every(Boolean);
  const close = () => { markSeen(); onClose(); };
  const steps: [string, string, () => void][] = [
    [t("qs1"), t("qs1Btn"), onKeys],
    [t("qs2"), t("qs2Btn"), () => onTab("cross")],
    [t("qs3"), t("qs3Btn"), () => onTab("chart")],
  ];
  return (
    <div className="quick" role="dialog" aria-labelledby="qs-title">
      <h3 id="qs-title">{ui.quick}</h3>
      {steps.map(([text, btn, act], i) => (
        <div key={i} className={`qs-step${ok[i] ? " ok" : ""}`}>
          <i>{ok[i] ? "✓" : i + 1}</i>
          <span>{text}</span>
          {!ok[i] && <button type="button" className="mini" onClick={act}>{btn}</button>}
        </div>
      ))}
      <div className="qs-foot">
        <button type="button" className="link" onClick={() => { markSeen(); onTour(); }}>{t("qsTour")}</button>
        <button type="button" className={all ? "primary" : "ghost"} onClick={close}>{all ? ui.done : ui.close}</button>
      </div>
    </div>
  );
}
