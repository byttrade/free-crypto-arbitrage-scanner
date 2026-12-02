"""M7 (решение владельца, вариант «в»): тикеры спота монет без пары на другой бирже ccxt не разбирает —
связки и спреды не теряют ни одной пары; неизвестный id, монеты из «Избранного» и неполные списки рынков — разбираются."""
import time

from arbdesk import market, settings


class FakeCcxt:
    def __init__(self):
        self.markets_by_id = {
            "AAAUSDT": [{"symbol": "AAA/USDT", "base": "AAA", "spot": True}],
            "LONEUSDT": [{"symbol": "LONE/USDT", "base": "LONE", "spot": True}],
            "STARUSDT": [{"symbol": "STAR/USDT", "base": "STAR", "spot": True}],
        }
        self.parsed = []

    def parse_ticker(self, raw, market=None):
        self.parsed.append(raw["symbol"])
        return {"symbol": self.markets_by_id[raw["symbol"]][0]["symbol"], "last": 1.0, "info": raw}


def test_keep_only_paired_spot(monkeypatch):
    now = time.time()
    monkeypatch.setattr(market, "spot", {"x": 1, "y": 1})
    monkeypatch.setattr(market, "_active", {"x:spot": (now, {"AAA/USDT", "LONE/USDT", "STAR/USDT"}),
                                            "y:spot": (now, {"AAA/USDC", "BBB/USDT"})})
    monkeypatch.setattr(settings, "_current", {**settings.DEFAULTS, "watch": ["STAR"]})
    keep = market._spot_keep()
    assert keep == {"AAA", "STAR"}  # LONE — только на одной бирже; BBB — тоже, но на другой
    cx = FakeCcxt()
    market._lean_spot(cx, keep)
    got = [cx.parse_ticker({"symbol": s}) for s in ("AAAUSDT", "LONEUSDT", "STARUSDT", )]
    assert cx.parsed == ["AAAUSDT", "STARUSDT"]
    assert got[1]["symbol"] == "LONE/USDT" and got[1]["last"] is None  # заглушка: строки нет, ccxt не падает
    assert cx.parse_ticker({"symbol": "AAAUSDT"}, {"symbol": "AAA/USDT", "base": "AAA", "spot": True})["last"] == 1.0
    market._lean_spot(cx, None)  # список рынков неполный — снова разбираем всё
    cx.parse_ticker({"symbol": "LONEUSDT"})
    assert cx.parsed[-1] == "LONEUSDT"


def test_venue_without_market_list_counts_by_its_quotes(monkeypatch):
    """Список рынков биржи не загрузился (Gate) — её монеты берём из котировок: связка с ней не теряется,
    а фильтр остальных бирж продолжает работать."""
    monkeypatch.setattr(market, "spot", {"x": 1, "gate": 1})
    monkeypatch.setattr(market, "_active", {"x:spot": (time.time(), {"AAA/USDT", "LONE/USDT"})})
    monkeypatch.setattr(market, "quotes", {"gate|spot|AAA/USDT": {"venue": "gate", "kind": "spot", "base": "AAA"}})
    monkeypatch.setattr(settings, "_current", {**settings.DEFAULTS, "watch": []})
    assert market._spot_keep() == {"AAA"}
    monkeypatch.setattr(market, "quotes", {})
    monkeypatch.setattr(market, "_active", {})
    assert market._spot_keep() is None  # ни одного списка — разбираем всё


def test_poll_without_own_list_parses_everything(monkeypatch):
    import asyncio

    class Ex:
        def __init__(self):
            self._ex = FakeCcxt()

        async def tickers(self):
            return {}

    async def no_list(tag, ex):
        return None
    monkeypatch.setattr(market, "_active_symbols", no_list)
    monkeypatch.setattr(market, "_spot_keep", lambda: {"AAA"})
    ex = Ex()
    asyncio.run(market._poll_one("gate", "spot", ex))
    assert ex._ex._arb_keep is None


def test_gate_spot_client_skips_futures_contracts(monkeypatch):
    """Спот-клиент Gate не ходит в futures/usdt/contracts: с медленным ответом фьючерсов (40+ с) спот Gate
    оставался без списка рынков и котировок."""
    import asyncio
    calls = []
    ex = market._scan_client("gate", "spot")
    raw = ex.ccxt

    async def spot(params={}):
        calls.append("spot")
        return [{"type": "spot", "symbol": "AAA/USDT"}]

    async def contracts(params={}):
        calls.append("contracts")
        return []
    monkeypatch.setattr(raw, "fetch_spot_markets", spot)
    monkeypatch.setattr(raw, "fetch_contract_markets", contracts)
    monkeypatch.setattr(raw, "fetch_option_markets", contracts)
    rows = asyncio.run(raw.fetch_markets())
    assert calls == ["spot"] and [r["symbol"] for r in rows] == ["AAA/USDT"]
