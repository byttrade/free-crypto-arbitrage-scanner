import { useEffect, useRef, useState } from "react";
import { fix, useI18n } from "./i18n";
import { Portfolio, usd, usePortfolio } from "./Portfolio";
import { Rebate, useRebate } from "./Rebate";
import { VENUE_LABEL, type VenueId } from "./types";

export type KeyRow = {
  id: string;
  venue: VenueId;
  demo: boolean;
  locked: boolean;
  spotKey?: boolean;
  verified?: boolean; // S1: false — флаг demo не подтверждён ядром (ключ считается live, Python-роботы не стартуют)
  withdraw?: boolean | null; // S5: true — биржа сообщила право вывода
  usdt: number | null;
};

const VENUES = Object.keys(VENUE_LABEL) as VenueId[];
const PASSPHRASE: VenueId[] = ["okx", "kucoin", "bitget", "blofin"];

// Фишка ключа коротко и одной ширины ($716K), чтобы шапка не прыгала; полная сумма — в подсказке (UX-03)
const short = (n: number) => `$${Math.abs(n) < 1000 ? n.toFixed(2) : n >= 1e9 ? `${(n / 1e9).toFixed(1)}B` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : `${(n / 1e3).toFixed(0)}K`}`;

export function Keys({ onRows, onPage, openAsk = 0, openOn }: {
  onRows: (rows: KeyRow[]) => void; onPage?: () => void; openAsk?: number;
  openOn?: (keyId: string) => { pos: number; ords: number }; // что открыто по ключу — назвать при удалении (UX-05)
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<KeyRow[]>([]);
  const [venue, setVenue] = useState<VenueId>("bybit");
  const [apiKey, setApiKey] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [password, setPassword] = useState("");
  const [spotKey, setSpotKey] = useState("");
  const [spotSecret, setSpotSecret] = useState("");
  const [showPf, setShowPf] = useState(false);
  const [vaultSecret, setVaultSecret] = useState("");
  const [demo, setDemo] = useState(true);
  const [paper, setPaper] = useState(false); // G1: «Бумага» — счёт без ключа: биржа и стартовый баланс
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [askId, setAskId] = useState(""); // V-21: удаление спрашивает прямо в строке ключа, как KeysDrop.qml

  const load = () => {
    void fetch("/api/keys")
      .then((r) => r.json())
      .then((d) => setRows(d.rows || []));
  };

  useEffect(load, []);
  useEffect(() => { if (openAsk) { setOpen(true); setShowPf(false); } }, [openAsk]); // «Добавить» из быстрого старта
  useEffect(() => onRows(rows), [rows, onRows]);
  // как Drop.qml окна (CloseOnEscape | CloseOnPressOutsideParent): Esc и клик мимо закрывают; ☰ и другие поповеры не висят вместе
  const walletRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => !walletRef.current?.contains(e.target as Node) && !(e.target as Element).closest?.("[aria-modal], .tip") && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && !document.querySelector("[aria-modal]") && setOpen(false);
    document.addEventListener("mousedown", off);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", off);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const total = rows.reduce((sum, row) => sum + (row.usdt || 0), 0);
  const locked = rows.some((row) => row.locked);
  const needsPass = PASSPHRASE.includes(venue);
  const wallet = venue === "hyperliquid"; // Hyperliquid подписывает кошельком: адрес и приватный ключ
  const spot = venue === "binance"; // у demo Binance спот — отдельный стенд со своим ключом; на live можно не заполнять
  const anyOpen = rows.some((row) => !row.locked);
  const { pf, busy: pfBusy, refresh } = usePortfolio(anyOpen);
  const keyTotal = (id: string) => pf?.venues.find((v) => v.keyId === id)?.totalUsd;
  const rebate = useRebate(open); // G2: ставка и «сэкономлено за 30 дн» — при каждом открытии


  const submit = async () => {
    setBusy(true);
    setError("");
    const res = await fetch("/api/keys", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ venue, apiKey, apiSecret, password: needsPass ? password : "", vaultSecret, demo,
        spotApiKey: spot ? spotKey : "", spotSecret: spot ? spotSecret : "" }),
    });
    const data = await res.json().catch(() => ({}));
    setBusy(false);
    if (!res.ok) {
      setError(data.detail || t("saveFail"));
      return;
    }
    setApiKey("");
    setApiSecret("");
    setPassword("");
    setSpotKey("");
    setSpotSecret("");
    setRows(data.rows || []);
  };

  // UX-05: удаление ключа — сначала вопрос; открытые позиции и ордера по ключу названы
  const delNote = (id: string) => {
    const o = openOn?.(id);
    return o && (o.pos || o.ords) ? t("keyDelOpen", { pos: o.pos, ords: o.ords }) : "";
  };
  const del = (row: KeyRow) => {
    setAskId("");
    void fetch(`/api/keys/${row.id}`, { method: "DELETE" }).then(load);
  };

  const unlock = async () => {
    setBusy(true);
    setError("");
    const res = await fetch("/api/keys/unlock", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ vaultSecret }),
    });
    const data = await res.json().catch(() => ({}));
    setBusy(false);
    if (!res.ok) {
      setError(data.detail || t("secretFail"));
      return;
    }
    setRows(data.rows || []);
  };

  return (
    <div className="wallet" data-tour="keys" ref={walletRef}>
      <button type="button" className={`chip key-chip ${open ? "on" : ""}${rows.length ? "" : " pulse"}`} onClick={() => { setOpen((v) => !v); setAskId(""); }}
        data-tip={open ? undefined : !rows.length ? t("keyAddTip") : anyOpen ? (pf?.totalUsd != null ? usd(pf.totalUsd) : `${fix(total)} USDT`) : undefined}>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path fill="currentColor" d="M14.5 3a5.5 5.5 0 0 0-5.4 6.6L3 15.7V21h4.4l1.3-1.3v-2.4H11l1.6-1.6A5.5 5.5 0 1 0 14.5 3zm1.3 5.4a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z" />
        </svg>
        <span className={anyOpen ? "mono" : ""}>{!rows.length ? t("keyAdd") : !anyOpen ? t("key") : short(pf?.totalUsd ?? total)}</span>
      </button>
      {open && showPf && (
        <div className="wallet-drop pf-drop">
          <Portfolio pf={pf} busy={pfBusy} refresh={refresh} onClose={() => setShowPf(false)}
            onPage={onPage && (() => { setOpen(false); onPage(); })} />
        </div>
      )}
      {open && !showPf && (
        <div className={`wallet-drop${demo ? "" : " live"}`}>
          {rows.map((row) => (
            <div className="wallet-row" key={row.id}>
              <img src={`/logos/${row.venue}.svg`} alt="" />
              <b>{VENUE_LABEL[row.venue]}</b>
              <span className="muted">{row.spotKey ? `${t("spotKeyTag")} ` : ""}{row.demo ? "demo" : "live"}
                {!row.locked && row.verified === false && <span className="key-flag" data-tip={t("keyUnverifiedTip")}> · {t("keyUnverified")}</span>}
                {row.withdraw === true && <span className="key-flag" data-tip={t("keyWithdrawTip")}> · {t("keyWithdraw")}</span>}
              </span>
              <strong>{row.locked ? t("hidden") : keyTotal(row.id) != null ? usd(keyTotal(row.id)) : row.usdt == null ? "—" : fix(row.usdt)}</strong>
              <button type="button" className="ghost key-del" aria-label={t("keyDelBtn")} onClick={() => setAskId(row.id)}>×</button>
              <Rebate info={rebate[row.venue]} />
              {askId === row.id && (
                <div className="key-ask">
                  {delNote(row.id) && <p className="warn">{delNote(row.id)}</p>}
                  <span>{t("keyDelAsk", { name: `${VENUE_LABEL[row.venue]} ${row.demo ? "demo" : "live"}` })}</span>
                  <button type="button" className="no" onClick={() => setAskId("")}>{t("no")}</button>
                  <button type="button" className="danger" onClick={() => del(row)}>{t("keyDelBtn")}</button>
                </div>
              )}
            </div>
          ))}
          {locked && <p className="hint">{t("vaultHint")}</p>}
          {anyOpen && (
            <button type="button" className="ghost pf-open" onClick={() => setShowPf(true)}>
              {t("pfOpen")}{pf?.totalUsd != null ? ` · ${usd(pf.totalUsd)}` : ""}
            </button>
          )}
          {/* UX-32: demo / live — до полей, с пояснением; LIVE — красная рамка и красная кнопка */}
          <div className="key-mode">
            <div className="seg">
              <button type="button" className={demo && !paper ? "on" : ""} onClick={() => { setPaper(false); setDemo(true); }}>demo</button>
              <button type="button" className={demo ? "" : "on"} onClick={() => { setPaper(false); setDemo(false); }}>live</button>
            </div>
            <span className={demo ? "muted" : "neg"}>{
              demo ? t("keyDemoNote") : t("keyLiveNote")}</span>
          </div>
          <div className="ex-grid">
            {VENUES.map((id) => (
              <button
                key={id}
                type="button"
                className={venue === id ? "on" : ""}
                onClick={() => {
                  setVenue(id);
                  if (!PASSPHRASE.includes(id)) setPassword("");
                }}
              >
                <img src={`/logos/${id}.svg`} alt="" />
                <span>{VENUE_LABEL[id]}</span>
              </button>
            ))}
          </div>
          {!paper && (
            <>
              <Rebate info={rebate[venue]} signup />
            <label className="field">
              <span>{wallet ? t("fldWallet") : t("fldApiKey")}</span>
              <input type={wallet ? "text" : "password"} autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
            </label>
            <label className="field">
              <span>{wallet ? t("fldPrivKey") : t("fldSecret")}</span>
              <input type="password" autoComplete="off" value={apiSecret} onChange={(e) => setApiSecret(e.target.value)} />
            </label>
            {needsPass && (
              <label className="field">
                <span>{t("fldPass")} ({PASSPHRASE.map((v) => VENUE_LABEL[v]).join(", ")})</span>
                <input type="password" autoComplete="off" value={password} onChange={(e) => setPassword(e.target.value)} />
              </label>
            )}
            {spot && (
              <>
                <label className="field">
                  <span>{t("fldSpotKey")}</span>
                  <input type="password" autoComplete="off" value={spotKey} onChange={(e) => setSpotKey(e.target.value)} />
                </label>
                <label className="field">
                  <span>{t("fldSpotSecret")}</span>
                  <input type="password" autoComplete="off" value={spotSecret} onChange={(e) => setSpotSecret(e.target.value)} />
                </label>
              </>
            )}
            <label className="field">
              <span>{t("encSecret")}</span>
              <input type="password" autoComplete="off" value={vaultSecret} onChange={(e) => setVaultSecret(e.target.value)} />
            </label>
            </>
          )}
          {error && <p className="neg">{error}</p>}
          {!paper && (
            <>
            {/* «Открыть баланс» — обычной кнопкой формы, в подвале только «Сохранить» (KeysDrop.qml) */}
            <button type="button" className="ghost unlock" disabled={busy || !vaultSecret} onClick={() => void unlock()}>
              {t("unlock")}
            </button>
            </>
          )}
          {/* UX-22: главная кнопка — в закреплённом подвале, видна и при прокрутке */}
          <div className="drop-foot">
            <button type="button" className={`save${demo ? "" : " danger"}`} disabled={busy} onClick={() => void submit()}>
              {demo ? t("save") : t("saveLive")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
