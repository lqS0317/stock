from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.protective import resolve_protective_price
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
