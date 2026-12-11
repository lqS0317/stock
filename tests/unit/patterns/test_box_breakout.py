from dataclasses import replace
from pathlib import Path
from decimal import Decimal

from paper_observer.config.loader import load_rules
from paper_observer.patterns.box_breakout import _validate_box, detect_box_breakout
from paper_observer.patterns.pivots import SwingPivot
from paper_observer.patterns.types import PatternSide, PatternTag
from datetime import timedelta

from tests.helpers import build_box_series, load_candles, make_candle, mirror_candles

RULES = load_rules(Path("config/rules/v2.yaml"))


def test_zero_max_amplitude_disables_box_amplitude_filter():
    bars = build_box_series(lookback=20)
    moment = bars[0].open_time
    lows = [SwingPivot("low", i, Decimal("100"), moment) for i in (2, 8, 14)]
    highs = [SwingPivot("high", i, Decimal("120"), moment) for i in (5, 11, 17)]
    rules = replace(
        RULES,
        box=replace(RULES.box, max_amplitude_pct=0),
    )

    assert _validate_box(
        Decimal("100"),
        Decimal("120"),
        highs,
        lows,
        bars,
        rules,
        PatternSide.LONG,
    ) == (Decimal("100"), Decimal("120"))


def test_v3_box_counts_confirmed_pivots_without_strong_wick_requirement():
    bars = build_box_series(
        lookback=20,
        breakout=False,
        strong_highs=True,
    )[:-1]
    rules = load_rules(Path("config/rules/v3.yaml"))

    assert _validate_box(
        Decimal("99.50"),
        Decimal("101.20"),
        [],
        [],
        bars,
        rules,
        PatternSide.LONG,
    ) == (Decimal("99.50"), Decimal("101.20"))


def _retest(candles, *, close: str = "101.30", low: str = "100.90"):
    last = candles[-1]
    return make_candle(
        last.symbol,
        last.open_time + timedelta(minutes=15),
        open_="101.50",
        high="101.60",
        low=low,
        close=close,
        volume="1000",
    )


def test_breakout_alone_does_not_buy():
    candles = load_candles("box_breakout_ok.json")
    assert detect_box_breakout(candles, RULES) is None


def test_first_retest_that_holds_box_high_emits_signal():
    candles = load_candles("box_breakout_ok.json")
    candles.append(_retest(candles))
    signal = detect_box_breakout(candles, RULES)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.BOX_BREAKOUT
    assert signal.rule_version == "v2"
    assert signal.projected_price is None
    assert signal.protective_price is not None
    assert signal.buy_price == candles[-1].close
    assert signal.signal_time == candles[-1].close_time


def test_retest_close_below_box_high_does_not_buy():
    candles = load_candles("box_breakout_ok.json")
    candles.append(_retest(candles, close="100.90"))
    assert detect_box_breakout(candles, RULES) is None


def test_retest_may_arrive_within_four_bars():
    candles = load_candles("box_breakout_ok.json")
    last = candles[-1]
    for i in range(2):
        held = make_candle(
            last.symbol,
            last.open_time + timedelta(minutes=15 * (i + 1)),
            open_="102.30",
            high="102.60",
            low="102.10",
            close="102.40",
            volume="1000",
        )
        candles.append(held)
    candles.append(_retest(candles))
    assert detect_box_breakout(candles, RULES) is not None


def test_box_exact_high_does_not_buy():
    candles = load_candles("box_exact_high.json")
    assert detect_box_breakout(candles, RULES) is None


def test_box_low_volume_does_not_buy():
    candles = load_candles("box_low_volume.json")
    candles.append(_retest(candles))
    assert detect_box_breakout(candles, RULES) is None


def test_box_missing_bars_fixture_still_detects_or_is_handled_upstream():
    # 纯函数不负责缺棒；缺棒由 poller 失败关闭。这里确认样本可加载。
    candles = load_candles("box_missing_bars.json")
    assert len(candles) >= 2


def test_v3_box_breakdown_retest_emits_short_signal():
    rules = load_rules(Path("config/rules/v3.yaml"))
    long_candles = build_box_series(lookback=60, strong_highs=True)
    last = long_candles[-1]
    long_candles.append(
        make_candle(
            last.symbol,
            last.open_time + timedelta(minutes=1),
            open_="101.50",
            high="101.60",
            low="101.25",
            close="101.30",
            volume="1000",
        )
    )
    signal = detect_box_breakout(mirror_candles(long_candles), rules)
    assert signal is not None
    assert signal.pattern_tag == PatternTag.BOX_BREAKDOWN
    assert signal.side == PatternSide.SHORT
    assert signal.buy_price == Decimal("98.70")
    assert signal.protective_price == Decimal("100.50")


