from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.higher_high import detect_higher_high
from paper_observer.patterns.types import PatternTag
from tests.helpers import load_candles, make_candle
from datetime import timedelta

RULES = load_rules(Path("config/rules/v1.yaml"))


def test_confirm_only_does_not_buy():
    candles = load_candles("hh_confirm_only.json")
    assert detect_higher_high(candles, RULES) is None


def test_pullback_mid_buys_with_projected():
    candles = load_candles("hh_pullback_mid.json")
    signal = detect_higher_high(candles, RULES)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.HIGHER_HIGH
    assert signal.projected_price is not None
    assert signal.buy_price == candles[-1].close
    assert signal.signal_time == candles[-1].close_time
    assert signal.rule_version == "v1"


def test_historical_band_touch_is_not_a_buy():
    candles = load_candles("hh_pullback_mid.json")
    last = candles[-1]
    stayed = make_candle(
        last.symbol,
        last.open_time + timedelta(minutes=15),
        open_=str(last.close),
        high=str(last.high),
        low=str(last.low),
        close=str(last.close),
        volume=str(last.volume),
    )
    assert detect_higher_high(candles + [stayed], RULES) is None


def test_band_low_edge_inclusive():
    candles = load_candles("hh_band_low.json")
    signal = detect_higher_high(candles, RULES)
    assert signal is not None
    assert signal.buy_price == candles[-1].close


def test_band_high_edge_inclusive():
    candles = load_candles("hh_band_high.json")
    signal = detect_higher_high(candles, RULES)
    assert signal is not None


def test_outside_band_no_buy():
    candles = load_candles("hh_outside_band.json")
    assert detect_higher_high(candles, RULES) is None
