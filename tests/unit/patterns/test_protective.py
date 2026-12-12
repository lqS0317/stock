from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.protective import (
    advance_protective_price,
    profit_step_protective_price,
    resolve_protective_price,
)
from paper_observer.patterns.types import PatternSide
from tests.helpers import build_box_series, make_candle

RULES = load_rules(Path("config/rules/v1.yaml"))


def test_box_breakout_protective_price_is_the_box_low():
    candles = build_box_series()
    assert resolve_protective_price(candles, RULES) == Decimal("99.50")


def test_shifted_window_without_three_lows_has_no_new_protective_price():
    candles = build_box_series()
    last = candles[-1]
    held = make_candle(
        last.symbol,
        last.open_time + timedelta(minutes=15),
        open_="101.20",
        high="101.40",
        low="100.90",
        close="101.10",
        volume="1000",
    )
    # 窗口滑走一个低点后，本根之前认不出新箱体；调用方应保留已记下的保护价。
    assert resolve_protective_price(candles + [held], RULES) is None


def test_initial_protective_price_must_be_below_buy_price():
    assert advance_protective_price(
        current=None,
        candidate=Decimal("101"),
        buy_price=Decimal("100"),
    ) is None
    assert advance_protective_price(
        current=None,
        candidate=Decimal("99"),
        buy_price=Decimal("100"),
    ) == Decimal("99")


def test_existing_protective_price_can_only_move_up():
    assert advance_protective_price(
        current=Decimal("99"),
        candidate=Decimal("98"),
        buy_price=Decimal("100"),
    ) == Decimal("99")
    assert advance_protective_price(
        current=Decimal("99"),
        candidate=Decimal("102"),
        buy_price=Decimal("100"),
    ) == Decimal("102")


def test_short_protective_price_starts_above_entry_and_only_moves_down():
    assert advance_protective_price(
        current=None,
        candidate=Decimal("105"),
        buy_price=Decimal("100"),
        side=PatternSide.SHORT,
    ) == Decimal("105")
    assert advance_protective_price(
        current=None,
        candidate=Decimal("99"),
        buy_price=Decimal("100"),
        side=PatternSide.SHORT,
    ) is None
    assert advance_protective_price(
        current=Decimal("105"),
        candidate=Decimal("106"),
        buy_price=Decimal("100"),
        side=PatternSide.SHORT,
    ) == Decimal("105")
    assert advance_protective_price(
        current=Decimal("105"),
        candidate=Decimal("103"),
        buy_price=Decimal("100"),
        side=PatternSide.SHORT,
    ) == Decimal("103")


def test_long_profit_step_locks_entry_only_after_two_percent():
    assert profit_step_protective_price(
        buy_price=Decimal("100"),
        latest_price=Decimal("101.99"),
        side=PatternSide.LONG,
    ) is None
    assert profit_step_protective_price(
        buy_price=Decimal("100"),
        latest_price=Decimal("102"),
        side=PatternSide.LONG,
    ) == Decimal("100")
    assert profit_step_protective_price(
        buy_price=Decimal("100"),
        latest_price=Decimal("104"),
        side=PatternSide.LONG,
    ) == Decimal("100")


def test_short_profit_step_locks_entry_only_after_two_percent():
    assert profit_step_protective_price(
        buy_price=Decimal("100"),
        latest_price=Decimal("98.01"),
        side=PatternSide.SHORT,
    ) is None
    assert profit_step_protective_price(
        buy_price=Decimal("100"),
        latest_price=Decimal("98"),
        side=PatternSide.SHORT,
    ) == Decimal("100")
    assert profit_step_protective_price(
        buy_price=Decimal("100"),
        latest_price=Decimal("96"),
        side=PatternSide.SHORT,
    ) == Decimal("100")


def test_v3_intermediate_higher_low_does_not_raise_protective_without_new_structure():
    """中间更高强低点单独出现时，不抬保护价。"""
    from datetime import datetime, timezone

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = build_box_series(
        start=base, lookback=40, breakout=True, strong_highs=True
    )
    # 突破后的回踩买入棒
    last = candles[-1]
    candles.append(
        make_candle(
            last.symbol,
            last.open_time + timedelta(minutes=5),
            open_="101.20",
            high="101.40",
            low="100.95",
            close="101.30",
            volume="1000",
        )
    )
    # 再走出一个更高强低点，但没有新的箱体/高低点确认结构
    tip = candles[-1].open_time
    candles.append(
        make_candle(
            last.symbol,
            tip + timedelta(minutes=5),
            open_="101.20",
            high="101.50",
            low="101.00",
            close="101.30",
            volume="1000",
        )
    )
    candles.append(
        make_candle(
            last.symbol,
            tip + timedelta(minutes=10),
            open_="101.20",
            high="101.35",
            low="100.80",
            close="101.10",
            volume="1000",
        )
    )
    for i in range(1, 4):
        candles.append(
            make_candle(
                last.symbol,
                tip + timedelta(minutes=10 + 5 * i),
                open_="101.20",
                high="101.60",
                low="101.05",
                close="101.40",
                volume="1000",
            )
        )
    # v3：没有新结构时不应给出可抬升的候选（调用方保留开仓箱底）
    assert resolve_protective_price(
        candles, rules, pattern_tag="box_breakout", side=PatternSide.LONG
    ) is None
