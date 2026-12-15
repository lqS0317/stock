"""下跌见底突破成形波段高；上涨见顶跌破成形波段低。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.reclaim import detect_reset_reclaim
from paper_observer.patterns.types import PatternSide, PatternTag
from tests.helpers import make_candle, mirror_candles

RULES = load_rules(Path("config/rules/v3.yaml"))


def _flat(symbol: str, t0: datetime, n: int, *, mid: str, amp: str = "0.05"):
    m = Decimal(mid)
    a = Decimal(amp)
    return [
        make_candle(
            symbol,
            t0 + timedelta(minutes=15 * i),
            open_=str(m),
            high=str(m + a),
            low=str(m - a),
            close=str(m),
            volume="1000",
        )
        for i in range(n)
    ]


def _strong_low(symbol: str, t: datetime, low: str, close: str):
    lo = Decimal(low)
    cl = Decimal(close)
    return make_candle(
        symbol,
        t,
        open_=str(cl),
        high=str(cl + Decimal("0.10")),
        low=str(lo),
        close=str(cl),
        volume="1000",
    )


def _strong_high(symbol: str, t: datetime, high: str, close: str):
    hi = Decimal(high)
    cl = Decimal(close)
    return make_candle(
        symbol,
        t,
        open_=str(cl),
        high=str(hi),
        low=str(cl - Decimal("0.10")),
        close=str(cl),
        volume="1000",
    )


def build_formed_downtrend_then_break(
    *,
    symbol: str = "DOTUSDT",
    break_wave_high: bool = True,
    tight_last_wave: bool = False,
) -> list:
    """
    递降结构；默认最后一波前低→波段高→新低两侧够长。
    tight_last_wave=True 时最后一波挤在一起（模拟 SOXL 那种未成形微扰）。
    """
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles: list = []
    t = base

    def advance(bars: list) -> None:
        nonlocal t
        candles.extend(bars)
        t = candles[-1].open_time + timedelta(minutes=15)

    advance(_flat(symbol, t, 3, mid="49.00"))
    advance([_strong_high(symbol, t, "50.00", "49.40")])  # H1
    advance(_flat(symbol, t, 8, mid="48.20"))
    advance([_strong_low(symbol, t, "47.00", "47.50")])  # L1
    advance(_flat(symbol, t, 8, mid="48.00"))
    advance([_strong_high(symbol, t, "48.80", "48.20")])  # H2 LH
    advance(_flat(symbol, t, 8, mid="46.50"))
    advance([_strong_low(symbol, t, "45.00", "45.50")])  # L2
    advance(_flat(symbol, t, 8, mid="46.20"))
    advance([_strong_high(symbol, t, "47.20", "46.60")])  # H3 成形波段高
    if tight_last_wave:
        advance(_flat(symbol, t, 2, mid="45.80"))
        advance([_strong_low(symbol, t, "44.00", "44.50")])  # 新低，腿太短
        advance(_flat(symbol, t, 3, mid="44.80"))
    else:
        advance(_flat(symbol, t, 8, mid="45.50"))
        advance([_strong_low(symbol, t, "43.00", "43.60")])  # L3 新低
        advance(_flat(symbol, t, 8, mid="44.20"))  # 确认新低 + 右侧空间

    if break_wave_high and not tight_last_wave:
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="45.50",
                    high="47.00",
                    low="45.30",
                    close="46.90",  # 未破 47.20
                    volume="1500",
                )
            ]
        )
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="47.00",
                    high="47.80",
                    low="46.80",
                    close="47.50",  # 突破 47.20
                    volume="2500",
                )
            ]
        )
    elif break_wave_high and tight_last_wave:
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="45.00",
                    high="47.50",
                    low="44.90",
                    close="47.40",
                    volume="2500",
                )
            ]
        )
    else:
        advance(
            [
                make_candle(
                    symbol,
                    t,
                    open_="44.00",
                    high="46.00",
                    low="43.80",
                    close="45.80",
                    volume="1500",
                )
            ]
        )
    return candles


def test_long_reclaim_buys_only_after_formed_wave_high_breaks():
    candles = build_formed_downtrend_then_break(break_wave_high=True)
    signal = detect_reset_reclaim(candles, RULES)
    assert signal is not None
    assert signal.side == PatternSide.LONG
    assert signal.pattern_tag == PatternTag.RANGE_BREAKOUT
    assert signal.buy_price == Decimal("47.50")
    # 止损用左侧横盘低点（L2），不是绝对新低 L3。
    assert signal.protective_price == Decimal("45.00")


def test_no_buy_before_breaking_formed_wave_high():
    candles = build_formed_downtrend_then_break(break_wave_high=False)
    assert detect_reset_reclaim(candles, RULES) is None


def test_tight_unformed_last_wave_does_not_buy():
    candles = build_formed_downtrend_then_break(
        break_wave_high=True, tight_last_wave=True
    )
    assert detect_reset_reclaim(candles, RULES) is None


def test_short_reclaim_mirrors_long():
    candles = build_formed_downtrend_then_break(break_wave_high=True)
    signal = detect_reset_reclaim(mirror_candles(candles, ceiling=Decimal("100")), RULES)
    assert signal is not None
    assert signal.side == PatternSide.SHORT
    assert signal.pattern_tag == PatternTag.RANGE_BREAKDOWN
    assert signal.protective_price == Decimal("55.00")  # 100 - 45


