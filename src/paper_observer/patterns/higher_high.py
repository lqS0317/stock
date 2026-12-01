"""高低点抬高：确认结构后按预测回踩触发模拟买入（纯函数）。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.pivots import SwingPivot, extract_pivot_highs, extract_pivot_lows
from paper_observer.patterns.types import PatternSignal, PatternTag


def _is_rising(pivots: list[SwingPivot], need: int) -> bool:
    if len(pivots) < need:
        return False
    recent = pivots[-need:]
    return all(recent[i].price < recent[i + 1].price for i in range(len(recent) - 1))


def _project_pullback(swing_lows: list[SwingPivot], min_lows: int) -> Decimal | None:
    n = max(2, min_lows)
    if len(swing_lows) < n:
        return None
    recent = swing_lows[-n:]
    rises = [recent[i].price - recent[i - 1].price for i in range(1, len(recent))]
    if not rises:
        return None
    avg_rise = sum(rises, Decimal("0")) / Decimal(len(rises))
    return recent[-1].price - avg_rise


def previous_swing_low(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> Decimal | None:
    """抬高结构仍成立时，返回最近一个波段低点。"""
    if len(candles) < 10:
        return None
    left = rules.pivot.left
    right = rules.pivot.right
    highs = extract_pivot_highs(candles, left=left, right=right)
    lows = extract_pivot_lows(candles, left=left, right=right)
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if not _is_rising(highs, min_h) or not _is_rising(lows, min_l):
        return None
    return lows[-1].price


def detect_higher_high(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> PatternSignal | None:
    """
    1) 需要足够抬高的摆动高低点；
    2) 收盘突破前高仅确认结构，不买入；
    3) 预测回踩 = 最新摆动低点 - 最近抬升均值；
    4) 只有最新一根已收盘 K 线从区间外进入预测价 ±tolerance%（含边界）才买入。
    """
    if len(candles) < 10:
        return None

    left = rules.pivot.left
    right = rules.pivot.right
    highs = extract_pivot_highs(candles, left=left, right=right)
    lows = extract_pivot_lows(candles, left=left, right=right)

    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if not _is_rising(highs, min_h) or not _is_rising(lows, min_l):
        return None

    # 找到“确认棒”：收盘价首次严格高于确认前的最新摆动高点
    confirm_idx: int | None = None
    for i, bar in enumerate(candles):
        prior_highs = [p for p in highs if p.index < i]
        if len(prior_highs) < min_h:
            continue
        if not _is_rising(prior_highs, min_h):
            continue
        prior_lows = [p for p in lows if p.index < i]
        if len(prior_lows) < min_l or not _is_rising(prior_lows, min_l):
            continue
        last_swing_high = prior_highs[-1].price
        if bar.close > last_swing_high:
            confirm_idx = i
            break

    if confirm_idx is None:
        return None

    # 确认当下用于投影的抬高低点
    lows_at_confirm = [p for p in lows if p.index < confirm_idx]
    projected = _project_pullback(lows_at_confirm, min_l)
    if projected is None or projected <= 0:
        return None

    tol = Decimal(str(rules.higher_high.pullback_tolerance_pct)) / Decimal("100")
    low_band = projected * (Decimal("1") - tol)
    high_band = projected * (Decimal("1") + tol)

    # 只在最新一根已收盘 K 线首次进入区间时买入。更早的触价只作历史，不补记。
    if confirm_idx >= len(candles) - 1:
        return None
    latest = candles[-1]
    previous = candles[-2]
    entered = low_band <= latest.close <= high_band
    already_inside = low_band <= previous.close <= high_band
    if not entered or already_inside:
        return None
    return PatternSignal(
        symbol=latest.symbol,
        pattern_tag=PatternTag.HIGHER_HIGH,
        buy_price=latest.close,
        projected_price=projected,
        signal_time=latest.close_time,
        rule_version=rules.rule_version,
    )
