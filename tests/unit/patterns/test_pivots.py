from datetime import datetime, timedelta, timezone

from paper_observer.patterns.pivots import extract_pivot_highs, extract_pivot_lows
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
