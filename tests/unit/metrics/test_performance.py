from datetime import datetime, timedelta, timezone
from decimal import Decimal

from paper_observer.journal.models import SimulatedBuy
from paper_observer.metrics.performance import compute_metrics
from tests.helpers import make_candle


def _buy(entry: datetime) -> SimulatedBuy:
    return SimulatedBuy(
        id=1,
        symbol="BTCUSDT",
        pattern_tag="box_breakout",
        buy_price=Decimal("100"),
        projected_price=None,
        entry_time=entry,
        rule_version="v1",
        status="open",
        created_at=entry,
    )


def test_metrics_from_closed_candles_ignore_forming():
    entry = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
    c1 = make_candle(
        "BTCUSDT",
        entry,
        open_="100",
        high="110",
        low="95",
        close="105",
        volume="1",
    )
    forming_open = entry + timedelta(minutes=15)
    forming = make_candle(
        "BTCUSDT",
        forming_open,
        open_="105",
        high="200",
        low="50",
        close="150",
        volume="1",
    )
    now = forming.close_time - timedelta(seconds=5)
    metrics = compute_metrics(_buy(entry), [c1, forming], now=now)
    assert abs(metrics.floating_change_pct - 5.0) < 1e-9
    assert abs(metrics.max_gain_pct - 10.0) < 1e-9
    assert abs(metrics.max_drawdown_pct - (-5.0)) < 1e-9
    assert metrics.hold_duration_seconds > 0


def test_short_metrics_invert_price_change_and_extremes():
    entry = datetime(2026, 3, 1, tzinfo=timezone.utc)
    buy = _buy(entry)
    buy = SimulatedBuy(**{**buy.__dict__, "side": "short"})
    candle = make_candle(
        "BTCUSDT",
        entry,
        open_="100",
        high="110",
        low="90",
        close="95",
        volume="1",
    )
    metrics = compute_metrics(buy, [candle], now=candle.close_time)
    assert metrics.floating_change_pct == 5.0
    assert metrics.max_gain_pct == 10.0
    assert metrics.max_drawdown_pct == -10.0
