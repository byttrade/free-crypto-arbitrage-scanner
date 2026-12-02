import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import enJson from "../../arbdesk/i18n/en.json";
import ruJson from "../../arbdesk/i18n/ru.json";
import srvJson from "../../arbdesk/i18n/srv.json";

export type Lang = "en" | "ru";

// Словарь общий с desktop-программой: правьте arbdesk/i18n/{en,ru}.json, а не этот файл.
const en = enJson;
const ru: typeof en = ruJson;

const dict = { en, ru };

export type Msg = keyof typeof en;

// Язык для форматтеров чисел вне React (price(), суммы): меняется синхронно с setLang, до перерисовки.
// Язык первого запуска — как у окна (__main__.default_lang): выбранный раньше, иначе браузер en — en, иначе ru (V-14).
const firstLang = (): Lang => {
  const saved = localStorage.getItem("lang");
  return saved === "ru" || saved === "en" ? saved : (navigator.language || "").toLowerCase().startsWith("en") ? "en" : "ru";
};
let numLang: Lang = firstLang();
/** Разделитель тысяч как в окне: узкий пробел в RU, запятая в EN. На вход — число, отформатированное en-US.
 *  Только для показа: в поля ввода такие строки не класть (parseFloat их не разберёт). */
export const grp = (s: string) => (numLang === "ru" ? s.replace(/,/g, "\u202f") : s);
/** Число с d знаками и разделителем тысяч по языку (для показа). */
export const fix = (n: number, d = 2) => grp(n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }));
/** $12 345 — суммы (как fmt.usd окна); нет цены — «—». */
export const usd = (n: number | null | undefined) =>
  n == null ? "—" : (n < 0 ? "−" : "") + "$" + fix(Math.abs(n), Math.abs(n) >= 100 ? 0 : 2);
/** Количество монет (как fmt.amount окна): без экспоненты, 6 значащих, от 1000 — с разделителем. */
export const amount = (x: number) => {
  if (x && Math.abs(x) < 0.001) return x.toFixed(10).replace(/\.?0+$/, "");
  if (Math.abs(x) >= 1000) return fix(x);
  return String(Number(x.toPrecision(6)));
};

const Ctx = createContext<{ lang: Lang; setLang: (lang: Lang) => void } | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(firstLang);
  const setLang = (next: Lang) => {
    localStorage.setItem("lang", next);
    numLang = next;
    setLangState(next);
  };
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  return <Ctx.Provider value={{ lang, setLang }}>{children}</Ctx.Provider>;
}

export function useI18n() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("i18n");
  const t = (key: Msg, vars?: Record<string, string | number>) => {
    const text = dict[ctx.lang][key];
    if (!vars) return text;
    return text.replace(/\{(\w+)\}/g, (_, name) => String(vars[name] ?? ""));
  };
  return { lang: ctx.lang, setLang: ctx.setLang, t };
}

// Ответы сервера приходят по-русски (так их пишут журнал и логи); в английском интерфейсе переводим по фразам.
const SRV = srvJson as [string, string][];

export function srvText(text: string, lang: Lang) {
  if (lang === "ru") return text;
  // как srv_text в окне: ошибки модели правил «код: текст ru» — по коду (lang.E*)
  const d = dict[lang] as Record<string, string>;
  text = text.replace(/\b([EWI]\d{3}): ([^;]+)/g, (_, code: string, ru: string) => {
    const tpl = d["lang." + code];
    return `${code}: ${tpl && !tpl.includes("{") ? tpl : ru}`; // шаблон с {0} ядро уже заполнило по-русски
  });
  return SRV.reduce((s, [ru, en]) => s.split(ru).join(en), text);
}
