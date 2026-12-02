"""Индикаторы desktop — те же проверки, что tests/indicators.check.ts для веба."""
from pytest import approx

from arbdesk.indicators import apply_trade, bollinger, ema, macd, merge_latest, rsi, sma, vwap


def test_sma_ema():
    assert sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]
    e = ema([1, 2, 3, 4, 5], 3)  # старт SMA(1,2,3)=2, k=0.5
    assert e[:2] == [None, None] and e[2:] == approx([2, 3, 4])


def test_bollinger():
    bb = bollinger([1, 1, 1, 1], 2, 2)
    assert bb["up"][3] == approx(1) and bb["low"][3] == approx(1)
    bb2 = bollinger([1, 3], 2, 1)  # среднее 2, sd 1
    assert bb2["up"][1] == approx(3) and bb2["low"][1] == approx(1)


def test_rsi_macd():
    assert rsi(list(range(30)), 14)[29] == approx(100)
    assert abs(rsi([i % 2 for i in range(40)], 14)[39] - 50) < 5
    assert rsi([], 14) == []
    m = macd([100 + i for i in range(60)])
    assert m["line"][24] is None and m["line"][59] > 0 and m["hist"][59] is not None


def test_vwap_resets_daily():
    day = 86_400_000
    vw = vwap([
        {"t": 0, "o": 1, "h": 3, "l": 1, "c": 2, "v": 1},
        {"t": 60_000, "o": 2, "h": 4, "l": 2, "c": 3, "v": 3},
        {"t": day, "o": 5, "h": 5, "l": 5, "c": 5, "v": 2},
    ])
    assert vw[1] == approx(11 / 4) and vw[2] == approx(5)


def test_live_candle():
    bars = [{"t": 0, "o": 10, "h": 10, "l": 10, "c": 10, "v": 1}]
    bars = apply_trade(bars, 60_000, 30_000, 12, 2)
    assert bars == [{"t": 0, "o": 10, "h": 12, "l": 10, "c": 12, "v": 3}]
    bars = apply_trade(bars, 60_000, 61_000, 9, 1)
    assert bars[1] == {"t": 60_000, "o": 9, "h": 9, "l": 9, "c": 9, "v": 1}
    assert apply_trade(bars, 60_000, 1_000, 99, 1) is bars  # старая сделка не трогает историю
    merged = merge_latest(bars, [{"t": 60_000, "o": 9, "h": 11, "l": 8, "c": 10, "v": 5}])
    assert len(merged) == 2 and merged[1]["h"] == 11
