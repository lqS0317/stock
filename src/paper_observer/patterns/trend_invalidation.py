"""趋势失效过滤：跌破抬高趋势前低则禁多，涨破下跌趋势前高则禁空。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.higher_high import _is_falling, _is_rising, _structure_pivots
from paper_observer.patterns.pivots import SwingPivot
from paper_observer.patterns.types import PatternSide, PatternSignal


def _search_window(candles: list[ClosedCandle], rules: PatternRuleSet) -> list[ClosedCandle]:
    n = getattr(rules, "structure_reset_lookback", rules.higher_high.lookback * 3)
    if len(candles) > n:
        return candles[-n:]
    return list(candles)


def _keep_rising(pivots: list[SwingPivot]) -> list[SwingPivot]:
    """只保留创新高的点，抹掉趋势中的次高毛刺。"""
    out: list[SwingPivot] = []
    for pivot in pivots:
        if not out or pivot.price > out[-1].price:
            out.append(pivot)
    return out


def _keep_falling(pivots: list[SwingPivot]) -> list[SwingPivot]:
    """只保留创新低的点，抹掉趋势中的次低毛刺。"""
    out: list[SwingPivot] = []
    for pivot in pivots:
        if not out or pivot.price < out[-1].price:
            out.append(pivot)
    return out


def _long_broken_support(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> Decimal | None:
    """
    窗口内最高强高点视为趋势峰；峰前最近一个更高低点为支撑。
    若峰后已有收盘跌破该支撑，返回该支撑价；否则 None。
    """
    window = _search_window(candles, rules)
    if len(window) < 10:
        return None
    highs, lows = _structure_pivots(window, rules)
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if len(highs) < 2 or len(lows) < 2:
        return None

    peak = highs[-1]
    if lows[-1].index > peak.index:
        return None  # 已确认新低点，不再沿用上一段跌破支撑的禁令。
    highs_into = _keep_rising([h for h in highs if h.index <= peak.index])
    lows_before = _keep_rising([low for low in lows if low.index < peak.index])
    if len(highs_into) < 2 or len(lows_before) < 2:
        return None

    need_h = min(min_h, len(highs_into))
    need_l = min(min_l, len(lows_before))
    if need_h < 2 or need_l < 2:
        return None
    if not _is_rising(highs_into, need_h) or not _is_rising(lows_before, need_l):
        return None

    support = lows_before[-1]
    if support.price <= lows_before[-2].price:
        return None

    after_peak = window[peak.index + 1 :]
    if not after_peak:
        return None
    if not any(bar.close < support.price for bar in after_peak):
        return None
    return support.price


def _short_broken_resistance(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> Decimal | None:
    """镜像：最低强低点为趋势谷，谷前最近更低高点为阻力；谷后收盘涨破则返回阻力价。"""
    window = _search_window(candles, rules)
    if len(window) < 10:
        return None
    highs, lows = _structure_pivots(window, rules)
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows
    if len(highs) < 2 or len(lows) < 2:
        return None

    trough = lows[-1]
    if highs[-1].index > trough.index:
        return None
    lows_into = _keep_falling([low for low in lows if low.index <= trough.index])
    highs_before = _keep_falling([h for h in highs if h.index < trough.index])
    if len(lows_into) < 2 or len(highs_before) < 2:
        return None

    need_h = min(min_h, len(highs_before))
    need_l = min(min_l, len(lows_into))
    if need_h < 2 or need_l < 2:
        return None
    if not _is_falling(lows_into, need_l) or not _is_falling(highs_before, need_h):
        return None

    resistance = highs_before[-1]
    if resistance.price >= highs_before[-2].price:
        return None

    after_trough = window[trough.index + 1 :]
    if not after_trough:
        return None
    if not any(bar.close > resistance.price for bar in after_trough):
        return None
    return resistance.price


def is_long_blocked_by_broken_trend(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> bool:
    """抬高趋势的前低被收盘跌破后，且现价仍在其下 → 禁止新开多。"""
    level = _long_broken_support(candles, rules)
    if level is None:
        return False
    return candles[-1].close < level


def is_short_blocked_by_broken_trend(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> bool:
    """下跌趋势的前高被收盘涨破后，且现价仍在其上 → 禁止新开空。"""
    level = _short_broken_resistance(candles, rules)
    if level is None:
        return False
    return candles[-1].close > level


def filter_signals_by_trend_validity(
    signals: list[PatternSignal],
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> list[PatternSignal]:
    """过滤掉已被结构失效禁止的一侧信号。"""
    if not signals:
        return signals
    block_long = is_long_blocked_by_broken_trend(candles, rules)
    block_short = is_short_blocked_by_broken_trend(candles, rules)
    if not block_long and not block_short:
        return signals
    out: list[PatternSignal] = []
    for signal in signals:
        if signal.side == PatternSide.LONG and block_long:
            continue
        if signal.side == PatternSide.SHORT and block_short:
            continue
        out.append(signal)
    return out
