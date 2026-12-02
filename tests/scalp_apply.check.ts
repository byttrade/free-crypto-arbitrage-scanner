// Сообщения ядра flow.* (JSON-файл из tests/flow/test_web_scalp.py) → состояние веб-формы (web/src/scalp/flow.ts) → сводка JSON.
import { readFileSync } from "node:fs";
import { apply, empty } from "../web/src/scalp/flow.ts";

const msgs = JSON.parse(readFileSync(process.argv[2], "utf8")) as Record<string, unknown>[];
const s = empty(200);
let gaps = 0;
const events: string[] = [];
for (const m of msgs) {
  const r = apply(s, m, 0);
  gaps += r.gap ? 1 : 0;
  events.push(...r.events);
}
let cells = 0;
s.cells.forEach((col) => col.forEach(([b, a]) => (cells += b + a)));
console.log(JSON.stringify({
  gaps, events, cells, tape: s.tape.length, dens: [...s.dens.keys()].sort(),
  bids: [...s.bids].sort((x, y) => y[0] - x[0]), asks: [...s.asks].sort((x, y) => x[0] - y[0]),
}));
