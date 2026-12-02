# Контракт кэшбэка (`arbdesk/rebate.py`)

`rates.json` — биржа → условия. Значения даёт владелец; в репо только пример, `confirmed:false`.

```json
{"okx": {"rate": 0.2, "link": "https://example.invalid/ref", "confirmed": false, "agreed": "2026-01-01"}}
```

- `rate` — доля уплаченной комиссии, возвращаемая пользователю (0.2 = 20%).
- `confirmed` — только `true` включает биржу в расчёт; иначе цифры нет.

`saved(fills, rates, since=0, until=None) -> {venue: usdt}`: fills — как `fee/feeCur/ts` в `trade.py`
плюс `venue`; комиссия в монете считается по `px`, без `px` пропускается; `ts` в мс.

`cards(trades, rates, now_ms) -> {venue: {rate %, link, saved30}}` — для ключей (G2): сделки дневника без тега `demo`
за 30 дн, только `confirmed`; `link` — только `https://`. `snapshot()` — то же по `diary.trades()` и `arbdesk/rates.json`.
Окно — `app.rebate`, веб — `GET /api/rebate` (подключает INT).