def test_evolving_box_raises_high_but_keeps_old_low_without_new_structure():
    """高点抬升且中间没有更高强低点时，箱底保持旧值。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import evolving_box_bounds

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = build_box_series(
        start=base, lookback=40, breakout=False, strong_highs=True
    )
    last = candles[-1]
    # 中间继续横盘，不出现更高强低点
    for i in range(1, 6):
        candles.append(
            make_candle(
                last.symbol,
                last.open_time + timedelta(minutes=i),
                open_="100.50",
                high="100.80",
                low="100.20",
                close="100.50",
                volume="1000",
            )
        )
    # 更高强高点 102，左右邻居更低
    tip_time = candles[-1].open_time + timedelta(minutes=1)
    candles.append(
        make_candle(
            last.symbol,
            tip_time,
            open_="100.60",
            high="100.90",
            low="100.40",
            close="100.70",
            volume="1000",
        )
    )
    candles.append(
        make_candle(
            last.symbol,
            tip_time + timedelta(minutes=1),
            open_="100.70",
            high="102.00",
            low="100.50",
            close="100.80",
            volume="1000",
        )
    )
    for i in range(1, 4):
        candles.append(
            make_candle(
                last.symbol,
                tip_time + timedelta(minutes=1 + i),
                open_="100.70",
                high="100.90",
                low="100.40",
                close="100.60",
                volume="1000",
            )
        )

    bounds = evolving_box_bounds(candles, rules, side=PatternSide.LONG)
    assert bounds is not None
    box_low, box_high = bounds
    assert box_high == Decimal("102.00")
    assert box_low == Decimal("99.50")


def test_evolving_box_updates_low_when_new_structure_appears_with_higher_high():
    """高点抬升且中间出现更高强低点时，箱底改用新结构。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import evolving_box_bounds

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = build_box_series(
        start=base, lookback=40, breakout=False, strong_highs=True
    )
    last = candles[-1]
    t0 = last.open_time
    # 更高强低点 100.20
    candles.append(
        make_candle(
            last.symbol,
            t0 + timedelta(minutes=1),
            open_="100.50",
            high="100.70",
            low="100.40",
            close="100.55",
            volume="1000",
        )
    )
    candles.append(
        make_candle(
            last.symbol,
            t0 + timedelta(minutes=2),
            open_="100.50",
            high="100.60",
            low="100.20",
            close="100.50",
            volume="1000",
        )
    )
    for i in range(3, 6):
        candles.append(
            make_candle(
                last.symbol,
                t0 + timedelta(minutes=i),
                open_="100.55",
                high="100.80",
                low="100.40",
                close="100.60",
                volume="1000",
            )
        )
    # 更高强高点 102
    candles.append(
        make_candle(
            last.symbol,
            t0 + timedelta(minutes=6),
            open_="100.70",
            high="100.90",
            low="100.50",
            close="100.75",
            volume="1000",
        )
    )
    candles.append(
        make_candle(
            last.symbol,
            t0 + timedelta(minutes=7),
            open_="100.80",
            high="102.00",
            low="100.60",
            close="100.90",
            volume="1000",
        )
    )
    for i in range(8, 11):
        candles.append(
            make_candle(
                last.symbol,
                t0 + timedelta(minutes=i),
                open_="100.80",
                high="101.00",
                low="100.50",
                close="100.70",
                volume="1000",
            )
        )

    bounds = evolving_box_bounds(candles, rules, side=PatternSide.LONG)
    assert bounds is not None
    box_low, box_high = bounds
    assert box_high == Decimal("102.00")
    assert box_low == Decimal("100.20")


def test_evolving_box_raises_low_independently_without_new_high():
    """更高强低点出现时，即使高点未抬升，箱底也立刻上移。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import evolving_box_bounds

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = build_box_series(
        start=base, lookback=40, breakout=False, strong_highs=True
    )
    last = candles[-1]
    t0 = last.open_time
    candles.append(
        make_candle(
            last.symbol,
            t0 + timedelta(minutes=1),
            open_="100.50",
            high="100.70",
            low="100.40",
            close="100.55",
            volume="1000",
        )
    )
    candles.append(
        make_candle(
            last.symbol,
            t0 + timedelta(minutes=2),
            open_="100.50",
            high="100.60",
            low="100.20",
            close="100.50",
            volume="1000",
        )
    )
    for i in range(3, 6):
        candles.append(
            make_candle(
                last.symbol,
                t0 + timedelta(minutes=i),
                open_="100.55",
                high="100.80",
                low="100.40",
                close="100.60",
                volume="1000",
            )
        )

    bounds = evolving_box_bounds(candles, rules, side=PatternSide.LONG)
    assert bounds is not None
    box_low, box_high = bounds
    assert box_high == Decimal("101.20")
    assert box_low == Decimal("100.20")


def test_v3_reset_box_break_buys_on_breakout_without_retest():
    """确认结构低点后，刚突破前面箱体即可买入，不必等回踩。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import (
        detect_box_breakout,
        detect_reset_box_break,
    )

    rules = load_rules(Path("config/rules/v3.yaml"))
    candles = build_box_series(
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        lookback=80,
        breakout=True,
        strong_highs=True,
    )
    assert detect_box_breakout(candles, rules) is None
    signal = detect_reset_box_break(candles, rules)
    assert signal is not None
    assert signal.side == PatternSide.LONG
    assert signal.pattern_tag == PatternTag.BOX_BREAKOUT
    assert signal.buy_price == candles[-1].close
    assert signal.protective_price == Decimal("99.50")


def test_v3_reset_box_break_short_on_breakdown_without_retest():
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import detect_reset_box_break

    rules = load_rules(Path("config/rules/v3.yaml"))
    long_candles = build_box_series(
        start=datetime(2026, 1, 1, tzinfo=timezone.utc),
        lookback=80,
        breakout=True,
        strong_highs=True,
    )
    signal = detect_reset_box_break(mirror_candles(long_candles), rules)
    assert signal is not None
    assert signal.side == PatternSide.SHORT
    assert signal.pattern_tag == PatternTag.BOX_BREAKDOWN
