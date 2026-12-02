import { useRef } from "react";
import { useWs, wsSend } from "./bus";
import { srvText, useI18n } from "./i18n";
import { ask, panicAck, panicCard, panicClick, update, PANIC_ARM_MS, type PanicRow as PlanRow, type PanicSt } from "./Confirm";

// «Паника» (ядро trade.panic): список того, что будет снято и закрыто по всем открытым ключам → карточка (UX-12:
// итог, строка на ключ или монету, позиции по ▸, «Отмена» в фокусе) → итог приходит обычным order_ack (уведомление App).
// «Закрыть» у позиции и «Закрыть все <монета>» — close ядру (как app.panicPos окна), карточка остаётся; после ответа
// список перечитывается.
const REREAD_MS = 2000;

export function PanicButton({ onNotice }: { onNotice: (text: string) => void }) {
  const { t, lang } = useI18n();
  const asked = useRef(false);
  const open = useRef(false);
  const rows = useRef<PlanRow[]>([]);
  const st = useRef<PanicSt>({});
  const reread = useRef<number | undefined>(undefined);
  const card = () => panicCard(t, rows.current, st.current, Date.now());
  const redraw = () => open.current && update({ ...card(), onPos });
  const onPos = (id: string) => {
    for (const m of panicClick(rows.current, st.current, id, Date.now())) wsSend(m);
    if (st.current[id]?.s === "arm") window.setTimeout(redraw, PANIC_ARM_MS + 50); // «Точно закрыть?» гаснет через 3 с
    redraw();
  };
  useWs("order_ack", (m: { ok: boolean; text: string; ref?: string; unknown?: boolean }) => {
    if (!open.current || !m.ref || !panicAck(st.current, m.ref, !!m.ok, m.unknown === true, srvText(m.text || "", lang))) return;
    redraw();
    window.clearTimeout(reread.current);
    reread.current = window.setTimeout(() => {
      if (open.current) asked.current = wsSend({ type: "panic" });
    }, REREAD_MS);
  });
  useWs("panic_plan", async (m: { rows: PlanRow[] }) => {
    if (!asked.current) return; // список спросило другое окно
    asked.current = false;
    if (open.current) { // карточка открыта: список после закрытия — итог и счётчики заново
      rows.current = m.rows || [];
      redraw();
      return;
    }
    rows.current = m.rows || [];
    if (!rows.current.length) {
      onNotice(t("pnNothing")); // как тост окна (app.py), а не системное окно
      return;
    }
    st.current = {};
    open.current = true;
    const ok = await ask({ ...card(), onPos });
    open.current = asked.current = false;
    window.clearTimeout(reread.current);
    const last = rows.current; // «Закрыть всё» — по последнему списку
    if (!ok || !last.length) return;
    wsSend({ type: "panic", confirm: true, confirmLive: last.some((r) => !r.demo), keyIds: last.map((r) => r.keyId) });
  });
  return (
    <button type="button" className="panic" data-tip={t("pnTitle")} onClick={() => { asked.current = wsSend({ type: "panic" }); }}>
      ⚠ {t("pnButton")}
    </button>
  );
}
