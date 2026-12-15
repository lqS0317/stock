from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from paper_observer.config.loader import load_config, load_rules
from paper_observer.journal import store
from paper_observer.patterns.higher_high import detect_higher_high, detect_lower_low
from paper_observer.patterns.reclaim import detect_reset_reclaim
from paper_observer.patterns.types import PatternSide, PatternTag
from paper_observer.scheduler.runner import _scan_symbols, detect_signals
from tests.helpers import (
    build_box_series, build_higher_high_reversal_series, make_candle, mirror_candles,
)
from tests.unit.patterns.test_reclaim import build_formed_downtrend_then_break


@pytest.fixture
def hourly_config():
    return replace(
        load_config("config/local.example.yaml"),
        rules=load_rules(Path("config/rules/v3-1h-15m.yaml")),
    )


def _as_hourly(bars):
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    return [
        replace(bar, open_time=base + timedelta(hours=i),
                close_time=base + timedelta(hours=i + 1, milliseconds=-1),
                volume=bar.volume * 4)
        for i, bar in enumerate(bars)
    ]


def _hourly_box():
    return _as_hourly(build_box_series(lookback=24, strong_highs=True)[:-1])


def _retime_entries(bars, first):
    return [
        replace(bar, open_time=first + timedelta(minutes=15 * i),
                close_time=first + timedelta(minutes=15 * (i + 1), milliseconds=-1))
        for i, bar in enumerate(bars)
    ]


def _entry_series(hour):
    return [
        make_candle(
            "BTCUSDT", hour + timedelta(minutes=15 * i),
            open_="100.60", high="101.80", low="100.40", close=close, volume=vol,
        )
        for i, (close, vol) in zip(
            (-1, 0, 1, 2), (("100.60", "1000"), ("100.60", "1000"),
                            ("101.50", "1300"), ("101.60", "1300"))
        )
    ]


@pytest.mark.parametrize("side", [PatternSide.LONG, PatternSide.SHORT])
def test_hourly_box_uses_15m_crossing_and_volume(side, hourly_config):
    config = hourly_config
    hourly = _hourly_box()
    bars = _entry_series(hourly[-1].close_time + timedelta(milliseconds=1))
    expected_stop = Decimal("99.50")
    expected_tag = PatternTag.BOX_BREAKOUT
    if side == PatternSide.SHORT:
        hourly = mirror_candles(hourly)
        bars = mirror_candles(bars)
        expected_stop = hourly[2].high
        expected_tag = PatternTag.BOX_BREAKDOWN

    assert detect_signals(bars[:2], config, htf_candles=hourly) == []
    signals = detect_signals(bars[:3], config, htf_candles=hourly)
    (signal,) = signals
    assert signal.side == side
    assert signal.pattern_tag == expected_tag
    assert signal.buy_price == bars[2].close
    assert signal.signal_time == bars[2].close_time
    assert signal.protective_price == expected_stop
    assert detect_signals(bars, config, htf_candles=hourly) == []
    weak_entry = replace(bars[2], volume=Decimal("1000"))
    assert detect_signals([*bars[:2], weak_entry], config, htf_candles=hourly) == []
    assert detect_signals(bars[:3], config, htf_candles=hourly[:-1]) == []
    assert detect_signals(bars[:3], config, htf_candles=hourly[:4] + hourly[5:]) == []
    assert detect_signals(bars[:3], config) == []


def test_co_closing_hour_does_not_change_box_for_entry(hourly_config):
    config = hourly_config
    hourly = _hourly_box()
    hour = hourly[-1].close_time + timedelta(milliseconds=1)
    bars = _retime_entries(_entry_series(hour)[:3], hour + timedelta(minutes=15))
    co_closing = replace(
        bars[-1], open_time=hour, close=Decimal("101.50"), volume=Decimal("5200")
    )
    expected = detect_signals(bars, config, htf_candles=hourly)
    assert len(expected) == 1
    assert detect_signals(bars, config, htf_candles=hourly + [co_closing]) == expected


def test_hourly_scanner_does_not_reopen_pre_start_entries(hourly_config):
    hourly = _hourly_box()
    bars = _entry_series(hourly[-1].close_time + timedelta(milliseconds=1))[:3]
    stale = replace(hourly_config, entries_after=bars[-1].close_time)
    fresh = replace(hourly_config, entries_after=bars[-1].open_time)

    assert detect_signals(bars, stale, htf_candles=hourly) == []
    assert len(detect_signals(bars, fresh, htf_candles=hourly)) == 1


def test_hourly_reclaim_uses_entry_time_and_preserves_left_protection(hourly_config):
    rules = hourly_config.rules
    original = build_formed_downtrend_then_break()
    hourly = _as_hourly(original[:-2])
    entry = _retime_entries(original[-2:], hourly[-1].close_time + timedelta(milliseconds=1))
    signal = detect_reset_reclaim(hourly, rules, entry_candles=entry)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.RANGE_BREAKOUT
    assert signal.signal_time == entry[-1].close_time
    assert signal.protective_price == Decimal("45.00")


@pytest.mark.parametrize("side", [PatternSide.LONG, PatternSide.SHORT])
def test_hourly_trend_confirms_before_15m_pullback(side, hourly_config):
    rules = hourly_config.rules
    original = build_higher_high_reversal_series()
    # Give the v2 fixture's ordinary pivots the rejecting wicks required by v3.
    for i, body in [(2, "104"), (5, "106"), (8, "106"),
                    (11, "108"), (14, "108"), (17, "111")]:
        original[i] = replace(original[i], open=Decimal(body), close=Decimal(body))
    hourly = _as_hourly(original[:-2])
    end = hourly[-1].close_time + timedelta(milliseconds=1)
    entry = _retime_entries(original[-2:], end)
    detector = detect_higher_high
    if side == PatternSide.SHORT:
        detector = detect_lower_low
        hourly = mirror_candles(hourly)
        entry = mirror_candles(entry)
    signal = detector(hourly, rules, entry_candles=entry)
    assert signal is not None
    assert signal.side == side
    assert signal.signal_time == entry[-1].close_time
    assert detector(hourly, rules, entry_candles=_retime_entries(
        entry, end - timedelta(minutes=15)
    )) is None


def test_hourly_scanner_fetches_both_intervals_and_persists_15m_entry(hourly_config):
    config = hourly_config
    hourly = _hourly_box()
    bars = _entry_series(hourly[-1].close_time + timedelta(milliseconds=1))[:3]
    received = []

    class Client:
        def fetch_klines(self, symbol, *, interval, limit):
            received.append(interval)
            return bars if interval == "15m" else hourly

    with store.connect(config.database_url) as conn:
        assert _scan_symbols(conn, config, Client(), ["BTCUSDT"]) == 1
        assert received == ["15m", "1h"]
        (buy,) = store.list_buys(conn)
    assert buy.entry_time == bars[-1].close_time
    assert buy.buy_price == bars[-1].close
    assert buy.protective_price == Decimal("99.50")
