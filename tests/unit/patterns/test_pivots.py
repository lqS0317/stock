from datetime import datetime, timedelta, timezone

from paper_observer.patterns.pivots import (
    extract_pivot_highs,
    extract_pivot_lows,
    extract_strong_pivot_lows,
)
from tests.helpers import make_candle


def _candles_with_center_low():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lows = ["100", "100", "99", "100", "100"]
    out = []
    for i, low in enumerate(lows):
        out.append(
            make_candle(
                "BTCUSDT",
                base + timedelta(minutes=15 * i),
                open_="100",
                high="101",
                low=low,
                close="100.2",
                volume="1",
            )
        )
    return out


def test_extract_pivot_lows_finds_fractal_low():
    candles = _candles_with_center_low()
    pivots = extract_pivot_lows(candles, left=2, right=2)
    assert len(pivots) == 1
    assert pivots[0].index == 2
    assert str(pivots[0].price) == "99"


def test_extract_pivot_highs_finds_fractal_high():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    highs = ["100", "100", "102", "100", "100"]
    candles = [
        make_candle(
            "ETHUSDT",
            base + timedelta(minutes=15 * i),
            open_="100",
            high=h,
            low="99",
            close="100",
            volume="1",
        )
        for i, h in enumerate(highs)
    ]
    pivots = extract_pivot_highs(candles, left=2, right=2)
    assert len(pivots) == 1
    assert pivots[0].index == 2
    assert str(pivots[0].price) == "102"


def test_strong_low_accepts_visible_lower_wick():
    candles = _candles_with_center_low()
    pivots = extract_strong_pivot_lows(candles, left=2, right=2)
    assert [pivot.index for pivot in pivots] == [2]


def test_strong_low_rejects_body_low_without_reversal():
    candles = _candles_with_center_low()
    center = candles[2]
    candles[2] = make_candle(
        center.symbol,
        center.open_time,
        open_="99",
        high="101",
        low="99",
        close="99.2",
        volume="1",
    )
    assert extract_strong_pivot_lows(candles, left=2, right=2) == []


def test_strong_low_accepts_following_close_above_pivot_high():
    candles = _candles_with_center_low()
    center = candles[2]
    candles[2] = make_candle(
        center.symbol,
        center.open_time,
        open_="99",
        high="101",
        low="99",
        close="99.2",
        volume="1",
    )
    later = candles[3]
    candles[3] = make_candle(
        later.symbol,
        later.open_time,
        open_="100",
        high="102",
        low="100",
        close="101.1",
        volume="1",
    )
    assert [pivot.index for pivot in extract_strong_pivot_lows(candles, left=2, right=2)] == [2]


def test_structure_window_starts_at_deepest_strong_low():
    from pathlib import Path
    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    # Older lower area, then deepest strong low at index 10, then higher structure.
    candles = []
    lows = (
        [100.5] * 5
        + [100.2, 100.1, 100.0, 100.1, 100.2]  # ordinary area
        + [99.0, 99.2, 99.3, 99.4, 99.5]  # deepest low at first of these needs neighbors
    )
    # Build 30 bars with a clear deep wick low around index 12.
    for i in range(30):
        if i == 12:
            low, high, close = "90", "95", "94"
        elif i in (10, 11, 13, 14):
            low, high, close = "93", "96", "95"
        else:
            low, high, close = "94", "97", "96"
        candles.append(
            make_candle(
                "BTCUSDT",
                base + timedelta(minutes=i),
                open_=close,
                high=high,
                low=low,
                close=close,
                volume="10",
            )
        )
    window = candles_after_structure_reset(candles, rules, PatternSide.LONG)
    assert window[0].low == candles[12].low
    assert window[-1] is candles[-1]


def test_structure_window_for_short_starts_at_highest_strong_high():
    from pathlib import Path
    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    for i in range(30):
        if i == 12:
            low, high, close = "105", "110", "106"
        elif i in (10, 11, 13, 14):
            low, high, close = "104", "107", "105"
        else:
            low, high, close = "103", "106", "104"
        candles.append(
            make_candle(
                "ETHUSDT",
                base + timedelta(minutes=i),
                open_=close,
                high=high,
                low=low,
                close=close,
                volume="10",
            )
        )
    window = candles_after_structure_reset(candles, rules, PatternSide.SHORT)
    assert window[0].high == candles[12].high
    assert len(window) == len(candles) - 12


def test_structure_window_ignores_nearby_higher_local_low():
    """相隔不足 5 根且没有创新低的局部分形，不应覆盖有效结构低点。"""
    from pathlib import Path

    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lows = ["98", "98", "90", "98", "98", "91", "98", "98"]
    candles = [
        make_candle(
            "SOXLUSDT",
            base + timedelta(minutes=15 * i),
            open_="99",
            high="101",
            low=low,
            close="99.5",
            volume="1000",
        )
        for i, low in enumerate(lows)
    ]

    window = candles_after_structure_reset(candles, rules, PatternSide.LONG)

    assert window[0] is candles[2]


def test_structure_window_ignores_nearby_lower_local_high():
    """空头镜像：相隔不足 5 根且没有创新高的局部分形不重置结构。"""
    from pathlib import Path

    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    highs = ["102", "102", "110", "102", "102", "109", "102", "102"]
    candles = [
        make_candle(
            "SOXSUSDT",
            base + timedelta(minutes=15 * i),
            open_="101",
            high=high,
            low="99",
            close="100.5",
            volume="1000",
        )
        for i, high in enumerate(highs)
    ]

    window = candles_after_structure_reset(candles, rules, PatternSide.SHORT)

    assert window[0] is candles[2]


def test_separated_higher_low_with_intervening_high_resets_structure():
    from pathlib import Path

    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lows = ["98", "98", "90", "98", "98", "98", "98", "91", "98", "98"]
    highs = ["101", "101", "101", "101", "110", "101", "101", "101", "101", "101"]
    candles = [
        make_candle(
            "BTCUSDT",
            base + timedelta(minutes=15 * i),
            open_="99",
            high=highs[i],
            low=lows[i],
            close="99.5",
            volume="1000",
        )
        for i in range(len(lows))
    ]

    window = candles_after_structure_reset(candles, rules, PatternSide.LONG)

    assert window[0] is candles[7]


def test_separated_higher_low_without_intervening_high_keeps_structure():
    from pathlib import Path

    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    lows = ["98", "98", "90", "98", "98", "98", "98", "91", "98", "98"]
    candles = [
        make_candle(
            "BTCUSDT",
            base + timedelta(minutes=15 * i),
            open_="99",
            high="101",
            low=low,
            close="99.5",
            volume="1000",
        )
        for i, low in enumerate(lows)
    ]

    window = candles_after_structure_reset(candles, rules, PatternSide.LONG)

    assert window[0] is candles[2]


def test_separated_lower_high_with_intervening_low_resets_structure():
    from pathlib import Path

    from paper_observer.config.loader import load_rules
    from paper_observer.patterns.pivots import candles_after_structure_reset
    from paper_observer.patterns.types import PatternSide

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    highs = ["102", "102", "110", "102", "102", "102", "102", "109", "102", "102"]
    lows = ["99", "99", "99", "99", "90", "99", "99", "99", "99", "99"]
    candles = [
        make_candle(
            "ETHUSDT",
            base + timedelta(minutes=15 * i),
            open_="101",
            high=highs[i],
            low=lows[i],
            close="100.5",
            volume="1000",
        )
        for i in range(len(highs))
    ]

    window = candles_after_structure_reset(candles, rules, PatternSide.SHORT)

    assert window[0] is candles[7]
