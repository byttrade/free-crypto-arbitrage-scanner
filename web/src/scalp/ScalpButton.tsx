// SC-WEB: кнопка «Скальпинг» на «Торговле», «Графиках» и «Спредах» — форма своим окном (open.ts).
// Окно заблокировано — открыта вкладка, пишем об этом; заблокировано всё — показываем ссылку.
import { useState } from "react";
import { openScalp, scalpUrl, type ScalpTarget } from "./open";
import { useSc } from "./text";

export function ScalpButton({ target, label }: { target: ScalpTarget; label?: string }) {
  const { tx } = useSc();
  const [note, setNote] = useState<"tab" | "link" | "">("");
  return (
    <span className="scalp-open">
      <button type="button" className="ghost" onClick={() => {
        const r = openScalp(target);
        setNote(r === "window" ? "" : r === "tab" ? "tab" : "link");
      }}>
        {label ? `${tx("title")} · ${label}` : tx("title")}
      </button>
      {note === "tab" && <small className="muted">{tx("popupBlocked")}</small>}
      {note === "link" && <a href={scalpUrl(target)} target="_blank" rel="noopener">{tx("popupLink")}</a>}
    </span>
  );
}
