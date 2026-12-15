from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.market.trading_client import InsufficientMarginError
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.scheduler.runner import (
    InsufficientBalanceGuard,
    _maybe_sell,
    open_quote_usdt,
    process_symbol_candles,
    schedule_loop,
)
from tests.helpers import make_candle


def test_open_quote_scales_for_strong_structure():
    config = load_config("config/local.example.yaml")
    base = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("100"),
        projected_price=None,
        signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        rule_version="v3",
        side=PatternSide.LONG,
    )
    strong = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.HIGHER_HIGH,
        buy_price=Decimal("100"),
        projected_price=None,
        signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        rule_version="v3",
        side=PatternSide.LONG,
        strong_structure=True,
    )
    assert config.strong_structure_quote_multiple == Decimal("1.5")
    assert open_quote_usdt(config, base) == Decimal("100")
    assert open_quote_usdt(config, strong) == Decimal("150")


@pytest.mark.parametrize(
    ("side", "stop", "strong", "expected_quote"),
    [
        (PatternSide.LONG, "0.13455", True, "150"),
        (PatternSide.SHORT, "0.18955", False, "100"),
    ],
)
def test_paper_open_uses_fixed_quote_with_wide_initial_stop(
    tmp_path, monkeypatch, side, stop, strong, expected_quote
):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    settings = tmp_path / "local.yaml"
    # 老配置即使残留该字段，也不能再据此缩仓。
    settings.write_text(f"{example}\npaper_risk_budget_usdt: 2\n", encoding="utf-8")
    config = load_config(settings)
    conn = store.connect(config.database_url)
    candle = make_candle(
        "ATUSDT",
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        open_="0.16000",
        high="0.16300",
        low="0.15900",
        close="0.16205",
        volume="1000",
    )
    signal = PatternSignal(
        symbol=candle.symbol,
        pattern_tag=PatternTag.BOX_BREAKOUT if side == PatternSide.LONG else PatternTag.BOX_BREAKDOWN,
        buy_price=candle.close,
        projected_price=None,
        signal_time=candle.close_time,
        rule_version="v3",
        protective_price=Decimal(stop),
        side=side,
        strong_structure=strong,
    )
    monkeypatch.setattr(
        "paper_observer.scheduler.runner.detect_signals",
        lambda *_args, **_kwargs: [signal],
    )

    now = candle.close_time + timedelta(seconds=1)
    inserted = process_symbol_candles(conn, config, [candle], now=now)
    assert len(inserted) == 1
    assert process_symbol_candles(conn, config, [candle], now=now) == []
    (buy,) = store.list_buys(conn)
    assert buy.protective_price == signal.protective_price
    assert buy.quote_usdt == Decimal(expected_quote)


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
    notifier.notify.assert_called_once_with(
        "live open paused for 10 minutes: insufficient USDT margin"
    )
    assert store.list_buys(conn) == []


def test_live_open_sends_trade_notification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    config = load_config("config/local.example.yaml")
    conn = store.connect(tmp_path / "open-notify.db")
    store.init_db(conn)
    opened_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candle = make_candle(
        "BTCUSDT",
        opened_at,
        open_="100",
        high="102",
        low="99",
        close="101",
        volume="1000",
    )
    signal = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("101"),
        projected_price=None,
        signal_time=candle.close_time,
        rule_version="v3",
        protective_price=Decimal("99"),
        side=PatternSide.LONG,
    )
    monkeypatch.setattr(
        "paper_observer.scheduler.runner.detect_signals",
        lambda *_args, **_kwargs: [signal],
    )
    monkeypatch.setattr(
        "paper_observer.scheduler.runner._save_metrics",
        lambda *_args, **_kwargs: None,
    )
    opened = SimpleNamespace(
        buy=SimpleNamespace(id=12, side="long"),
        fill_price=Decimal("101.2"),
        quantity=Decimal("0.5"),
    )
    live = MagicMock()
    live.open_with_stop.return_value = opened
    notifier = MagicMock()

    inserted = process_symbol_candles(
        conn,
        config,
        [candle],
        now=candle.close_time + timedelta(seconds=1),
        live=live,
        notifier=notifier,
    )

    assert inserted == [12]
    notifier.notify.assert_called_once_with(
        "live opened BTCUSDT long price=101.2 qty=0.5 stop=99"
    )


def test_live_closed_position_sends_trade_notification(
    monkeypatch: pytest.MonkeyPatch,
):
    config = load_config("config/local.example.yaml")
    opened_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candle = make_candle(
        "BTCUSDT",
        opened_at + timedelta(minutes=15),
        open_="101",
        high="102",
        low="100",
        close="100.5",
        volume="1000",
    )
    buy = SimpleNamespace(
        id=7,
        symbol="BTCUSDT",
        side="long",
        entry_time=opened_at,
        stop_order_id=None,
    )
    live = MagicMock()
    live.position_flat.return_value = True
    notifier = MagicMock()
    close_buy = MagicMock()
    monkeypatch.setattr(
        "paper_observer.scheduler.runner.journal_store.close_simulated_buy",
        close_buy,
    )

    assert _maybe_sell(
        MagicMock(),
        buy,
        [candle],
        config,
        live=live,
        notifier=notifier,
    )

    notifier.notify.assert_called_once_with(
        "live position closed BTCUSDT long detected_price=100.5"
    )
