import { useEffect, useState } from "react";
import { lastWs, useWs, wsSend } from "./bus";
import { srvText, useI18n, type Msg } from "./i18n";

// Лимиты риска ключа (ядро arbdesk/risk.py): ослабление — со следующего дня UTC, закрытие — всегда можно.
export type RiskRow = {
  keyId: string; limits: Record<string, number>; next: Record<string, number> | null; nextDay: string | null;
  pnl: number | null; complete: boolean; streak: number; error: string; at: number | null; usedPct: number | null; blocked: string;
};
const FIELDS: [string, Msg][] = [["dayLoss", "rkDayLoss"], ["maxPos", "rkMaxPos"], ["maxTotal", "rkMaxTotal"], ["streak", "rkStreak"], ["pauseMin", "rkPause"]];

export function useRisk(): RiskRow[] {
  const [rows, setRows] = useState<RiskRow[]>(() => lastWs("risk")?.rows || []);
  useWs("risk", (m: { rows: RiskRow[] }) => setRows(m.rows || []), () => wsSend({ type: "risk_get" }));
  useEffect(() => { wsSend({ type: "risk_get" }); }, []);
  return rows;
}

export function RiskPanel({ keyId }: { keyId: string }) {
  const { t, lang } = useI18n();
  const r = useRisk().find((x) => x.keyId === keyId);
  const [form, setForm] = useState<Record<string, string>>({});
  const src = r?.next || r?.limits || {};
  const srcKey = JSON.stringify(src);
  useEffect(() => setForm(Object.fromEntries(FIELDS.map(([k]) => [k, src[k] != null ? String(src[k]) : ""]))), [keyId, srcKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const lim = r?.limits || {};
  const save = () => wsSend({ type: "risk_set", keyId, limits: form });
  const used = r?.usedPct;
  return (
    <div className="rk">
      <div className="rk-head">
        <strong>{t("rkTitle")}</strong>
        {r && Object.keys(lim).length > 0 && (
          <span className="muted small">
            {t("rkToday")}: {r.pnl == null ? t("rkUnknown") : `${r.pnl >= 0 ? "+" : ""}${r.pnl.toFixed(2)} USDT`}
            {r.pnl != null && !r.complete ? " *" : ""}
            {lim.streak ? ` · ${t("rkLosses")} ${r.streak}/${lim.streak}` : ""}
          </span>
        )}
      </div>
      {used != null && (
        <div className="rk-bar" role="img" aria-label={`${used.toFixed(0)}%`} data-tip={`${used.toFixed(0)}%`}><i className={used >= 100 ? "neg" : used >= 70 ? "warn" : ""} style={{ width: `${Math.min(100, used)}%` }} /></div>
      )}
      {r?.blocked && <p className="warn rk-block">{t("rkBlocked")}: {srvText(r.blocked, lang)}</p>}
      {r?.error && <p className="muted small">{t("rkNoData")}: {r.error}</p>}
      <div className="rk-form">
        {FIELDS.map(([k, label]) => (
          <label key={k}>
            <span>{t(label)}</span>
            <input inputMode="decimal" value={form[k] ?? ""} placeholder={k === "pauseMin" ? t("rkPauseDay") : "—"}
              onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
          </label>
        ))}
        <button type="button" onClick={save}>{t("rkSave")}</button>
      </div>
      {r?.next && r.nextDay && <p className="muted small">{t("rkNext")} {r.nextDay} 00:00 UTC</p>}
      <p className="muted small">{t("rkHint")}</p>
    </div>
  );
}
