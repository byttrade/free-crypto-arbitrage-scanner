// Самопроверка формы «Скальпинг» (веб): node tests/scalp.check.ts (запускает и pytest: tests/test_web_scalp.py).
import assert from "node:assert/strict";
import { COL_HEAD, COL_W, FOOT, HEAD, ROWT, ROW_H, colX, layout, rowAt, rowIdx, rowY, visibleCols } from "../web/src/scalp/layout.ts";
import { GONE_MS, apply, best, empty, fade } from "../web/src/scalp/flow.ts";
import { cmdOf, keyName, ladderMouse, soundGate } from "../web/src/scalp/keys.ts";
import { scalpParams, scalpUrl } from "../web/src/scalp/open.ts";

// --- раскладка: экраны 23–25 (1240×640 и 1440×900) — прямоугольники встык, без зазоров и нахлёстов ---
for (const [w, h] of [[1240, 640], [1440, 900], [900, 500]]) {
  const L = layout(w, h);
  assert.equal(L.clusters.x, 0);
  assert.equal(L.profile.x, L.clusters.x + L.clusters.w);
  assert.equal(L.ladder.x, L.profile.x + L.profile.w);
  assert.equal(L.tape.x, L.ladder.x + L.ladder.w);
  assert.equal(L.tape.x + L.tape.w, w);
  assert.equal(L.clusters.y, HEAD);
  assert.equal(L.clusters.h, h - HEAD - FOOT);
  assert.equal(L.foot.y + L.foot.h, h);
  assert.equal(L.rows % 2, 0);
  assert.ok(COL_HEAD + L.rows * ROW_H <= L.clusters.h);
  assert.equal(L.cols, Math.floor(L.clusters.w / COL_W));
}
const a = layout(1240, 640), b = layout(1440, 900);
assert.deepEqual([a.tape.w, a.ladder.w, a.profile.w, a.clusters.w, a.rows, a.cols], [211, 248, 87, 694, 34, 13]);
assert.deepEqual([b.tape.w, b.ladder.w, b.profile.w, b.clusters.w, b.rows, b.cols], [245, 288, 101, 806, 50, 15]);

// ось: floor(price / row), строка ↔ y обратимы
assert.equal(rowIdx(97001.3, 1), 97001);
assert.equal(rowIdx(0.3, 0.1), 3); // 0.3 / 0.1 = 2.9999999999999996 — EPS
for (let i = 90; i < 110; i++) assert.equal(rowAt(rowY(i, 100, 20) + 3, 100, 20), i);
assert.equal(rowAt(COL_HEAD - 1, 100, 20), null);
assert.deepEqual(visibleCols([1, 2, 3, 4], 2), [3, 4]);
assert.equal(colX(1, 2, 200), 200 - COL_W);

// --- состояние из flow.* ---
const s = empty(3);
let r = apply(s, { type: "flow.book", seq: 1, full: true, tick: 0.1, depthGot: 2, bids: [[100, 1], [99.9, 2]], asks: [[100.1, 3]] });
assert.equal(r.gap, false);
r = apply(s, { type: "flow.book", seq: 2, full: false, bids: [[100, 0], [99.8, 5]], asks: [] });
assert.deepEqual([...s.bids].sort(), [[99.8, 5], [99.9, 2]]);
assert.deepEqual(best(s), { bid: 99.9, ask: 100.1 });
r = apply(s, { type: "flow.book", seq: 4, full: false, bids: [], asks: [] });
assert.equal(r.gap, true, "пропуск seq — resync");
// кластеры: diff — новые значения целиком; старше keepCols — выбрасываются
apply(s, { type: "flow.clusters", seq: 5, full: true, tf: "1m", row: 1, cols: [{ t: 60, b: 1, a: 0, d: 1, cvd: 1, n: 1 }], cells: [[60, 100, 1, 0]] });
apply(s, { type: "flow.clusters", seq: 6, full: false, cols: [{ t: 60, b: 2, a: 1, d: 1, cvd: 1, n: 3 }], cells: [[60, 100, 2, 0], [60, 99, 0, 1]] });
assert.deepEqual(s.cells.get(60)!.get(100), [2, 0]);
assert.equal(s.cols.get(60)!.n, 3);
for (const t of [120, 180, 240]) apply(s, { type: "flow.clusters", full: false, cols: [{ t, b: 0, a: 0, d: 0, cvd: 0, n: 0 }], cells: [] });
assert.deepEqual([...s.cols.keys()].sort((x, y) => x - y), [120, 180, 240]);
assert.equal(s.cells.has(60), false);
// профиль: нулевая строка в diff уходит
apply(s, { type: "flow.profile", full: true, from: 0, row: 1, rows: [[100, 1, 2], [99, 3, 0]], poc: 100, vah: 100, val: 99 });
apply(s, { type: "flow.profile", full: false, from: 0, row: 1, rows: [[99, 0, 0]], poc: 100, vah: 100, val: 100 });
assert.deepEqual([...s.prof!.rows.keys()], [100]);
// лента: крупная сделка — звук; хранится не больше TAPE_KEEP
r = apply(s, { type: "flow.tape", trades: [{ t: 1, p: 100, q: 1, usdt: 100, side: "buy", n: 1, big: true }] });
assert.deepEqual(r.events, ["bigTrade"]);
// плотности: live → eaten — событие, исчезает и гаснет GONE_MS
apply(s, { type: "flow.dens", full: true, rule: { minUsdt: 1, mult: 5, minAgeMs: 3000, src: "auto" },
  items: [{ id: "bid:99:1", side: "bid", p: 99, q: 9, usdt: 891, ageMs: 3100, state: "live" }] });
