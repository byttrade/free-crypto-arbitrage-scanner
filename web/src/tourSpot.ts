// Стоянка карточки тура — то же, что tour_spot в strings.py (сверяет tests/test_tour_spot.py):
// "bottom" — по центру внизу окна (основная), "top" — по центру под шапкой (запасная), если блок шага с запасом
// заходит под основную. Блок заходит под обе (таблица во весь экран) — остаёмся на основной.
export type Box = { x: number; y: number; w: number; h: number };
export const TOUR_GAP = 16;

export function tourSpot(t: Box | null, winW: number, winH: number, cardW: number, cardH: number, top: number, bottom: number): "top" | "bottom" {
  if (!t || t.w <= 0 || t.h <= 0) return "bottom";
  const x = (winW - cardW) / 2;
  const g = TOUR_GAP;
  const hits = (y: number) => t.x - g < x + cardW && x < t.x + t.w + g && t.y - g < y + cardH && y < t.y + t.h + g;
  return hits(winH - cardH - bottom) && !hits(top) ? "top" : "bottom";
}
