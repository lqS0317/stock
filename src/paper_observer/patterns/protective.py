"""持仓保护价：开仓结构锚定；仅在新箱体/新高低点确认后才更新。"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.box_breakout import box_range_low, evolving_box_bounds
from paper_observer.patterns.higher_high import (
    _is_falling,
    _is_rising,
    _structure_pivots,
    previous_swing_low,
)
from paper_observer.patterns.major_swings import (
    first_major_high_exit_level,
    first_major_low_exit_level,
)
from paper_observer.patterns.pivots import (
    candles_after_structure_reset,
    extract_pivot_lows,
)
from paper_observer.patterns.types import PatternSide, PatternTag


def favorable_close(
    candles: list[ClosedCandle],
    *,
    entry_time: datetime,
    side: PatternSide,
) -> Decimal | None:
    """开仓之后各根 K 线的最优收盘价。多头取最高收盘，空头取最低收盘，不看影线。"""
    entry = entry_time if entry_time.tzinfo else entry_time.replace(tzinfo=timezone.utc)
    closes: list[Decimal] = []
    for candle in candles:
        close_time = (
            candle.close_time
            if candle.close_time.tzinfo
            else candle.close_time.replace(tzinfo=timezone.utc)
        )
        if close_time > entry:
            closes.append(candle.close)
    if not closes:
        return None
    if PatternSide(side) == PatternSide.SHORT:
        return min(closes)
    return max(closes)


def profit_step_protective_price(
    *,
    buy_price: Decimal,
    latest_price: Decimal,
    side: PatternSide = PatternSide.LONG,
) -> Decimal | None:
    """结构还不明确时，按开仓后的最优收盘价分档锁利，后面逐步放缓避免洗掉结构。

    - < 3%：不产生候选；
    - 3% ~ <6%：锁 +0.5%（覆盖手续费保本）；
    - 6% / 9% / 12%：分别锁 +2% / +3.5% / +5%；
    - 12% 以后：每多 3% 只多锁 +1%。
    """
    if buy_price <= 0:
        return None
    direction = PatternSide(side)
    if direction == PatternSide.LONG:
        profit_pct = (latest_price - buy_price) / buy_price * Decimal("100")
    else:
        profit_pct = (buy_price - latest_price) / buy_price * Decimal("100")
    if profit_pct < Decimal("3"):
        return None
    if profit_pct < Decimal("6"):
        locked_pct = Decimal("0.5")
    elif profit_pct < Decimal("9"):
        locked_pct = Decimal("2")
    elif profit_pct < Decimal("12"):
        locked_pct = Decimal("3.5")
    else:
        extra_steps = ((profit_pct - Decimal("12")) / Decimal("3")).to_integral_value(
            rounding=ROUND_DOWN
        )
        locked_pct = Decimal("5") + extra_steps * Decimal("1")
    offset = buy_price * locked_pct / Decimal("100")
    if direction == PatternSide.LONG:
        return buy_price + offset
    return buy_price - offset


def advance_protective_price(
    *,
    current: Decimal | None,
    candidate: Decimal | None,
    buy_price: Decimal,
    side: PatternSide = PatternSide.LONG,
) -> Decimal | None:
    """多头保护价只上移，空头保护价只下移。"""
    if side == PatternSide.SHORT:
        if current is None:
            if candidate is None or candidate <= buy_price:
                return None
            return candidate
        if candidate is None or candidate >= current:
            return current
        return candidate
    if current is None:
        if candidate is None or candidate >= buy_price:
            return None
        return candidate
    if candidate is None or candidate <= current:
        return current
    return candidate


def resolve_protective_price(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    pattern_tag: str | PatternTag | None = None,
    side: str | PatternSide = PatternSide.LONG,
) -> Decimal | None:
    """
    给出保护价候选。

    v3：只有出现新的箱体突破，或新的高低点结构确认时才返回新端点；
    中间更高/更低的强端点单独出现时返回 None，调用方保留开仓时的结构保护价。
    """
    if len(candles) < 2:
        return None
    prior = candles[:-1]
    tag = pattern_tag.value if isinstance(pattern_tag, PatternTag) else pattern_tag
    direction = PatternSide(side)
    if rules.rule_version == "v3":
        return _resolve_v3_new_structure_anchor(candles, rules, direction)

    if tag == PatternTag.BOX_BREAKOUT.value:
        lows = extract_pivot_lows(
            prior,
            left=rules.pivot.left,
            right=rules.pivot.right,
        )
        return lows[-1].price if lows else None
    if tag == PatternTag.HIGHER_HIGH.value:
        return previous_swing_low(prior, rules)
    if tag in {PatternTag.BOX_BREAKDOWN.value, PatternTag.LOWER_LOW.value}:
        return None

    # 兼容未指定来源的旧调用：先识别箱体，否则识别抬高结构。
    lookback = rules.box.lookback
    if len(prior) >= lookback:
        boxed = box_range_low(prior[-lookback:], rules)
        if boxed is not None:
            return boxed
    return previous_swing_low(prior, rules)


def _resolve_v3_new_structure_anchor(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    direction: PatternSide,
) -> Decimal | None:
    window = candles_after_structure_reset(candles, rules, direction)
    if len(window) < 4:
        return None

    candidates: list[Decimal] = []
    box_anchor = _v3_box_break_anchor(window, rules, direction)
    if box_anchor is not None:
        candidates.append(box_anchor)
    swing_anchor = _v3_swing_confirm_anchor(window, rules, direction)
    if swing_anchor is not None:
        candidates.append(swing_anchor)
    # 大波段：第一波段高/低在后方创新高/新低后，抬到该位；跌破即止损或止盈。
    major_anchor = _v3_major_wave_exit_anchor(window, rules, direction)
    if major_anchor is not None:
        candidates.append(major_anchor)
    if not candidates:
        return None
    if direction == PatternSide.LONG:
        return max(candidates)
    return min(candidates)


def _v3_major_wave_exit_anchor(
    window: list[ClosedCandle],
    rules: PatternRuleSet,
    direction: PatternSide,
) -> Decimal | None:
    """中间碎步抹平后，用左侧第一波段高/低作为后续跌破/涨破出场位。"""
    series = window[-rules.higher_high.lookback :] if len(window) > rules.higher_high.lookback else window
    if direction == PatternSide.LONG:
        return first_major_high_exit_level(series, rules)
    return first_major_low_exit_level(series, rules)


def _v3_box_break_anchor(
    window: list[ClosedCandle],
    rules: PatternRuleSet,
    direction: PatternSide,
) -> Decimal | None:
    """仅在「刚收盘突破」递进箱体的那一根，返回前面这段结构的极值。"""
    min_lookback = getattr(rules.box, "min_lookback", rules.box.lookback)
    if len(window) < min_lookback + 2:
        return None
    body = window[:-1]
    bounds = evolving_box_bounds(body, rules, side=direction)
    if bounds is None:
        return None
    box_low, box_high = bounds
    prev = window[-2]
    latest = window[-1]
    if (
        direction == PatternSide.LONG
        and prev.close <= box_high
        and latest.close > box_high
    ):
        return min(candle.low for candle in body)
    if (
        direction == PatternSide.SHORT
        and prev.close >= box_low
        and latest.close < box_low
    ):
        return max(candle.high for candle in body)
    return None


def _v3_swing_confirm_anchor(
    window: list[ClosedCandle],
    rules: PatternRuleSet,
    direction: PatternSide,
) -> Decimal | None:
    """
    仅在突破「比上次确认更高/更低」的摆动端点时，返回当时的结构保护价。
    避免同一段结构里因更高强低点而连续上移。
    """
    series = window[-rules.higher_high.lookback :]
    if len(series) < 10:
        return None
    highs, lows = _structure_pivots(series, rules)
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows

    if direction == PatternSide.LONG:
        if not _is_rising(highs, min_h) or not _is_rising(lows, min_l):
            return None
        last_broken_high: Decimal | None = None
        anchor: Decimal | None = None
        for i, bar in enumerate(series):
            prior_highs = [p for p in highs if p.index < i]
            prior_lows = [p for p in lows if p.index < i]
            if len(prior_highs) < min_h or len(prior_lows) < min_l:
                continue
            if not _is_rising(prior_highs, min_h) or not _is_rising(prior_lows, min_l):
                continue
            swing_high = prior_highs[-1].price
            if bar.close <= swing_high:
                continue
            if last_broken_high is None or swing_high > last_broken_high:
                anchor = prior_lows[-1].price
                last_broken_high = swing_high
        return anchor

    if not _is_falling(highs, min_h) or not _is_falling(lows, min_l):
        return None
    last_broken_low: Decimal | None = None
    anchor = None
    for i, bar in enumerate(series):
        prior_highs = [p for p in highs if p.index < i]
        prior_lows = [p for p in lows if p.index < i]
        if len(prior_highs) < min_h or len(prior_lows) < min_l:
            continue
        if not _is_falling(prior_highs, min_h) or not _is_falling(prior_lows, min_l):
            continue
        swing_low = prior_lows[-1].price
        if bar.close >= swing_low:
            continue
        if last_broken_low is None or swing_low < last_broken_low:
            anchor = prior_highs[-1].price
            last_broken_low = swing_low
    return anchor