assert.equal(s.dens.size, 1);
r = apply(s, { type: "flow.dens", full: false, items: [{ id: "bid:99:1", side: "bid", p: 99, q: 0, usdt: 0, ageMs: 4000, state: "eaten", ate: 0.9 }] }, 1000);
assert.deepEqual(r.events, ["densEaten"]);
assert.equal(s.dens.size, 0);
assert.equal(s.gone.length, 1);
assert.equal(fade(s, 1000 + GONE_MS - 1), false);
assert.equal(fade(s, 1000 + GONE_MS), true);
r = apply(s, { type: "flow.dens", full: false, items: [{ id: "ask:101:2", side: "ask", p: 101, q: 0, usdt: 0, ageMs: 4000, state: "pulled", ate: 0 }] });
assert.deepEqual(r.events, ["densPulled"]);
// ошибка stale снимается следующим сообщением с данными
apply(s, { type: "flow.err", code: "stale", text: "x" });
assert.equal(s.err?.code, "stale");
apply(s, { type: "flow.speed", v1: 1, v10: 2, avg: 3, buyPct: 50, tps: 1 });
assert.equal(s.err, null);
// повторная подписка (новый Sub в ядре) начинает seq с 1 — после empty() это не пропуск
assert.equal(apply(empty(), { type: "flow.book", seq: 1, full: true, bids: [], asks: [] }).gap, false);

// --- клавиши: запись как QKeySequence окна, Cmd = Ctrl, по физической клавише ---
const ev = (code: string, key: string, m: Partial<{ ctrlKey: boolean; metaKey: boolean; altKey: boolean; shiftKey: boolean }> = {}) =>
  ({ code, key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...m });
assert.equal(keyName(ev("KeyB", "и")), "B"); // русская раскладка
assert.equal(keyName(ev("KeyX", "X", { shiftKey: true })), "Shift+X");
assert.equal(keyName(ev("KeyC", "c", { altKey: true })), "Alt+C");
assert.equal(keyName(ev("Digit1", "1", { metaKey: true })), "Ctrl+1");
assert.equal(keyName(ev("Space", " ")), "Space");
assert.equal(keyName(ev("ArrowUp", "ArrowUp")), "Up");
assert.equal(keyName(ev("Equal", "=")), "=");
assert.equal(keyName(ev("ShiftLeft", "Shift", { shiftKey: true })), null);
assert.equal(keyName(ev("KeyK", "k", { ctrlKey: true, altKey: true, shiftKey: true })), "Ctrl+Alt+Shift+K");
const keys = { buyMarket: "B", closePos: "Shift+X", reverse: "" };
assert.equal(cmdOf(keys, "B"), "buyMarket");
assert.equal(cmdOf(keys, "Shift+X"), "closePos");
assert.equal(cmdOf(keys, ""), null);
assert.equal(cmdOf(keys, "X"), null);
// звук вида — не чаще раза в 150 мс, виды независимы
const last = new Map<string, number>();
assert.equal(soundGate(last, "bigTrade", 0), true);
assert.equal(soundGate(last, "bigTrade", 149), false);
assert.equal(soundGate(last, "fill", 149), true);
assert.equal(soundGate(last, "bigTrade", 150), true);

// --- мышь по стакану, как BookTape.qml ---
const no = { ctrl: false, shift: false };
assert.equal(ladderMouse(2, no), "menu");
assert.equal(ladderMouse(2, { ctrl: false, shift: true }), "cancelSide");
assert.equal(ladderMouse(1, no), "cancel");
assert.equal(ladderMouse(0, { ctrl: true, shift: false }), "cancel");
assert.equal(ladderMouse(0, no), "click");
assert.deepEqual(ROWT, [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000]);
assert.ok(ROWT.every((x) => x >= 1 && x <= 1000)); // в пределах rowTicks ядра (scalp.md §3.1)

// --- адрес формы ---
const u = scalpUrl({ venue: "binance", symbol: "BTC/USDT:USDT", kind: "perp", keyId: "k1" });
assert.deepEqual(scalpParams(u.slice(u.indexOf("?"))), { venue: "binance", symbol: "BTC/USDT:USDT", kind: "perp", keyId: "k1" });
assert.equal(scalpParams("?venue=binance"), null);

console.log("scalp.check ok");
