# Changelog

## 0.3.0 — 2026-12

The core was rewritten since 0.2.4: same panel, much more of a trading terminal. Data and keys of 0.2.4 are picked up
as they are (the vault is re-saved with the stronger key derivation on the first unlock).

### Security (update recommended)
- Vault: PBKDF2-SHA256 with 600,000 iterations (was 120,000); old vaults are re-saved on unlock.
- The demo flag of a key is signed with the key secret (HMAC) and checked against the exchange — a live key can no
  longer pass as demo by editing the file.
- Key check shows whether the key may withdraw funds (keys with withdraw rights are flagged).
- The Telegram bot token is stored encrypted in the vault, not in plain settings.
- Without a password the panel opens only through a one-time sign-in link (printed at start, saved to
  `login-link.txt`, new one: `arbdesk --login-link`) that becomes an HttpOnly, SameSite=Strict cookie; other programs
  on the computer get 401. Scripts can use the core token (`ARBDESK_TOKEN`, header `X-ArbDesk-Token`). Host/Origin checks
  as before.

### New
- **Scalping form** (`/scalp`, opens from the leg books and the chart): order book ladder with density highlighting,
  footprint clusters, volume profile with POC, tape; trading by click, right-click level menu (limit, stop entry,
  cancel at level, cancel side; Shift — side at once), middle click or Ctrl/⌘+click cancels your order; own hotkeys and
  sounds. Market data comes from the exchange's public feed; your key is used only for orders.
- **Trade tab**: order form with TP/SL, conditional orders (stop entry, trailing stop, OCO), positions and orders
  of all keys, close/reverse, one-click mode with confirmation for large orders.
- **Risk limits per key**: daily stop from the exchange ledger since 00:00 UTC, loss streak, position and total
  notional caps (resting orders count); loosening applies from the next UTC day. **Panic button**: cancel ArbDesk
  orders and close all perp positions of the chosen keys after a confirmation list.
- **Portfolio** across exchanges: totals in USD, per exchange and coin, spot average buy price and PnL from your own
  trades, positions with distance to liquidation, CSV export.
- **Trade history from exchanges → diary** (perpetuals, with funding).
- **Rebate**: rate, sign-up link and "saved in 30 days" next to each key (only for exchanges with a confirmed agreement).
- **Charts**: indicators computed in the core and checked against TradingView, drawings, layouts with several charts,
  market watch, command palette (Ctrl+K) with configurable keys.
- **Leg books** on Spreads: both legs' order books, trades, position and charts side by side.
- **PWA**: install the panel on a phone or desktop from the browser (`docs/MOBILE.md`); offline page when the server
  is unreachable, nothing is cached.
- Spot and wallet keys (Binance demo spot, Hyperliquid wallet), faster key unlock.

### Changed
- Requires `bytx` 0.2.12 (ships with the matching build), `numpy`, `orjson`, `uvloop` (not on Windows).
- Quotes of the scanner refresh at least every 3 s while alerts have somewhere to go (Telegram or a tab with
  notifications), otherwise every 12 s.
