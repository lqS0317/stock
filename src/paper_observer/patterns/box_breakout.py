"""箱体突破识别（纯函数，无 IO）。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.pivots import (
    SwingPivot,
    extract_pivot_highs,
    extract_pivot_lows,
    extract_strong_pivot_highs,
    extract_strong_pivot_lows,
    structure_windows_after_resets,
)
from paper_observer.patterns.higher_high import is_strong_trend
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag


def evolving_box_bounds(
    bars: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    side: PatternSide,
) -> tuple[Decimal, Decimal] | None:
    """
    递进箱体：箱顶/箱底随已确认强端点各自更新。

    多头：更高强高点抬高箱顶；更高强低点立刻抬高箱底（不必等新高）。
    空头：镜像——更低强低点压低箱底；更低强高点立刻压低箱顶。
    """
    if not bars:
        return None
    left = rules.pivot.left
    right = rules.pivot.right
    wick = rules.pivot.min_wick_ratio
    highs = extract_strong_pivot_highs(
        bars, left=left, right=right, min_wick_ratio=wick
    )
    lows = extract_strong_pivot_lows(
        bars, left=left, right=right, min_wick_ratio=wick
    )

    if side == PatternSide.LONG:
        return _evolve_long_box(bars, highs, lows, rules)
    return _evolve_short_box(bars, highs, lows, rules)


def _evolve_long_box(
    bars: list[ClosedCandle],
    highs: list[SwingPivot],
    lows: list[SwingPivot],
    rules: PatternRuleSet,
) -> tuple[Decimal, Decimal] | None:
    if not highs:
        return None
    first = highs[0]
    prior_lows = [p for p in lows if p.index <= first.index]
    box_low = min((p.price for p in prior_lows), default=bars[0].low)
    box_low = min(box_low, bars[0].low)
    box_high = first.price

    events: list[tuple[int, str, SwingPivot]] = []
    for high in highs:
        if high.index > first.index:
            events.append((high.index, "h", high))
    for low in lows:
        if low.index > first.index:
            events.append((low.index, "l", low))
    events.sort(key=lambda item: (item[0], 0 if item[1] == "l" else 1))

    for _, kind, pivot in events:
        if kind == "l":
            if pivot.price > box_low:
                box_low = pivot.price
        elif pivot.price > box_high:
            box_high = pivot.price

    return _validate_box(box_low, box_high, highs, lows, bars, rules, PatternSide.LONG)


def _evolve_short_box(
    bars: list[ClosedCandle],
    highs: list[SwingPivot],
    lows: list[SwingPivot],
    rules: PatternRuleSet,
) -> tuple[Decimal, Decimal] | None:
    if not lows:
        return None
    first = lows[0]
    prior_highs = [p for p in highs if p.index <= first.index]
    box_high = max((p.price for p in prior_highs), default=bars[0].high)
    box_high = max(box_high, bars[0].high)
    box_low = first.price

    events: list[tuple[int, str, SwingPivot]] = []
    for low in lows:
        if low.index > first.index:
            events.append((low.index, "l", low))
    for high in highs:
        if high.index > first.index:
            events.append((high.index, "h", high))
    events.sort(key=lambda item: (item[0], 0 if item[1] == "h" else 1))

    for _, kind, pivot in events:
        if kind == "h":
            if pivot.price < box_high:
                box_high = pivot.price
        elif pivot.price < box_low:
            box_low = pivot.price

    return _validate_box(box_low, box_high, highs, lows, bars, rules, PatternSide.SHORT)


def _validate_box(
    box_low: Decimal,
    box_high: Decimal,
    highs: list[SwingPivot],
    lows: list[SwingPivot],
    bars: list[ClosedCandle],
    rules: PatternRuleSet,
    side: PatternSide,
) -> tuple[Decimal, Decimal] | None:
    if box_low <= 0 or box_high <= box_low:
        return None
    amplitude_pct = (box_high - box_low) / box_low * Decimal("100")
    if (
        rules.box.max_amplitude_pct > 0
        and amplitude_pct > Decimal(str(rules.box.max_amplitude_pct))
    ):
        return None

    count_highs = highs
    count_lows = lows
    if rules.rule_version == "v3":
        # 箱体触点只要求分形确认；影线/快速反转等强条件留给结构重置和保护价。
        count_highs = extract_pivot_highs(
            bars, left=rules.pivot.left, right=rules.pivot.right
        )
        count_lows = extract_pivot_lows(
            bars, left=rules.pivot.left, right=rules.pivot.right
        )
    low_count = len(count_lows)
    high_count = len(count_highs)
    if bars[0].low <= box_low and not any(p.index == 0 for p in count_lows):
        low_count += 1
    if bars[0].high >= box_high and not any(p.index == 0 for p in count_highs):
        high_count += 1
    if low_count < rules.box.min_valid_lows:
        return None
    if high_count < rules.box.min_valid_highs:
        return None
    return box_low, box_high


def box_range_low(window: list[ClosedCandle], rules: PatternRuleSet) -> Decimal | None:
    """窗口本身是有效箱体时返回最低价。不要求已经突破。"""
    lookback = rules.box.lookback
    min_lookback = getattr(rules.box, "min_lookback", lookback)
    if rules.rule_version == "v3":
        max_bars = getattr(rules, "structure_reset_lookback", lookback)
        if len(window) < min_lookback or len(window) > max_bars:
            return None
        bounds = evolving_box_bounds(window, rules, side=PatternSide.LONG)
        return None if bounds is None else bounds[0]

    if len(window) < lookback:
        return None
    bars = window[-lookback:]
    box_high = max(c.high for c in bars)
    box_low = min(c.low for c in bars)
    if box_low <= 0:
        return None
    amplitude_pct = (box_high - box_low) / box_low * Decimal("100")
    if (
        rules.box.max_amplitude_pct > 0
        and amplitude_pct > Decimal(str(rules.box.max_amplitude_pct))
    ):
        return None
    lows = extract_pivot_lows(bars, left=rules.pivot.left, right=rules.pivot.right)
    if len(lows) < rules.box.min_valid_lows:
        return None
    return box_low


def detect_box_breakout(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> PatternSignal | None:
    """
    旧版策略：在箱体突破后的首次有效回踩入场。

    v3 只交易当前收盘对结构的直接突破，不补开历史突破后的回踩；
    直接突破由 detect_reset_box_break 处理。
    """
    if rules.rule_version == "v3":
        return None
    return _detect_box_on_series(candles, rules, side=None)


def detect_reset_box_break(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> PatternSignal | None:
    """
    有效高低点出现后，只按第一个横盘或箱体的突破、跌破选择方向。

    单独的高低点不参与。若最新端点与箱体之间已有反向高低点脱离箱体，
    不再回头使用这个旧箱体。左侧箱体边界停在最新端点确认时。仅 v3。
    """
    if rules.rule_version != "v3":
        return None
    for side in (PatternSide.LONG, PatternSide.SHORT):
        windows = structure_windows_after_resets(
            candles,
            rules,
            side,
            include_equal_box_touches=True,
        )
        window = _first_structure_window(windows, rules, side)
        if window is None:
            continue
        structure = _structure_body(window, windows[0], rules)
        reversal = _detect_current_reversal_break(
            candles,
            rules,
            side=side,
            structure=structure,
        )
        if reversal is not None:
            return reversal
        signal = _detect_reset_box_break_on_series(
            candles,
            rules,
            side=side,
            structure=structure,
        )
        if signal is not None:
            return signal
    return None


def _first_structure_window(
    windows: list[list[ClosedCandle]],
    rules: PatternRuleSet,
    side: PatternSide,
) -> list[ClosedCandle] | None:
    """从最新端点向左，返回第一个已经成形的结构。"""
    if not windows:
        return None
    for window in windows:
        structure = _structure_body(window, windows[0], rules)
        if len(structure) < 2:
            continue
        bounds = evolving_box_bounds(structure, rules, side=side)
        if bounds is None:
            continue
        if _opposite_swing_left_the_range(windows, window, rules, side, bounds):
            return None
        return window
    return None


def _opposite_swing_left_the_range(
    windows: list[list[ClosedCandle]],
    box_window: list[ClosedCandle],
    rules: PatternRuleSet,
    side: PatternSide,
    bounds: tuple[Decimal, Decimal],
) -> bool:
    """箱体与最新端点之间出现反向脱离的高低点时，这段不是横盘。"""
    box_low, box_high = bounds
    anchor_time = windows[0][0].open_time
    for window in windows:
        if window[0].open_time == box_window[0].open_time:
            return False
        body = _structure_body(window, windows[0], rules)
        if side == PatternSide.SHORT:
            pivots = extract_pivot_lows(
                body, left=rules.pivot.left, right=rules.pivot.right
            )
            left_range = any(
                pivot.price < box_low and pivot.time != anchor_time
                for pivot in pivots
            )
        else:
            pivots = extract_pivot_highs(
                body, left=rules.pivot.left, right=rules.pivot.right
            )
            left_range = any(
                pivot.price > box_high and pivot.time != anchor_time
                for pivot in pivots
            )
        if left_range:
            return True
    return False


def _structure_body(
    window: list[ClosedCandle],
    newest: list[ClosedCandle],
    rules: PatternRuleSet,
) -> list[ClosedCandle]:
    """左侧结构只取到最新端点确认完成；右侧结构保留到信号棒之前。"""
    if len(window) < 2:
        return window[:-1]
    if window[0].open_time == newest[0].open_time:
        return window[:-1]
    anchor_index = next(
        (
            index
            for index, candle in enumerate(window)
            if candle.open_time == newest[0].open_time
        ),
        None,
    )
    if anchor_index is None:
        return window[:-1]
    confirmed_end = anchor_index + rules.pivot.right
    if confirmed_end >= len(window) - 1:
        return window[:-1]
    return window[: confirmed_end + 1]


def _detect_current_reversal_break(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    side: PatternSide,
    structure: list[ClosedCandle],
) -> PatternSignal | None:
    """最新棒同时刷新端点并突破第一个结构时，直接按收盘确认反转。"""
    latest = candles[-1] if len(candles) >= 2 and structure else None
    if latest is None:
        return None
    body = structure
    bounds = evolving_box_bounds(body, rules, side=side)
    if bounds is None:
        return None
    box_low, box_high = bounds
    avg_volume = sum((c.volume for c in body), Decimal("0")) / Decimal(len(body))
    if (
        avg_volume <= 0
        or latest.volume < Decimal(str(rules.box.volume_multiple)) * avg_volume
    ):
        return None
    if (
        side == PatternSide.LONG
        and candles[-2].close <= box_high
        and latest.low < box_low
        and latest.close > box_high
    ):
        return PatternSignal(
            symbol=latest.symbol,
            pattern_tag=PatternTag.BOX_BREAKOUT,
            buy_price=latest.close,
            projected_price=None,
            signal_time=latest.close_time,
            rule_version=rules.rule_version,
            protective_price=_structure_extreme(body, side),
            side=side,
            strong_structure=is_strong_trend(body, rules, side),
        )
    if (
        side == PatternSide.SHORT
        and candles[-2].close >= box_low
        and latest.high > box_high
        and latest.close < box_low
    ):
        return PatternSignal(
            symbol=latest.symbol,
            pattern_tag=PatternTag.BOX_BREAKDOWN,
            buy_price=latest.close,
            projected_price=None,
            signal_time=latest.close_time,
            rule_version=rules.rule_version,
            protective_price=_structure_extreme(body, side),
            side=side,
            strong_structure=is_strong_trend(body, rules, side),
        )
    return None


def _detect_reset_box_break_on_series(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    side: PatternSide,
    structure: list[ClosedCandle] | None = None,
) -> PatternSignal | None:
    min_lookback = getattr(rules.box, "min_lookback", rules.box.lookback)
    body = structure if structure is not None else candles[:-1]
    if len(candles) < 2 or len(body) < min_lookback:
        return None
    bounds = evolving_box_bounds(body, rules, side=side)
    if bounds is None:
        return None
    box_low, box_high = bounds
    prev = candles[-2]
    latest = candles[-1]
    avg_volume = sum((c.volume for c in body), Decimal("0")) / Decimal(len(body))
    if avg_volume <= 0:
        return None
    if latest.volume < Decimal(str(rules.box.volume_multiple)) * avg_volume:
        return None

    if side == PatternSide.LONG:
        if not (prev.close <= box_high < latest.close):
            return None
        return PatternSignal(
            symbol=latest.symbol,
            pattern_tag=PatternTag.BOX_BREAKOUT,
            buy_price=latest.close,
            projected_price=None,
            signal_time=latest.close_time,
            rule_version=rules.rule_version,
            # 突破后用前面这段结构的最低价，不用被后续更高低点抬起的箱底。
            protective_price=_structure_extreme(body, PatternSide.LONG),
            side=PatternSide.LONG,
            strong_structure=is_strong_trend(body, rules, PatternSide.LONG),
        )

    if not (prev.close >= box_low > latest.close):
        return None
    return PatternSignal(
        symbol=latest.symbol,
        pattern_tag=PatternTag.BOX_BREAKDOWN,
        buy_price=latest.close,
        projected_price=None,
        signal_time=latest.close_time,
        rule_version=rules.rule_version,
        protective_price=_structure_extreme(body, PatternSide.SHORT),
        side=PatternSide.SHORT,
        strong_structure=is_strong_trend(body, rules, PatternSide.SHORT),
    )


def _structure_extreme(structure: list[ClosedCandle], side: PatternSide) -> Decimal:
    """多头取结构最低价，空头取结构最高价。"""
    if side == PatternSide.LONG:
        return min(candle.low for candle in structure)
    return max(candle.high for candle in structure)


def _detect_box_on_series(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    side: PatternSide | None,
) -> PatternSignal | None:
    lookback = rules.box.lookback
    min_lookback = getattr(rules.box, "min_lookback", lookback)
    need = (min_lookback if rules.rule_version == "v3" else lookback) + 2
    if len(candles) < need:
        return None

    latest = candles[-1]
    tolerance = Decimal(str(rules.box.retest_tolerance_pct)) / Decimal("100")
    for bars_after_breakout in range(1, rules.box.retest_max_bars + 1):
        breakout_idx = len(candles) - 1 - bars_after_breakout
        if rules.rule_version == "v3":
            window = candles[:breakout_idx]
            max_bars = getattr(rules, "structure_reset_lookback", lookback)
            if len(window) < min_lookback or len(window) > max_bars:
                continue
        else:
            window_start = breakout_idx - lookback
            if window_start < 0:
                continue
            window = candles[window_start:breakout_idx]
        breakout = candles[breakout_idx]

        if rules.rule_version == "v3":
            assert side is not None
            bounds = evolving_box_bounds(window, rules, side=side)
            if bounds is None:
                continue
            box_low, box_high = bounds
        else:
            box_low = box_range_low(window, rules)
            if box_low is None:
                continue
            box_high = max(c.high for c in window)

        avg_volume = sum((c.volume for c in window), Decimal("0")) / Decimal(
            len(window)
        )
        if avg_volume <= 0:
            continue
        if breakout.volume < Decimal(str(rules.box.volume_multiple)) * avg_volume:
            continue

        intermediate = candles[breakout_idx + 1 : -1]
        allow_long = side in (None, PatternSide.LONG)
        allow_short = side in (None, PatternSide.SHORT)

        upper_retest_low = box_high * (Decimal("1") - tolerance)
        upper_retest_high = box_high * (Decimal("1") + tolerance)
        if allow_long and breakout.close > box_high:
            untouched = not any(
                c.close <= box_high or c.low <= upper_retest_high
                for c in intermediate
            )
            holds = (
                upper_retest_low <= latest.low <= upper_retest_high
                and latest.close > box_high
            )
            if untouched and holds:
                protection = box_low
                if rules.rule_version == "v3":
                    lows = extract_strong_pivot_lows(
                        window,
                        left=rules.pivot.left,
                        right=rules.pivot.right,
                        min_wick_ratio=rules.pivot.min_wick_ratio,
                    )
                    if lows:
                        protection = lows[-1].price
                return PatternSignal(
                    symbol=latest.symbol,
                    pattern_tag=PatternTag.BOX_BREAKOUT,
                    buy_price=latest.close,
                    projected_price=None,
                    signal_time=latest.close_time,
                    rule_version=rules.rule_version,
                    protective_price=protection,
                    side=PatternSide.LONG,
                )

        lower_retest_low = box_low * (Decimal("1") - tolerance)
        lower_retest_high = box_low * (Decimal("1") + tolerance)
        if allow_short and breakout.close < box_low:
            untouched = not any(
                c.close >= box_low or c.high >= lower_retest_low
                for c in intermediate
            )
            holds = (
                lower_retest_low <= latest.high <= lower_retest_high
                and latest.close < box_low
            )
            if untouched and holds:
                protection = box_high
                if rules.rule_version == "v3":
                    highs = extract_strong_pivot_highs(
                        window,
                        left=rules.pivot.left,
                        right=rules.pivot.right,
                        min_wick_ratio=rules.pivot.min_wick_ratio,
                    )
                    if highs:
                        protection = highs[-1].price
                return PatternSignal(
                    symbol=latest.symbol,
                    pattern_tag=PatternTag.BOX_BREAKDOWN,
                    buy_price=latest.close,
                    projected_price=None,
                    signal_time=latest.close_time,
                    rule_version=rules.rule_version,
                    protective_price=protection,
                    side=PatternSide.SHORT,
                )
    return None
