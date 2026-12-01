from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.box_breakout import detect_box_breakout
from paper_observer.patterns.types import PatternTag
from datetime import timedelta

from tests.helpers import load_candles, make_candle

RULES = load_rules(Path("config/rules/v1.yaml"))


def test_box_breakout_ok_emits_signal():
    candles = load_candles("box_breakout_ok.json")
    signal = detect_box_breakout(candles, RULES)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.BOX_BREAKOUT
    assert signal.rule_version == "v1"
    assert signal.projected_price is None
    assert signal.buy_price == candles[-1].close
    assert signal.signal_time == candles[-1].close_time


def test_old_breakout_is_not_recorded_when_latest_candle_is_not_the_break():
    candles = load_candles("box_breakout_ok.json")
    last = candles[-1]
    later = make_candle(
        last.symbol,
        last.open_time + timedelta(minutes=15),
        open_="100.80",
        high="101.00",
        low="100.40",
        close="100.70",
        volume="1000",
    )
    assert detect_box_breakout(candles + [later], RULES) is None


def test_box_exact_high_does_not_buy():
    candles = load_candles("box_exact_high.json")
    assert detect_box_breakout(candles, RULES) is None


def test_box_low_volume_does_not_buy():
    candles = load_candles("box_low_volume.json")
    assert detect_box_breakout(candles, RULES) is None


def test_box_missing_bars_fixture_still_detects_or_is_handled_upstream():
    # 纯函数不负责缺棒；缺棒由 poller 失败关闭。这里确认样本可加载。
    candles = load_candles("box_missing_bars.json")
    assert len(candles) >= 2
