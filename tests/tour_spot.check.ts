// Стоянки карточки тура в вебе: node tests/tour_spot.check.ts '<json случаев>' → выбор на каждый (сверяет test_tour_spot.py).
import { tourSpot } from "../web/src/tourSpot.ts";

const cases = JSON.parse(process.argv[2]) as [[number, number, number, number] | null, number, number, number, number, number, number][];
console.log(JSON.stringify(cases.map(([t, ...a]) => tourSpot(t && { x: t[0], y: t[1], w: t[2], h: t[3] }, ...(a as [number, number, number, number, number, number])))));
