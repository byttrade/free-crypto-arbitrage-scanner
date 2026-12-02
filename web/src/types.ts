export type VenueId =
  | "binance"
  | "bybit"
  | "okx"
  | "bingx"
  | "kucoin"
  | "hyperliquid"
  | "bitget"
  | "gate"
  | "mexc"
  | "htx"
  | "blofin";

export type MarketKind = "spot" | "perp";

export type CrossSpread = {
  id: string;
  base: string;
  quote: string;
  kind: MarketKind;
  buyVenue: VenueId;
  sellVenue: VenueId;
  buySymbol: string;
  sellSymbol: string;
  buyAsk: number;
  sellBid: number;
  spreadPct: number;
  netPct: number;
  volumeUsd: number;
  ts: number;
  buyFundingPct?: number | null;
  sellFundingPct?: number | null;
  buyIntervalH?: number | null;
  sellIntervalH?: number | null;
  fundingPct?: number | null;
  funding8hPct?: number | null;
  feesPct?: number;
  fundNextPct?: number | null;
  fundNextAt?: number | null;
  ageSec?: number;
  avgPct?: number;
  execPct?: number | null;
  execNetPct?: number | null;
  execUsd?: number;
  transfer?: "ok" | "blocked" | "unknown";
  transferWhy?: "withdraw" | "deposit" | "";
  transferVenue?: VenueId | "";
};

export type FundingRow = {
  id: string;
  venue: VenueId;
  symbol: string;
  base: string;
  quote: string;
  fundingPct: number;
  intervalH?: number | null;
  mark: number;
  index?: number;
  basisPct: number;
  volumeUsd: number;
  ts: number;
};

export type PairSignal = {
  entryTs: number;
  exitTs: number | null;
  entryZ: number;
  exitZ: number | null;
  hours: number | null;
  maxAdverseZ: number;
  reverted: boolean;
};

export type PairRow = {
  id: string;
  y: string;
  x: string;
  yVenue: VenueId;
  xVenue: VenueId;
  ySymbol: string;
  xSymbol: string;
  corr: number;
  cointP: number;
  hedge: number;
  halfLifeBars: number;
  halfLifeHours?: number | null;
  cointAgeBars?: number;
  sampleFrom?: number;
  sampleTo?: number;
  z: number;
  spreadNow: number;
  winRate: number;
  trades: number;
  avgHours: number;
  lastSignal: PairSignal | null;
};

export type BookLevel = { price: number; size: number };

export type OrderBook = {
  venue: VenueId;
  symbol: string;
  bids: BookLevel[];
  asks: BookLevel[];
  ts: number;
  tick?: number | null; // шаг цены рынка с сервера
  demo?: boolean; // стакан demo-биржи (поток demo-ключа)
};

export type TapeTrade = {
  venue: VenueId;
  symbol: string;
  ts: number;
  price: number;
  size: number;
  side: "buy" | "sell";
};

export type Settings = {
  telegramToken: string;
  telegramChatId: string;
  minSpreadPct: number;
  velocityPct: number;
  velocityWindowSec: number;
  cooldownSec: number;
  minVolumeUsd: number;
  minFundingPct: number;
  slippagePct: number;
  sizeUsd: number;
  corrMin: number;
  zEntry: number;
  zExit: number;
  tgMaxPerMin: number;
  maxQuoteAgeSec: number;
  watch: string[];
  watchNetPct: number;
  liqAlertPct: number;
  botMinVolumeUsd: number;
  botPriceBandPct: number;
  botLimits?: Record<string, [number, number]>;
  autoUpdate?: "on" | "notify" | "off";
  robotsDev?: boolean;
};

export type AlertEvent = {
  id: string;
  kind: "threshold" | "velocity" | "funding" | "watch";
  title: string;
  text: string;
  ts: number;
  base?: string;
  market?: string;
  net?: number; // нетто % у спред-алерта: < 0 — строка приглушена (UX-27)
  spread?: string; // id связки на «Спредах» — клик открывает её (как openAlert окна)
  venue?: string;
  symbol?: string;
};

export const VENUE_LABEL: Record<VenueId, string> = {
  binance: "Binance",
  bybit: "Bybit",
  okx: "OKX",
  bingx: "BingX",
  kucoin: "KuCoin",
  hyperliquid: "Hyperliquid",
  bitget: "Bitget",
  gate: "Gate",
  mexc: "MEXC",
  htx: "HTX",
  blofin: "BloFin",
};

export type LiveOrder = {
  id: string;
  keyId: string;
  venue: string;
  kind: string;
  demo: boolean;
  symbol: string;
  side: string;
  price: number | null;
  size: number | null;
};

export type LivePos = {
  keyId: string;
  venue: string;
  kind: string;
  demo: boolean;
  symbol: string;
  side: string | null;
  size: number;
  entry: number | null;
  pnl: number | null;
  liq?: number | null;
  leverage?: number | null;
  marginMode?: string | null;
  margin?: number | null;
  roe?: number | null; // PnL к марже, %
  mark?: number | null;
  taker?: number | null; // доля, 0.0006 = 0.06%
  tp?: number | null;
  sl?: number | null;
};
