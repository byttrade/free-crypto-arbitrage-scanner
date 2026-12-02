// Подсказка как в окне (Main.qml, UX-21): через 700 мс, не шире 280 px, длинный текст переносится (V-34).
// Одна на страницу: берёт текст из title (его убираем, чтобы браузер не показал свою) или data-tip у элемента под мышью.
import { useEffect, useLayoutEffect, useRef, useState } from "react";

type Shown = { text: string; x: number; y: number; up: boolean };

const DELAY = 700;

export function TipHost() {
  const [tip, setTip] = useState<Shown | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  // по центру элемента, но в пределах окна: ширину знаем только после отрисовки
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !tip) return;
    el.style.left = `${Math.max(8, Math.min(tip.x - el.offsetWidth / 2, window.innerWidth - el.offsetWidth - 8))}px`;
  }, [tip]);
  useEffect(() => {
    let timer = 0;
    let cur: Element | null = null;
    const hide = () => {
      clearTimeout(timer);
      cur = null;
      setTip(null);
    };
    const over = (e: PointerEvent) => {
      const el = (e.target as Element | null)?.closest?.("[title], [data-tip]") ?? null;
      if (el === cur) return;
      hide();
      if (!el) return;
      const title = el.getAttribute("title");
      if (title) {
        el.setAttribute("data-tip", title);
        el.removeAttribute("title");
        // значок без текста: title был его именем для чтения с экрана — сохраняем
        if (!el.hasAttribute("aria-label") && !el.textContent?.trim()) el.setAttribute("aria-label", title);
      }
      const text = el.getAttribute("data-tip");
      if (!text) return;
      cur = el;
      timer = window.setTimeout(() => {
        if (cur !== el || !el.isConnected) return;
        const r = el.getBoundingClientRect();
        const up = r.bottom + 60 > window.innerHeight;
        setTip({ text, x: r.left + r.width / 2, y: up ? r.top - 6 : r.bottom + 6, up });
      }, DELAY);
    };
    document.addEventListener("pointerover", over, true);
    for (const ev of ["pointerdown", "keydown", "scroll", "blur"]) window.addEventListener(ev, hide, true);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("pointerover", over, true);
      for (const ev of ["pointerdown", "keydown", "scroll", "blur"]) window.removeEventListener(ev, hide, true);
    };
  }, []);
  if (!tip) return null;
  return (
    <div ref={ref} className="tip" role="tooltip" style={tip.up ? { bottom: window.innerHeight - tip.y } : { top: tip.y }}>
      {tip.text}
    </div>
  );
}
