import { useEffect, useState } from "react";
import { fix, useI18n, type Msg } from "./i18n";

// G2: кэшбэк биржи у ключа (RebateCard.qml). Данные — /api/rebate (rebate.snapshot): только подтверждённые ставки,
// без ставки — «нет данных». signup: в форме нового ключа — ссылка регистрации.
export type RebateInfo = { rate: number; link: string; saved30: number };
export type RebateMap = Record<string, RebateInfo>;

export function useRebate(on: boolean): RebateMap {
  const [map, setMap] = useState<RebateMap>({});
  useEffect(() => {
    if (!on) return;
    void fetch("/api/rebate").then((r) => (r.ok ? r.json() : {})).then((d) => setMap(d || {})).catch(() => setMap({}));
  }, [on]);
  return map;
}

export function Rebate({ info, signup = false }: { info?: RebateInfo; signup?: boolean }) {
  const { t } = useI18n();
  const tr = (k: string) => (t(k as Msg) as string | undefined) ?? ""; // строки rebate* добавляет INT в i18n
  return (
    <span className="muted rebate" data-tip={info ? tr("rebateTip") : undefined}
      style={{ gridColumn: "1 / -1", display: "block", fontSize: 11, marginTop: -4 }}>
      {!info ? tr("rebateNone") : tr("rebateRate").replace("{rate}", String(info.rate))}
      {info && !signup && ` · ${tr("rebateSaved").replace("{usd}", fix(info.saved30))}`}
      {info && signup && info.link && <> · <a href={info.link} target="_blank" rel="noopener noreferrer">{tr("rebateLink")}</a></>}
    </span>
  );
}
