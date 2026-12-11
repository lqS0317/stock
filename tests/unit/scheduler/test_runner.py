from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.market.trading_client import InsufficientMarginError
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.scheduler.runner import (
    InsufficientBalanceGuard,
    process_symbol_candles,
    schedule_loop,
)
from tests.helpers import make_candle


def test_schedule_loop_continues_after_cycle_failure():
    config = MagicMock()
    config.poll_interval_seconds = 1
    calls = 0

    def run_cycle(_config):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary failure")

    def sleeper(_seconds):
        if calls >= 2:
            raise StopIteration

    with pytest.raises(StopIteration):
        schedule_loop(config, run_cycle=run_cycle, sleeper=sleeper)

    assert calls == 2


def test_insufficient_balance_guard_blocks_for_ten_minutes():
    now = [100.0]
    guard = InsufficientBalanceGuard(clock=lambda: now[0])

    assert guard.is_blocked() is False
    assert guard.block() is True
    assert guard.is_blocked() is True
    assert guard.block() is False

    now[0] += 599
    assert guard.is_blocked() is True
    now[0] += 1
    assert guard.is_blocked() is False


def test_insufficient_balance_notifies_once_and_skips_following_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    config = load_config("config/local.example.yaml")
    conn = store.connect(tmp_path / "balance.db")
    store.init_db(conn)
    opened_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        make_candle(
            "BTCUSDT",
            opened_at,
            open_="100",
            high="102",
            low="99",
            close="101",
            volume="1000",
        )
    ]
    signal = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("101"),
        projected_price=None,
        signal_time=candles[0].close_time,
        rule_version="v3",
        protective_price=Decimal("99"),
        side=PatternSide.LONG,
    )
    monkeypatch.setattr(
        "paper_observer.scheduler.runner.detect_signals",
        lambda *_args, **_kwargs: [signal],
    )
    live = MagicMock()
    live.open_with_stop.side_effect = InsufficientMarginError()
    notifier = MagicMock()
    guard = InsufficientBalanceGuard(clock=lambda: 100.0)

    for _ in range(2):
        assert process_symbol_candles(
            conn,
            config,
            candles,
            now=candles[0].close_time + timedelta(seconds=1),
            live=live,
            notifier=notifier,
            balance_guard=guard,
        ) == []

    live.open_with_stop.assert_called_once()
    notifier.notify_failure.assert_called_once_with(
        "live open paused for 10 minutes: insufficient USDT margin"
    )
    assert store.list_buys(conn) == []
