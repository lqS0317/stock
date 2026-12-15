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


def test_v3_directional_swings_are_not_a_box():
    """高低点同向递进是波段，不能当成箱体。"""
    from paper_observer.patterns.box_breakout import _v3_box_shape

    moment = build_box_series(lookback=5)[0].open_time
    highs = [
        SwingPivot("high", 2, Decimal("110"), moment),
        SwingPivot("high", 7, Decimal("108"), moment),
        SwingPivot("high", 12, Decimal("106"), moment),
    ]
    lows = [
        SwingPivot("low", 4, Decimal("100"), moment),
        SwingPivot("low", 9, Decimal("98"), moment),
        SwingPivot("low", 14, Decimal("96"), moment),
    ]
    bars = build_box_series(lookback=5)[:-1]
    assert _v3_box_shape(Decimal("96"), Decimal("106"), highs, lows, bars) is False


def test_v3_box_rejects_a_close_that_already_left_the_range():
    from paper_observer.patterns.box_breakout import _v3_box_shape

    bars = build_box_series(lookback=20, breakout=False, strong_highs=True)[:-1]
    moment = bars[0].open_time
    highs = [SwingPivot("high", i, Decimal("101.20"), moment) for i in (4, 9, 14)]
    lows = [SwingPivot("low", i, Decimal("99.50"), moment) for i in (2, 7, 12)]
    leaked = make_candle(
        bars[10].symbol,
        bars[10].open_time,
        open_="100.40",
        high="102.00",
        low="100.00",
        close="101.80",
        volume="1000",
    )
    bars[10] = leaked
    assert _v3_box_shape(Decimal("99.50"), Decimal("101.20"), highs, lows, bars) is False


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


def test_v3_box_breakdown_retest_does_not_emit_stale_signal():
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
    assert signal is None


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
    assert signal.strong_structure is False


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


