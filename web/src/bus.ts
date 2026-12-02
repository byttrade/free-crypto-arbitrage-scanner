import { useEffect, useRef } from "react";

// Один веб-сокет ядра (/ws, открывает App): компоненты шлют команды hub.command и слушают свои типы сообщений —
// тот же протокол, что у окна программы, без своих REST-адресов.
type Fn = (msg: any) => void; // eslint-disable-line @typescript-eslint/no-explicit-any
const subs = new Map<string, Set<Fn>>();
let sock: WebSocket | null = null;
const opened = new Set<() => void>();

export function setSocket(ws: WebSocket | null) {
  sock = ws;
  if (ws) opened.forEach((f) => f());
}

export function wsSend(msg: object): boolean {
  if (!sock || sock.readyState !== 1) return false;
  sock.send(JSON.stringify(msg));
  return true;
}

// Последнее сообщение «состояния» (не события): компонент, открытый позже снимка ядра, берёт его отсюда.
const KEEP = new Set(["trade_status", "risk"]);
const last = new Map<string, any>(); // eslint-disable-line @typescript-eslint/no-explicit-any
export const lastWs = (type: string) => last.get(type);

export function emit(msg: { type: string }) {
  if (KEEP.has(msg.type)) last.set(msg.type, msg);
  subs.get(msg.type)?.forEach((f) => f(msg));
}

/** Подписка на сообщения ядра типа type; onOpen — после (пере)подключения сокета, чтобы спросить заново. */
export function useWs(type: string, fn: Fn, onOpen?: () => void) {
  const ref = useRef(fn);
  ref.current = fn;
  const openRef = useRef(onOpen);
  openRef.current = onOpen;
  useEffect(() => {
    const f: Fn = (m) => ref.current(m);
    const o = () => openRef.current?.();
    if (!subs.has(type)) subs.set(type, new Set());
    subs.get(type)!.add(f);
    opened.add(o);
    return () => {
      subs.get(type)?.delete(f);
      opened.delete(o);
    };
  }, [type]);
}

/** Н-13: левый текст строки состояния от вкладки, у которой данные внутри (Портфель, Дневник) — как stText окна. */
export const setFoot = (text: string): void => { window.dispatchEvent(new CustomEvent("arb-foot", { detail: text })); };
