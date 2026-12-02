// Строки формы «Скальпинг» (веб). Своим словарём, как Auth.tsx: общий arbdesk/i18n/*.json правит интегратор —
// перенос туда с префиксом sc* описан в отчёте SC-WEB («Для INT»).
import { useI18n } from "../i18n";

const en = {
  title: "Scalping", key: "Key", noKey: "no open key on this exchange", pickKey: "choose a key", tf: "TF", rowTicks: "Row",
  prof: "Profile", minUsdt: "≥ USDT", merge: "Merge", sideAll: "All", sideBuy: "Buys", sideSell: "Sells", big: "Big ≥",
  vol: "Volume", pos: "Position", noPos: "no position", settings: "Keys & sounds", close: "Close", save: "Save",
  price: "Price", size: "Size", time: "Time", qty: "Qty", delta: "Δ", poc: "POC",
  speed: "USDT/s", buys: "buys", tps: "trades/s", partial: "partial history",
  stale: "no data", no_key: "demo key not connected", limit: "too many scalping forms", bad: "bad parameter", no_market: "no such market",
  resync: "resync", wsDown: "no connection to ArbDesk", two: "both sides open — close from the position list",
  clickHint: "Click — limit order, own order, Ctrl/⌘+click or middle click — cancel, right click — level menu (Shift — cancel side), wheel — scroll",
  pressKey: "press a key…", clear: "clear", busy: "Key {key} is already used by “{with}”", reserved: "Key {key} is reserved by ArbDesk",
  badKey: "Not a key: {key}", vols: "Working volumes, USDT (5)", sounds: "Sounds", testSound: "test", densRule: "Density: ×{mult} median, ≥ {age} s, ≥ {usd}",
  muted: "sound is off in the main window", reverseNo: "Reverse — only one-way perp with a known position mode", oneClick: "1 click",
  oneClickAsk: "Place orders from the ladder and keys without confirmation?",
  c_buyMarket: "Buy market", c_sellMarket: "Sell market", c_buyLimit: "Buy limit at best bid", c_sellLimit: "Sell limit at best ask",
  c_closePos: "Close position", c_closeHalf: "Close half", c_cancelAll: "Cancel all (coin)", c_cancelBuys: "Cancel buys",
  c_cancelSells: "Cancel sells", c_reverse: "Reverse position", c_vol1: "Volume 1", c_vol2: "Volume 2", c_vol3: "Volume 3",
  c_vol4: "Volume 4", c_vol5: "Volume 5", c_center: "Center ladder", c_rowsUp: "Scroll up", c_rowsDown: "Scroll down",
  c_moveUp: "Move order up a tick", c_moveDown: "Move order down a tick",
  s_fill: "Fill", s_placed: "Own order placed", s_bigTrade: "Big trade", s_densEaten: "Density eaten", s_densPulled: "Density pulled", s_alert: "Alert",
  popupBlocked: "Pop-up blocked — opened in a tab",
  popupLink: "Windows and tabs are blocked — open the form by this link",
};
type Key = keyof typeof en;
const ru: Record<Key, string> = {
  title: "Скальпинг", key: "Ключ", noKey: "нет открытого ключа на этой бирже", pickKey: "выберите ключ", tf: "ТФ", rowTicks: "Ряд",
  prof: "Профиль", minUsdt: "≥ USDT", merge: "Склейка", sideAll: "Все", sideBuy: "Покупки", sideSell: "Продажи", big: "Крупная ≥",
  vol: "Объём", pos: "Позиция", noPos: "нет позиции", settings: "Клавиши и звуки", close: "Закрыть", save: "Сохранить",
  price: "Цена", size: "Объём", time: "Время", qty: "Кол-во", delta: "Δ", poc: "POC",
  speed: "USDT/с", buys: "покупок", tps: "сделок/с", partial: "неполная история",
  stale: "нет данных", no_key: "demo-ключ не подключён", limit: "слишком много форм «Скальпинг»", bad: "неверный параметр", no_market: "нет такого рынка",
  resync: "пересинхронизация", wsDown: "нет связи с ArbDesk", two: "открыты обе стороны — закрывайте из списка позиций",
  clickHint: "Клик — лимитка; свой ордер, Ctrl/⌘+клик или средняя кнопка — снять; правый клик — меню уровня (Shift — снять сторону); колесо — прокрутка",
  pressKey: "нажмите клавишу…", clear: "очистить", busy: "Клавиша {key} уже у команды «{with}»", reserved: "Клавиша {key} занята программой",
  badKey: "Не клавиша: {key}", vols: "Рабочие объёмы, USDT (5)", sounds: "Звуки", testSound: "проба", densRule: "Плотность: ×{mult} медианы, ≥ {age} с, ≥ {usd}",
  muted: "звук выключен в главном окне", reverseNo: "Переворот — только one-way фьючерс с известным режимом позиции", oneClick: "1 клик",
  oneClickAsk: "Ставить ордера из стакана и клавишами без подтверждения?",
  c_buyMarket: "Купить по рынку", c_sellMarket: "Продать по рынку", c_buyLimit: "Лимитка на покупку по лучшему биду",
  c_sellLimit: "Лимитка на продажу по лучшему аску", c_closePos: "Закрыть позицию", c_closeHalf: "Закрыть половину",
  c_cancelAll: "Снять все (монета)", c_cancelBuys: "Снять покупки", c_cancelSells: "Снять продажи", c_reverse: "Перевернуть позицию",
  c_vol1: "Объём 1", c_vol2: "Объём 2", c_vol3: "Объём 3", c_vol4: "Объём 4", c_vol5: "Объём 5", c_center: "Центр стакана",
  c_rowsUp: "Прокрутка вверх", c_rowsDown: "Прокрутка вниз", c_moveUp: "Ордер на тик выше", c_moveDown: "Ордер на тик ниже",
  s_fill: "Исполнение", s_placed: "Свой ордер встал", s_bigTrade: "Крупная сделка", s_densEaten: "Съели плотность",
  s_densPulled: "Сняли плотность", s_alert: "Алерт",
  popupBlocked: "Всплывающее окно заблокировано — открыто во вкладке",
  popupLink: "Окна и вкладки заблокированы — откройте форму по этой ссылке",
};

export type ScText = (k: Key, vars?: Record<string, string | number>) => string;

export function useSc(): { lang: string; tx: ScText } {
  const { lang } = useI18n();
  const d = lang === "ru" ? ru : en;
  const tx: ScText = (k, vars) => (vars ? d[k].replace(/\{(\w+)\}/g, (_, n) => String(vars[n] ?? "")) : d[k]);
  return { lang, tx };
}
