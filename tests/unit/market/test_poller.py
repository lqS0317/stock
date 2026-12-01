from datetime import datetime, timedelta, timezone

from paper_observer.market.poller import (
    drop_forming_candles,
    has_missing_bars,
    require_closed_contiguous,
)
from tests.helpers import make_candle


def _series(n: int = 5, *, gap_at: int | None = None):
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    out = []
    offset = 0
    for i in range(n):
        if gap_at is not None and i == gap_at:
            offset += 1  # skip one slot
        t = base + timedelta(minutes=15 * (i + offset))
        out.append(
            make_candle(
                "BTCUSDT",
                t,
                open_="100",
                high="101",
                low="99",
                close="100.5",
                volume="10",
            )
        )
    return out


def test_drop_forming_candles_removes_future_close():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    closed = make_candle("BTCUSDT", base, open_="1", high="2", low="1", close="1.5", volume="1")
    forming_open = base + timedelta(minutes=15)
    forming = make_candle(
        "BTCUSDT", forming_open, open_="1", high="2", low="1", close="1.5", volume="1"
    )
    now = forming.close_time - timedelta(seconds=1)
    result = drop_forming_candles([closed, forming], now=now)
    assert result == [closed]


def test_has_missing_bars_detects_gap():
    candles = _series(4, gap_at=2)
    assert has_missing_bars(candles) is True


def test_require_closed_contiguous_fail_closed_on_gap():
    candles = _series(4, gap_at=2)
    now = candles[-1].close_time + timedelta(seconds=1)
    assert require_closed_contiguous(candles, now=now) is None
