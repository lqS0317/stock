from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.higher_high import (
    detect_higher_high,
    detect_lower_low,
    is_strong_trend,
)
from paper_observer.patterns.types import PatternSide, PatternTag
from tests.helpers import (
    build_box_series,
    build_higher_high_reversal_series,
    build_lower_low_reversal_series,
    make_candle,
)
from datetime import datetime, timedelta, timezone
from decimal import Decimal

RULES = load_rules(Path("config/rules/v2.yaml"))
V3_RULES = load_rules(Path("config/rules/v3.yaml"))


def _build_nvda_stale_high_series():
    """NVDA 2026-12-08：新高 134.81 形成后，旧突破结构不得再触发。"""
    rows = [
        ("130.29000", "131.04000", "130.18000", "130.99000", "41629.52"),
        ("131.00000", "131.16000", "130.52000", "131.04000", "41721.57"),
        ("131.05000", "131.40000", "130.86000", "130.88000", "31065.59"),
        ("130.88000", "131.05000", "130.21000", "130.41000", "102759.22"),
        ("130.42000", "131.10000", "130.18000", "130.87000", "72669.30"),
        ("130.87000", "131.13000", "130.46000", "130.69000", "41418.67"),
        ("130.69000", "131.10000", "130.47000", "131.05000", "30601.11"),
        ("131.05000", "131.60000", "130.86000", "131.37000", "39232.40"),
        ("131.37000", "132.81000", "131.22000", "132.62000", "170277.77"),
        ("132.62000", "133.54000", "132.00000", "133.13000", "204677.85"),
        ("133.12000", "133.85000", "133.11000", "133.26000", "148507.03"),
        ("133.25000", "133.30000", "132.66000", "133.07000", "97102.11"),
        ("133.07000", "133.85000", "133.00000", "133.30000", "114030.99"),
        ("133.30000", "133.40000", "132.52000", "133.40000", "80524.84"),
        ("133.39000", "134.06000", "133.38000", "133.76000", "66251.00"),
        ("133.76000", "133.90000", "133.21000", "133.22000", "33510.07"),
        ("133.22000", "133.50000", "132.84000", "132.88000", "41938.99"),
        ("132.89000", "133.20000", "132.61000", "132.75000", "48224.80"),
        ("132.76000", "133.21000", "132.70000", "133.04000", "41457.19"),
        ("133.04000", "133.37000", "133.04000", "133.10000", "23818.74"),
        ("133.09000", "133.60000", "133.08000", "133.46000", "34636.42"),
        ("133.46000", "133.55000", "133.11000", "133.15000", "21948.58"),
        ("133.16000", "133.39000", "133.01000", "133.30000", "28475.94"),
        ("133.31000", "133.62000", "133.19000", "133.56000", "26622.62"),
        ("133.56000", "133.77000", "133.43000", "133.71000", "43177.75"),
        ("133.71000", "133.94000", "133.51000", "133.91000", "31627.89"),
        ("133.92000", "134.42000", "133.89000", "134.26000", "100083.49"),
        ("134.25000", "134.27000", "133.94000", "134.24000", "33768.09"),
        ("134.23000", "134.81000", "134.05000", "134.70000", "176017.77"),
        ("134.70000", "134.71000", "134.17000", "134.25000", "90778.20"),
        ("134.26000", "134.32000", "134.03000", "134.16000", "35008.95"),
        ("134.16000", "134.31000", "133.83000", "133.92000", "44155.75"),
        ("133.92000", "134.11000", "133.38000", "133.63000", "77689.02"),
        ("133.63000", "133.75000", "133.43000", "133.52000", "28141.51"),
        ("133.52000", "133.62000", "133.26000", "133.33000", "32460.96"),
        ("133.34000", "133.69000", "133.25000", "133.57000", "32294.43"),
        ("133.57000", "134.63000", "133.42000", "134.34000", "198345.24"),
    ]
    base = datetime(2026, 12, 8, 8, 0, tzinfo=timezone.utc)
    return [
        make_candle(
            "NVDAUSDT",
            base + timedelta(minutes=15 * i),
            open_=open_,
            high=high,
            low=low,
            close=close,
            volume=volume,
        )
        for i, (open_, high, low, close, volume) in enumerate(rows)
    ]


