"""左右侧横盘：极值确认后，右侧收盘突破左侧平台。与箱体分开。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.higher_high import _is_falling, _is_rising
from paper_observer.patterns.pivots import (
    SwingPivot,
    extract_strong_pivot_highs,
    extract_strong_pivot_lows,
)
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag


def detect_reset_reclaim(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    entry_candles: list[ClosedCandle] | None = None,
) -> PatternSignal | None:
    """
    左右侧横盘，不是箱体。

    多头：新低确认后，右侧收盘突破它左边那段平台的高点；保护价用平台低点。
    空头：完全镜像。仅 v3。
    """
    if rules.rule_version != "v3" or len(candles) < 10:
        return None
    if entry_candles is not None and len(entry_candles) < 2:
        return None
    long_signal = _detect_long_reclaim(candles, rules, entry_candles)
    if long_signal is not None:
        return long_signal
    return _detect_short_reclaim(candles, rules, entry_candles)


def _search_window(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> list[ClosedCandle]:
    search_n = getattr(rules, "structure_reset_lookback", rules.box.lookback * 3)
    return candles[-search_n:] if len(candles) > search_n else list(candles)


def _min_leg(rules: PatternRuleSet) -> int:
    configured = getattr(rules.reclaim, "min_wave_leg_bars", 8)
    fractal = rules.pivot.left + rules.pivot.right + 1
    return max(int(configured), fractal)


def _min_bounce_pct(rules: PatternRuleSet) -> Decimal:
    return Decimal(str(getattr(rules.reclaim, "min_bounce_pct", 0.8)))


def _iter_formed_wave_high_before_low(
    highs: list[SwingPivot],
    lows: list[SwingPivot],
    reset: SwingPivot,
    *,
    min_leg: int,
    min_bounce_pct: Decimal,
):
    """
    从近到远枚举左侧横盘/波段候选：(结构高, 结构低)。
    新低须跌破结构低，两腿间隔与反弹幅度达标；无最大振幅上限。
    """
    prior_highs = [h for h in highs if h.index < reset.index]
    for wave_high in reversed(prior_highs):
        if reset.index - wave_high.index < min_leg:
            continue
        prior_lows = [low for low in lows if low.index < wave_high.index]
        if not prior_lows:
            continue
        plateau_low = prior_lows[-1]
        if reset.price >= plateau_low.price:
            continue
        if wave_high.index - plateau_low.index < min_leg:
            continue
        if plateau_low.price <= 0:
            continue
        bounce_pct = (
            (wave_high.price - plateau_low.price) / plateau_low.price * Decimal("100")
        )
        if bounce_pct < min_bounce_pct:
            continue
        yield wave_high, plateau_low


def _iter_formed_wave_low_before_high(
    highs: list[SwingPivot],
    lows: list[SwingPivot],
    reset: SwingPivot,
    *,
    min_leg: int,
    min_bounce_pct: Decimal,
):
    """镜像枚举：(结构低, 结构高)。"""
    prior_lows = [low for low in lows if low.index < reset.index]
    for wave_low in reversed(prior_lows):
        if reset.index - wave_low.index < min_leg:
            continue
        prior_highs = [h for h in highs if h.index < wave_low.index]
        if not prior_highs:
            continue
        plateau_high = prior_highs[-1]
        if reset.price <= plateau_high.price:
            continue
        if wave_low.index - plateau_high.index < min_leg:
            continue
        if plateau_high.price <= 0:
            continue
        drop_pct = (
            (plateau_high.price - wave_low.price) / plateau_high.price * Decimal("100")
        )
        if drop_pct < min_bounce_pct:
            continue
        yield wave_low, plateau_high


def _detect_long_reclaim(
    candles: list[ClosedCandle], rules: PatternRuleSet,
    entry_candles: list[ClosedCandle] | None,
) -> PatternSignal | None:
    search = _search_window(candles, rules)
    left = rules.pivot.left
    right = rules.pivot.right
    wick = rules.pivot.min_wick_ratio
    lows = extract_strong_pivot_lows(
        search, left=left, right=right, min_wick_ratio=wick
    )
    highs = extract_strong_pivot_highs(
        search, left=left, right=right, min_wick_ratio=wick
    )
    if not lows or not highs:
        return None
    reset = lows[-1]
    # 新低自身也须确认完毕，才谈右侧突破。
    if reset.index + right >= len(search) - int(entry_candles is None):
        return None
    if highs[-1].index >= reset.index:
        return None

    prev, latest = (search if entry_candles is None else entry_candles)[-2:]
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    for wave_high, plateau_low in _iter_formed_wave_high_before_low(
        highs,
        lows,
        reset,
        min_leg=_min_leg(rules),
        min_bounce_pct=_min_bounce_pct(rules),
    ):
        if wave_high != highs[-1] or wave_high.price <= reset.price:
            continue
        # 下跌趋势只看该横盘及其之前的端点。
        trend_highs = [h for h in highs if h.index <= wave_high.index]
        trend_lows = [low for low in lows if low.index <= plateau_low.index]
        need_h = min(min_h, len(trend_highs))
        need_l = min(min_l, len(trend_lows))
        if need_h < 2 or need_l < 2:
            continue
        if not _is_falling(trend_highs, need_h) or not _is_falling(trend_lows, need_l):
            continue
        if not (prev.close <= wave_high.price < latest.close):
            continue
        return PatternSignal(
            symbol=latest.symbol,
            pattern_tag=PatternTag.RANGE_BREAKOUT,
            buy_price=latest.close,
            projected_price=None,
            signal_time=latest.close_time,
            rule_version=rules.rule_version,
            # 止损用左侧横盘低点，不是绝对最低点。
            protective_price=plateau_low.price,
            side=PatternSide.LONG,
        )
    return None


def _detect_short_reclaim(
    candles: list[ClosedCandle], rules: PatternRuleSet,
    entry_candles: list[ClosedCandle] | None,
) -> PatternSignal | None:
    search = _search_window(candles, rules)
    left = rules.pivot.left
    right = rules.pivot.right
    wick = rules.pivot.min_wick_ratio
    lows = extract_strong_pivot_lows(
        search, left=left, right=right, min_wick_ratio=wick
    )
    highs = extract_strong_pivot_highs(
        search, left=left, right=right, min_wick_ratio=wick
    )
    if not lows or not highs:
        return None
    reset = highs[-1]
    if reset.index + right >= len(search) - int(entry_candles is None):
        return None
    if lows[-1].index >= reset.index:
        return None

    prev, latest = (search if entry_candles is None else entry_candles)[-2:]
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    for wave_low, plateau_high in _iter_formed_wave_low_before_high(
        highs,
        lows,
        reset,
        min_leg=_min_leg(rules),
        min_bounce_pct=_min_bounce_pct(rules),
    ):
        if wave_low != lows[-1] or wave_low.price >= reset.price:
            continue
        trend_lows = [low for low in lows if low.index <= wave_low.index]
        trend_highs = [h for h in highs if h.index <= plateau_high.index]
        need_h = min(min_h, len(trend_highs))
        need_l = min(min_l, len(trend_lows))
        if need_h < 2 or need_l < 2:
            continue
        if not _is_rising(trend_highs, need_h) or not _is_rising(trend_lows, need_l):
            continue
        if not (prev.close >= wave_low.price > latest.close):
            continue
        return PatternSignal(
            symbol=latest.symbol,
            pattern_tag=PatternTag.RANGE_BREAKDOWN,
            buy_price=latest.close,
            projected_price=None,
            signal_time=latest.close_time,
            rule_version=rules.rule_version,
            protective_price=plateau_high.price,
            side=PatternSide.SHORT,
        )
    return None
