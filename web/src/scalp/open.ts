// Открыть форму «Скальпинг» своим окном браузера (scalp.md, PLAN §5): /scalp?venue&symbol&kind[&key].
// Всплывающее окно заблокировано — открываем вкладкой; и она не открылась — false (показать ссылку).
export type ScalpTarget = { venue: string; symbol: string; kind?: string; keyId?: string };

export const scalpUrl = (t: ScalpTarget) => {
  const q = new URLSearchParams({ venue: t.venue, symbol: t.symbol, kind: t.kind || "perp" });
  if (t.keyId) q.set("key", t.keyId);
  return `/scalp?${q}`;
};

/** "window" — своё окно, "tab" — окно заблокировано, открыта вкладка, null — заблокировано всё. */
export function openScalp(t: ScalpTarget, w = 1240, h = 640): "window" | "tab" | null {
  const url = scalpUrl(t);
  const name = `scalp-${t.venue}-${t.symbol}`.replace(/[^\w-]/g, "_"); // та же монета — то же окно, не второе
  const win = window.open(url, name, `popup,width=${w},height=${h}`);
  if (win) return "window";
  return window.open(url, "_blank") ? "tab" : null;
}

/** Параметры формы из адреса страницы. */
export function scalpParams(search = location.search): ScalpTarget | null {
  const q = new URLSearchParams(search);
  const venue = q.get("venue"), symbol = q.get("symbol");
  if (!venue || !symbol) return null;
  return { venue, symbol, kind: q.get("kind") === "spot" ? "spot" : "perp", keyId: q.get("key") || undefined };
}
