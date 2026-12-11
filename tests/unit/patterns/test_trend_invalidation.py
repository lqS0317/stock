"""趋势失效：跌破抬高前低禁多，涨破下跌前高禁空。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.higher_high import _structure_pivots
from paper_observer.patterns.trend_invalidation import (
    filter_signals_by_trend_validity,
    is_long_blocked_by_broken_trend,
    is_short_blocked_by_broken_trend,
)
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from tests.helpers import make_candle, mirror_candles

RULES = load_rules(Path("config/rules/v3.yaml"))


def _flat(
    symbol: str,
    t0: datetime,
    n: int,
    *,
    mid: str,
    amp: str = "0.05",
) -> list:
    """填充不构成新分形极值的过渡棒。"""
    m = Decimal(mid)
    a = Decimal(amp)
    out = []
    for i in range(n):
        out.append(
            make_candle(
                symbol,
                t0 + timedelta(minutes=5 * i),
                open_=str(m),
                high=str(m + a),
                low=str(m - a),
                close=str(m),
                volume="1000",
            )
        )
    return out


def _strong_low_bar(symbol: str, t: datetime, low: str, close: str) -> object:
    """下影明显的强低点候选棒。"""
    lo = Decimal(low)
    cl = Decimal(close)
    hi = cl + Decimal("0.10")
    return make_candle(
        symbol,
        t,
        open_=str(cl),
        high=str(hi),
        low=str(lo),
        close=str(cl),
        volume="1000",
    )


def _strong_high_bar(symbol: str, t: datetime, high: str, close: str) -> object:
    """上影明显的强高点候选棒。"""
    hi = Decimal(high)
    cl = Decimal(close)
    lo = cl - Decimal("0.10")
    return make_candle(
        symbol,
        t,
        open_=str(cl),
        high=str(hi),
        low=str(lo),
        close=str(cl),
        volume="1000",
    )


def build_rising_trend_then_break_prior_low(
    *,
    symbol: str = "SOXLUSDT",
    break_support: bool = True,
) -> list:
    """
    构造抬高 HH/HL，峰值后跌破峰前更高低点（约 42.20）的样本。
    break_support=False 时停在支撑上方。
    """
    base = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
    candles: list = []
    t = base

    def advance(bars: list) -> None:
        nonlocal t
        candles.extend(bars)
        t = candles[-1].open_time + timedelta(minutes=5)

    # 垫起始邻居
    advance(_flat(symbol, t, 3, mid="40.50"))
    advance([_strong_low_bar(symbol, t, "40.00", "40.80")])  # L1
    advance(_flat(symbol, t, 4, mid="41.20"))
    advance([_strong_high_bar(symbol, t, "43.00", "42.40")])  # H1
    advance(_flat(symbol, t, 4, mid="42.00"))
    advance([_strong_low_bar(symbol, t, "41.00", "41.60")])  # L2 HL
    advance(_flat(symbol, t, 4, mid="42.50"))
    advance([_strong_high_bar(symbol, t, "44.50", "43.80")])  # H2
    advance(_flat(symbol, t, 4, mid="43.20"))
    advance([_strong_low_bar(symbol, t, "42.20", "42.80")])  # L3 支撑 HL
    advance(_flat(symbol, t, 4, mid="44.00"))
    advance([_strong_high_bar(symbol, t, "46.49", "45.80")])  # peak H3
    advance(_flat(symbol, t, 3, mid="44.50"))  # 确认峰右侧

    if break_support:
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="44.00",
                    high="44.20",
                    low="41.50",
                    close="41.80",  # 跌破 42.20
                    volume="2000",
                )
            ]
        )
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="41.80",
                    high="42.00",
                    low="41.00",
                    close="41.18",
                    volume="2000",
                )
            ]
        )
    else:
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="44.50",
                    high="44.80",
                    low="42.40",
                    close="42.60",  # 仍在支撑上
                    volume="1500",
                )
            ]
        )
    return candles


def test_structure_has_rising_pivots_before_break():
    candles = build_rising_trend_then_break_prior_low(break_support=False)
    highs, lows = _structure_pivots(candles, RULES)
    assert len(highs) >= 2
    assert len(lows) >= 2
    assert lows[-1].price >= Decimal("42.20")
    assert highs[-1].price >= Decimal("46.00")


def test_break_prior_higher_low_blocks_long():
    candles = build_rising_trend_then_break_prior_low(break_support=True)
    assert is_long_blocked_by_broken_trend(candles, RULES) is True


def test_pullback_above_prior_higher_low_does_not_block_long():
    candles = build_rising_trend_then_break_prior_low(break_support=False)
    assert is_long_blocked_by_broken_trend(candles, RULES) is False


def test_reclaim_above_broken_support_clears_long_block():
    candles = build_rising_trend_then_break_prior_low(break_support=True)
    last = candles[-1]
    reclaim = make_candle(
        last.symbol,
        last.open_time + timedelta(minutes=5),
        open_="41.50",
        high="43.00",
        low="41.40",
        close="42.50",
        volume="1500",
    )
    assert is_long_blocked_by_broken_trend(candles + [reclaim], RULES) is False


def test_short_mirror_blocks_after_break_prior_lower_high():
    long_series = build_rising_trend_then_break_prior_low(break_support=True)
    short_series = mirror_candles(long_series, ceiling=Decimal("100"))
    assert is_short_blocked_by_broken_trend(short_series, RULES) is True
    assert is_long_blocked_by_broken_trend(short_series, RULES) is False


def test_filter_drops_long_signals_when_trend_broken():
    candles = build_rising_trend_then_break_prior_low(break_support=True)
    dummy = PatternSignal(
        symbol="SOXLUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("41.18"),
        projected_price=None,
        signal_time=candles[-1].close_time,
        rule_version="v3",
        protective_price=Decimal("40.00"),
        side=PatternSide.LONG,
    )
    short_dummy = PatternSignal(
        symbol="SOXLUSDT",
        pattern_tag=PatternTag.LOWER_LOW,
        buy_price=Decimal("41.18"),
        projected_price=None,
        signal_time=candles[-1].close_time,
        rule_version="v3",
        protective_price=Decimal("42.50"),
        side=PatternSide.SHORT,
    )
    kept = filter_signals_by_trend_validity([dummy, short_dummy], candles, RULES)
    assert [s.side for s in kept] == [PatternSide.SHORT]