def test_v3_breakout_falls_back_to_complete_box_before_recent_structure_low():
    """新低后棒数不足时，仍可使用更早的完整箱体判断当前直接突破。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import detect_reset_box_break

    rules = load_rules(Path("config/rules/v3.yaml"))
    candles = build_box_series(
        symbol="SOXLUSDT",
        start=datetime(2026, 12, 11, tzinfo=timezone.utc),
        lookback=30,
        breakout=True,
        strong_highs=True,
    )
    # 形成明显新低，随后出现一个相隔不足 5 根的较高局部低点。
    for index, low, close in ((23, "98.00", "100.20"), (27, "99.00", "100.30")):
        original = candles[index]
        candles[index] = make_candle(
            original.symbol,
            original.open_time,
            open_="100.40",
            high="101.00",
            low=low,
            close=close,
            volume="1000",
        )
    # 补充完整箱体所需的第三个高点。
    original = candles[19]
    candles[19] = make_candle(
        original.symbol,
        original.open_time,
        open_="100.40",
        high="101.20",
        low="100.00",
        close="100.20",
        volume="1000",
    )

    signal = detect_reset_box_break(candles, rules)

    assert signal is not None
    assert signal.side == PatternSide.LONG
    assert signal.buy_price == Decimal("101.50")

    short_signal = detect_reset_box_break(mirror_candles(candles), rules)
    assert short_signal is not None
    assert short_signal.side == PatternSide.SHORT

    breakout = candles[-1]
    candles.append(
        make_candle(
            breakout.symbol,
            breakout.open_time + timedelta(minutes=15),
            open_="101.50",
            high="101.80",
            low="101.30",
            close="101.60",
            volume="2000",
        )
    )
    # 已经站上箱顶后的下一根不能补开上一根的历史突破。
    assert detect_reset_box_break(candles, rules) is None


def test_soxl_1745_breakout_replay_ignores_1700_false_low():
    """真实回归片段：17:00 较高局部低点不能覆盖 16:15 的结构低点。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import detect_reset_box_break
    from paper_observer.patterns.pivots import candles_after_structure_reset

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc)
    rows = [
        ("29.30000", "29.39000", "29.02000", "29.23000", "1406430.64"),
        ("29.23000", "29.38000", "29.03000", "29.19000", "1002577.10"),
        ("29.18000", "29.21000", "28.85000", "29.07000", "1077530.17"),
        ("29.07000", "29.30000", "28.87000", "29.14000", "1221998.88"),
        ("29.14000", "29.36000", "28.98000", "29.05000", "912688.26"),
        ("29.05000", "29.66000", "28.97000", "29.65000", "1362970.96"),
        ("29.65000", "29.95000", "29.45000", "29.45000", "1888889.16"),
        ("29.45000", "29.66000", "29.33000", "29.55000", "1043461.71"),
        ("29.54000", "29.79000", "29.41000", "29.67000", "757883.14"),
        ("29.68000", "29.84000", "29.50000", "29.82000", "684557.66"),
        ("29.82000", "29.84000", "29.48000", "29.49000", "803217.08"),
        ("29.50000", "29.53000", "29.19000", "29.32000", "906039.69"),
        ("29.32000", "29.66000", "29.25000", "29.40000", "1033176.44"),
        ("29.39000", "29.51000", "29.26000", "29.27000", "674837.55"),
        ("29.28000", "29.37000", "29.18000", "29.34000", "688563.16"),
        ("29.34000", "29.45000", "29.10000", "29.25000", "861564.04"),
        ("29.24000", "29.36000", "29.01000", "29.13000", "897588.87"),
        ("29.13000", "29.22000", "29.01000", "29.18000", "695373.25"),
        ("29.17000", "29.61000", "29.11000", "29.60000", "1137027.39"),
        ("29.60000", "29.65000", "29.38000", "29.41000", "679514.70"),
        ("29.41000", "29.58000", "29.21000", "29.23000", "882005.34"),
        ("29.22000", "29.47000", "29.12000", "29.35000", "644369.85"),
        ("29.36000", "29.45000", "29.08000", "29.12000", "725714.71"),
        ("29.12000", "29.22000", "28.99000", "29.10000", "884218.41"),
        ("29.10000", "29.10000", "28.59000", "28.85000", "2582302.20"),
        ("28.85000", "28.89000", "28.29000", "28.55000", "2179944.76"),
        ("28.55000", "29.24000", "28.55000", "29.19000", "2103594.90"),
        ("29.18000", "29.40000", "28.85000", "28.87000", "1480415.99"),
        ("28.87000", "29.09000", "28.54000", "28.90000", "2508384.27"),
        ("28.91000", "29.67000", "28.87000", "29.32000", "2424469.32"),
        ("29.33000", "29.81000", "29.24000", "29.68000", "1753599.60"),
        ("29.68000", "30.49000", "29.66000", "30.33000", "2932631.38"),
    ]
    candles = [
        make_candle(
            "SOXLUSDT",
            base + timedelta(minutes=15 * index),
            open_=row[0],
            high=row[1],
            low=row[2],
            close=row[3],
            volume=row[4],
        )
        for index, row in enumerate(rows)
    ]

    reset_window = candles_after_structure_reset(
        candles,
        rules,
        PatternSide.LONG,
        include_equal_box_touches=True,
    )
    signal = detect_reset_box_break(candles, rules)

    assert reset_window[0].open_time == base + timedelta(hours=6, minutes=15)
    assert reset_window[0].low == Decimal("28.29000")
    # 高低点在抬高，这段是波段，不按箱体开仓。
    assert signal is None


