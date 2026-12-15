"""高低点抬高：确认结构后按预测回踩触发模拟买入（纯函数）。"""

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
)
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag


def _is_rising(pivots: list[SwingPivot], need: int) -> bool:
    if len(pivots) < need:
        return False
    recent = pivots[-need:]
    return all(recent[i].price < recent[i + 1].price for i in range(len(recent) - 1))


def is_strong_trend(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    side: PatternSide,
) -> bool:
    """强结构走势：同向至少三组递进的强高点和强低点。"""
    if len(candles) < 10:
        return False
    highs, lows = _structure_pivots(candles, rules)
    need_h = rules.higher_high.min_swing_highs
    need_l = rules.higher_high.min_swing_lows
    if side == PatternSide.LONG:
        return _is_rising(highs, need_h) and _is_rising(lows, need_l)
    return _is_falling(highs, need_h) and _is_falling(lows, need_l)


def _is_falling(pivots: list[SwingPivot], need: int) -> bool:
    if len(pivots) < need:
        return False
    recent = pivots[-need:]
    return all(recent[i].price > recent[i + 1].price for i in range(len(recent) - 1))


def _structure_pivots(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> tuple[list[SwingPivot], list[SwingPivot]]:
    left = rules.pivot.left
    right = rules.pivot.right
    if rules.rule_version == "v3":
        highs = extract_strong_pivot_highs(
            candles,
            left=left,
            right=right,
            min_wick_ratio=rules.pivot.min_wick_ratio,
        )
        lows = extract_strong_pivot_lows(
            candles,
            left=left,
            right=right,
            min_wick_ratio=rules.pivot.min_wick_ratio,
        )
        return highs, lows
    return (
        extract_pivot_highs(candles, left=left, right=right),
        extract_pivot_lows(candles, left=left, right=right),
    )


def _clears_newer_pivot(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    confirm_idx: int,
    side: PatternSide,
    entry_close: Decimal,
) -> bool:
    """旧结构确认后若又形成普通端点，入场必须先收盘突破该最新端点。"""
    extractor = (
        extract_pivot_highs if side == PatternSide.LONG else extract_pivot_lows
    )
    pivots = extractor(candles, left=rules.pivot.left, right=rules.pivot.right)
    newer = [pivot for pivot in pivots if pivot.index > confirm_idx]
    if not newer:
        return True
    barrier = newer[-1].price
    if side == PatternSide.LONG:
        return entry_close > barrier
    return entry_close < barrier


def _entry_pair(
    candles: list[ClosedCandle],
    entry_candles: list[ClosedCandle] | None,
    confirm_idx: int,
) -> tuple[ClosedCandle, ClosedCandle] | None:
    if entry_candles is None:
        if confirm_idx >= len(candles) - 2:
            return None
        return candles[-2], candles[-1]
    if len(entry_candles) < 2:
        return None
    pullback, latest = entry_candles[-2:]
    # 不把小时结构确认之前发生的回踩当成可交易的回踩。
    if pullback.open_time < candles[confirm_idx].close_time:
        return None
    return pullback, latest


def previous_swing_low(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> Decimal | None:
    """抬高结构仍成立时，返回最近一个波段低点。"""
    if len(candles) < 10:
        return None
    highs, lows = _structure_pivots(candles, rules)
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if not _is_rising(highs, min_h) or not _is_rising(lows, min_l):
        return None
    return lows[-1].price


def detect_higher_high(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    entry_candles: list[ClosedCandle] | None = None,
) -> PatternSignal | None:
    """
    1) 需要足够抬高的摆动高低点；
    2) 收盘突破前高仅确认结构，不买入；
    3) 回踩区域以确认时的最新摆动低点为中心；
    4) 回踩棒触及区域且未收破下沿，下一根收盘转强才买入。
    """
    if len(candles) < 10:
        return None

    # 多波段趋势需要左侧端点作背景；只允许当前低点对应的回踩位触发。
    candles = candles[-rules.higher_high.lookback :]
    highs, lows = _structure_pivots(candles, rules)

    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if not _is_rising(highs, min_h) or not _is_rising(lows, min_l):
        return None

    # 找到“确认棒”：收盘价首次严格高于确认前的最新摆动高点
    confirm_idx: int | None = None
    lag = rules.pivot.right if entry_candles is not None else 1
    for i, bar in enumerate(candles):
        prior_highs = [p for p in highs if p.index <= i - lag]
        if len(prior_highs) < min_h:
            continue
        if not _is_rising(prior_highs, min_h):
            continue
        prior_lows = [p for p in lows if p.index <= i - lag]
        if len(prior_lows) < min_l or not _is_rising(prior_lows, min_l):
            continue
        if rules.rule_version == "v3" and prior_lows[-1] != lows[-1]:
            continue
        last_swing_high = prior_highs[-1].price
        if bar.close > last_swing_high:
            confirm_idx = i
            break

    if confirm_idx is None:
        return None

    # 确认当下用于回踩和初始保护的最新抬高低点。
    lows_at_confirm = [p for p in lows if p.index <= confirm_idx - lag]
    if len(lows_at_confirm) < min_l:
        return None
    pullback_level = lows_at_confirm[-1].price
    if pullback_level <= 0:
        return None

    tol = Decimal(str(rules.higher_high.pullback_tolerance_pct)) / Decimal("100")
    low_band = pullback_level * (Decimal("1") - tol)
    high_band = pullback_level * (Decimal("1") + tol)

    # 最新两根必须依次完成“回踩”和“重新转强”，不补记历史信号。
    pair = _entry_pair(candles, entry_candles, confirm_idx)
    if pair is None:
        return None
    pullback, latest = pair
    touches_band = (
        low_band <= pullback.low <= high_band
        if rules.rule_version == "v3"
        else pullback.low <= high_band and pullback.high >= low_band
    )
    holds_band = pullback.close >= low_band
    turns_up = latest.close > pullback.close and latest.close > pullback_level
    if not touches_band or not holds_band or not turns_up:
        return None
    if not _clears_newer_pivot(
        candles,
        rules,
        confirm_idx=confirm_idx,
        side=PatternSide.LONG,
        entry_close=latest.close,
    ):
        return None
    return PatternSignal(
        symbol=latest.symbol,
        pattern_tag=PatternTag.HIGHER_HIGH,
        buy_price=latest.close,
        projected_price=pullback_level,
        signal_time=latest.close_time,
        rule_version=rules.rule_version,
        protective_price=pullback_level,
        strong_structure=True,
    )


def detect_lower_low(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
    *,
    entry_candles: list[ClosedCandle] | None = None,
) -> PatternSignal | None:
    """高低点下降：跌破确认后，反弹至最近高点并重新转弱时做空。"""
    candles = candles[-rules.higher_high.lookback :]
    if len(candles) < 10:
        return None
    highs, lows = _structure_pivots(candles, rules)
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if not _is_falling(highs, min_h) or not _is_falling(lows, min_l):
        return None

    confirm_idx: int | None = None
    lag = rules.pivot.right if entry_candles is not None else 1
    for i, bar in enumerate(candles):
        prior_highs = [p for p in highs if p.index <= i - lag]
        prior_lows = [p for p in lows if p.index <= i - lag]
        if not _is_falling(prior_highs, min_h) or not _is_falling(
            prior_lows, min_l
        ):
            continue
        if rules.rule_version == "v3" and prior_highs[-1] != highs[-1]:
            continue
        if bar.close < prior_lows[-1].price:
            confirm_idx = i
            break
    if confirm_idx is None:
        return None

    highs_at_confirm = [p for p in highs if p.index <= confirm_idx - lag]
    if len(highs_at_confirm) < min_h:
        return None
    pullback_level = highs_at_confirm[-1].price
    tolerance = (
        Decimal(str(rules.higher_high.pullback_tolerance_pct)) / Decimal("100")
    )
    low_band = pullback_level * (Decimal("1") - tolerance)
    high_band = pullback_level * (Decimal("1") + tolerance)
    pair = _entry_pair(candles, entry_candles, confirm_idx)
    if pair is None:
        return None
    rally, latest = pair
    touches_band = (
        low_band <= rally.high <= high_band
        if rules.rule_version == "v3"
        else rally.low <= high_band and rally.high >= low_band
    )
    holds_band = rally.close <= high_band
    turns_down = latest.close < rally.close and latest.close < pullback_level
    if not touches_band or not holds_band or not turns_down:
        return None
    if not _clears_newer_pivot(
        candles,
        rules,
        confirm_idx=confirm_idx,
        side=PatternSide.SHORT,
        entry_close=latest.close,
    ):
        return None
    return PatternSignal(
        symbol=latest.symbol,
        pattern_tag=PatternTag.LOWER_LOW,
        buy_price=latest.close,
        projected_price=pullback_level,
        signal_time=latest.close_time,
        rule_version=rules.rule_version,
        protective_price=pullback_level,
        side=PatternSide.SHORT,
        strong_structure=True,
    )