def test_rules_require_three_rising_swing_highs_and_lows():
    assert RULES.higher_high.min_swing_highs == 3
    assert RULES.higher_high.min_swing_lows == 3


def test_v3_uses_15m_execution_without_htf_filter():
    rules = load_rules(Path("config/rules/v3.yaml"))
    assert rules.interval == "15m"
    assert rules.filter_interval == ""
    assert rules.enable_reset_box_break is True
    assert rules.min_protective_distance_pct == 0.3
    assert rules.max_protective_distance_pct == 0
    assert rules.higher_high.lookback == 60
    assert rules.box.lookback == 60
    assert rules.box.min_lookback == 20
    assert rules.structure_reset_lookback == 120
    assert rules.box.min_valid_highs == 3
    assert rules.box.max_amplitude_pct == 0
    assert rules.box.volume_multiple == 1.2
    assert rules.pivot.min_wick_ratio == Decimal("0.25")
    assert rules.reclaim.min_wave_leg_bars == 5
    assert rules.reclaim.min_bounce_pct == 0.4
    assert rules.box.retest_max_bars == 6


def test_flat_box_is_not_a_strong_trend_and_rising_swings_are():
    rules = load_rules(Path("config/rules/v2.yaml"))
    assert is_strong_trend(
        build_higher_high_reversal_series(), rules, PatternSide.LONG
    ) is True
    assert is_strong_trend(
        build_box_series(lookback=40, breakout=True, strong_highs=True),
        rules,
        PatternSide.LONG,
    ) is False


def test_touching_latest_swing_low_without_reversal_does_not_buy():
    candles = build_higher_high_reversal_series(include_reversal=False)
    assert detect_higher_high(candles, RULES) is None


def test_pullback_then_reversal_buys_at_reversal_close():
    candles = build_higher_high_reversal_series()
    signal = detect_higher_high(candles, RULES)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.HIGHER_HIGH
    assert signal.projected_price == Decimal("104")
    assert signal.protective_price == Decimal("104")
    assert signal.buy_price == candles[-1].close
    assert signal.signal_time == candles[-1].close_time
    assert signal.rule_version == "v2"
    assert signal.strong_structure is True


def test_historical_reversal_is_not_recorded_again():
    candles = build_higher_high_reversal_series()
    last = candles[-1]
    stayed = make_candle(
        last.symbol,
        last.open_time + timedelta(minutes=15),
        open_=str(last.close),
        high="106.80",
        low="105.80",
        close="106.20",
        volume=str(last.volume),
    )
    assert detect_higher_high(candles + [stayed], RULES) is None


def test_reversal_close_only_checks_pullback_close_not_wick():
    candles = build_higher_high_reversal_series()
    last = candles[-1]
    # 回踩棒 close=104.50, high=105.50；只看收盘价，超过 104.50 即确认，不要求过上影线 105.50。
    candles[-1] = make_candle(
        last.symbol,
        last.open_time,
        open_="104.50",
        high="105.40",
        low="104.20",
        close="105.40",
        volume="1000",
    )
    assert detect_higher_high(candles, RULES) is not None

    candles[-1] = make_candle(
        last.symbol,
        last.open_time,
        open_="104.50",
        high="105.80",
        low="104.20",
        close="104.50",
        volume="1000",
    )
    assert detect_higher_high(candles, RULES) is None


def test_lower_lows_rally_then_turn_down_emits_short_signal():
    candles = build_lower_low_reversal_series()
    signal = detect_lower_low(candles, RULES)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.LOWER_LOW
    assert signal.side == PatternSide.SHORT
    assert signal.buy_price == Decimal("94.00")
    assert signal.projected_price == Decimal("96")
    assert signal.protective_price == Decimal("96")


def test_v3_newer_ordinary_high_invalidates_old_long_setup():
    candles = _build_nvda_stale_high_series()

    assert detect_higher_high(candles, V3_RULES) is None


def test_v3_newer_ordinary_low_invalidates_old_short_setup():
    from tests.helpers import mirror_candles

    candles = mirror_candles(_build_nvda_stale_high_series())
    rally = candles[-2]
    candles[-2] = make_candle(
        rally.symbol,
        rally.open_time,
        open_=str(rally.open),
        high="66.90",
        low=str(rally.low),
        close=str(rally.close),
        volume=str(rally.volume),
    )

    assert detect_lower_low(candles, V3_RULES) is None