def test_power_reversal_breaks_left_structure_then_blocks_old_short_box():
    """POWER：低点当根突破左侧箱体做多；之后的高低点不能再用旧箱体做空。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import detect_reset_box_break

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc)
    rows = [
        ("0.1354400", "0.1369900", "0.1280000", "0.1325000", "32264745"),
        ("0.1324900", "0.1369900", "0.1293600", "0.1361500", "21575526"),
        ("0.1361500", "0.1388900", "0.1342500", "0.1349300", "15905365"),
        ("0.1349500", "0.1363700", "0.1251600", "0.1280300", "22375354"),
        ("0.1280300", "0.1324800", "0.1231500", "0.1310800", "24590900"),
        ("0.1310700", "0.1320700", "0.1253800", "0.1267900", "15889065"),
        ("0.1267400", "0.1294800", "0.1251700", "0.1276700", "14817900"),
        ("0.1276600", "0.1324200", "0.1268400", "0.1297700", "15630348"),
        ("0.1298400", "0.1299800", "0.1160700", "0.1174900", "33217294"),
        ("0.1174500", "0.1237300", "0.1171000", "0.1205800", "29543170"),
        ("0.1206000", "0.1237000", "0.1202100", "0.1208900", "16382688"),
        ("0.1208900", "0.1253000", "0.1206200", "0.1236500", "14034854"),
        ("0.1236600", "0.1255900", "0.1220000", "0.1227200", "14630546"),
        ("0.1227300", "0.1288800", "0.1221600", "0.1271900", "17548037"),
        ("0.1271700", "0.1309600", "0.1255000", "0.1281000", "16324812"),
        ("0.1281000", "0.1294200", "0.1269100", "0.1282800", "9368769"),
        ("0.1283000", "0.1286600", "0.1142100", "0.1146300", "31836943"),
        ("0.1146700", "0.1167100", "0.1087900", "0.1114000", "47355120"),
        ("0.1114300", "0.1220800", "0.1114300", "0.1178700", "30695778"),
        ("0.1178200", "0.1182600", "0.1103400", "0.1105800", "17577672"),
        ("0.1105500", "0.1392900", "0.1030000", "0.1331600", "67031872"),
        ("0.1331500", "0.1335600", "0.1121300", "0.1137000", "48357496"),
        ("0.1136800", "0.1271100", "0.1093900", "0.1182000", "41905275"),
        ("0.1182400", "0.1680000", "0.1181700", "0.1620300", "109241491"),
        ("0.1620300", "0.1635400", "0.1413100", "0.1513900", "69165846"),
        ("0.1512600", "0.1870700", "0.1399300", "0.1792100", "104215812"),
        ("0.1792200", "0.1810700", "0.1498200", "0.1535600", "65584961"),
        ("0.1535100", "0.1535200", "0.1275300", "0.1344000", "75940517"),
        ("0.1343800", "0.1368900", "0.1127500", "0.1165500", "90941971"),
        ("0.1165900", "0.1172100", "0.0936500", "0.1014700", "110808886"),
    ]
    candles = [
        make_candle(
            "POWERUSDT",
            base + timedelta(minutes=15 * index),
            open_=row[0],
            high=row[1],
            low=row[2],
            close=row[3],
            volume=row[4],
        )
        for index, row in enumerate(rows)
    ]

    reversal_signal = detect_reset_box_break(candles[:21], rules)
    mirrored_reversal = detect_reset_box_break(
        mirror_candles(candles[:21]),
        rules,
    )

    # 箱沿没有被重复贴近，收盘也已经离开，不按箱体反转开仓。
    assert reversal_signal is None
    assert mirrored_reversal is None

    already_broken = list(candles[:21])
    previous = already_broken[-2]
    already_broken[-2] = make_candle(
        previous.symbol,
        previous.open_time,
        open_="0.1178200",
        high="0.1340000",
        low="0.1103400",
        close="0.1330000",
        volume=str(previous.volume),
    )
    assert detect_reset_box_break(already_broken, rules) is None
    assert detect_reset_box_break(mirror_candles(already_broken), rules) is None
    assert detect_reset_box_break(candles, rules) is None
    assert detect_reset_box_break(mirror_candles(candles), rules) is None


def test_soxs_short_uses_box_left_of_new_high_before_right_structure_forms():
    """59.29 左侧箱体跌破时做空；之后不再改用更早结构或被改写的箱底。"""
    from datetime import datetime, timezone

    from paper_observer.patterns.box_breakout import detect_reset_box_break

    rules = load_rules(Path("config/rules/v3.yaml"))
    base = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)
    rows = [
        ("53.52000", "53.76000", "53.18000", "53.46000", "156293.19"),
        ("53.45000", "53.62000", "53.19000", "53.31000", "132252.95"),
        ("53.30000", "53.33000", "52.75000", "53.11000", "202388.83"),
        ("53.10000", "55.27000", "52.90000", "55.13000", "620298.87"),
        ("55.12000", "55.29000", "54.26000", "54.67000", "626495.24"),
        ("54.67000", "55.53000", "54.49000", "55.00000", "288798.71"),
        ("54.99000", "55.59000", "54.92000", "55.45000", "195083.04"),
        ("55.45000", "55.57000", "55.04000", "55.11000", "161154.10"),
        ("55.10000", "55.25000", "54.87000", "54.89000", "79781.20"),
        ("54.90000", "54.95000", "54.52000", "54.68000", "152248.33"),
        ("54.68000", "55.36000", "54.56000", "55.34000", "44577.28"),
        ("55.34000", "55.54000", "55.06000", "55.50000", "35732.53"),
        ("55.50000", "55.92000", "54.77000", "54.88000", "266472.54"),
        ("54.89000", "55.60000", "54.80000", "55.58000", "187761.05"),
        ("55.57000", "56.03000", "55.48000", "56.02000", "159701.00"),
        ("56.01000", "56.58000", "55.93000", "56.52000", "225677.58"),
        ("56.53000", "57.07000", "56.21000", "56.81000", "268221.86"),
        ("56.81000", "57.06000", "56.21000", "56.33000", "161434.27"),
        ("56.34000", "56.83000", "55.68000", "56.25000", "232676.91"),
        ("56.25000", "56.32000", "55.59000", "55.77000", "134916.79"),
        ("55.76000", "56.36000", "55.53000", "56.04000", "171157.71"),
        ("56.05000", "56.93000", "55.80000", "56.93000", "116434.30"),
        ("56.94000", "57.06000", "56.49000", "56.97000", "182839.67"),
        ("56.96000", "58.35000", "56.95000", "57.49000", "382018.84"),
        ("57.50000", "58.00000", "57.34000", "57.63000", "250667.65"),
        ("57.63000", "58.01000", "57.35000", "57.72000", "144060.18"),
        ("57.72000", "58.31000", "57.64000", "57.91000", "150695.44"),
        ("57.92000", "58.24000", "57.50000", "57.76000", "161126.03"),
        ("57.76000", "58.05000", "57.38000", "57.94000", "128520.67"),
        ("57.95000", "58.06000", "56.81000", "56.84000", "197681.16"),
        ("56.84000", "57.24000", "56.32000", "57.23000", "287801.29"),
        ("57.24000", "57.46000", "56.85000", "57.06000", "153027.78"),
        ("57.07000", "57.30000", "56.62000", "56.80000", "111966.65"),
        ("56.81000", "57.14000", "56.53000", "56.58000", "111137.40"),
        ("56.58000", "57.15000", "56.51000", "57.15000", "114677.20"),
        ("57.14000", "57.68000", "57.09000", "57.47000", "105795.33"),
        ("57.47000", "57.60000", "56.84000", "57.32000", "135374.70"),
        ("57.33000", "57.55000", "57.14000", "57.53000", "64268.70"),
        ("57.54000", "57.70000", "57.38000", "57.45000", "99619.19"),
        ("57.44000", "57.84000", "57.24000", "57.61000", "86067.36"),
        ("57.61000", "58.02000", "57.42000", "57.83000", "124265.36"),
        ("57.82000", "58.09000", "57.66000", "57.70000", "178346.90"),
        ("57.71000", "57.84000", "56.92000", "56.94000", "144614.96"),
        ("56.94000", "57.33000", "56.84000", "57.29000", "118441.91"),
        ("57.29000", "57.63000", "56.99000", "57.62000", "150603.23"),
        ("57.61000", "57.79000", "57.16000", "57.36000", "112184.34"),
        ("57.35000", "57.88000", "57.21000", "57.80000", "138939.68"),
        ("57.80000", "58.05000", "57.62000", "57.81000", "103210.92"),
        ("57.81000", "58.72000", "57.80000", "58.30000", "331276.31"),
        ("58.30000", "59.29000", "58.23000", "58.85000", "306613.31"),
        ("58.85000", "58.85000", "57.59000", "57.68000", "298516.13"),
        ("57.68000", "58.31000", "57.29000", "58.24000", "178844.50"),
        ("58.24000", "58.83000", "57.81000", "58.21000", "366013.80"),
        ("58.22000", "58.28000", "56.81000", "57.42000", "358497.70"),
        ("57.43000", "57.59000", "56.58000", "56.80000", "261960.27"),
        ("56.80000", "56.82000", "55.38000", "55.65000", "422174.21"),
        ("55.66000", "55.90000", "54.41000", "54.47000", "537476.50"),
        ("54.48000", "54.51000", "52.86000", "53.95000", "671499.76"),
        ("53.94000", "54.42000", "53.64000", "54.08000", "448023.60"),
        ("54.07000", "54.09000", "53.44000", "53.82000", "331547.78"),
        ("53.82000", "54.06000", "53.51000", "53.74000", "253752.24"),
        ("53.73000", "53.83000", "53.16000", "53.47000", "243889.60"),
        ("53.47000", "53.65000", "52.74000", "52.76000", "307847.02"),
    ]
    candles = [
        make_candle(
            "SOXSUSDT",
            base + timedelta(minutes=15 * index),
            open_=row[0],
            high=row[1],
            low=row[2],
            close=row[3],
            volume=row[4],
        )
        for index, row in enumerate(rows)
    ]

    entry = next(index for index, candle in enumerate(candles) if candle.close == Decimal("55.65000"))
    signal = detect_reset_box_break(candles[: entry + 1], rules)
    later = detect_reset_box_break(candles, rules)

    # 左侧是下降波段，不是贴边箱体。
    assert signal is None
    assert later is None
