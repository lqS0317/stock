"""更高周期方向门禁：5m 信号需与 15m 结构同向。"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from enum import Enum

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.higher_high import _is_falling, _is_rising, _structure_pivots
from paper_observer.patterns.pivots import candles_after_structure_reset
from paper_observer.patterns.reclaim import detect_reset_reclaim
from paper_observer.patterns.trend_invalidation import _keep_falling, _keep_rising
from paper_observer.patterns.types import PatternSide, PatternSignal


class HtfBias(str, Enum):
    RISING = "rising"
    FALLING = "falling"
    NEUTRAL = "neutral"


def _interval_delta(interval: str) -> timedelta:
    if interval == "1m":
        return timedelta(minutes=1)
    if interval == "5m":
        return timedelta(minutes=5)
    if interval == "15m":
        return timedelta(minutes=15)
    raise ValueError(f"unsupported interval: {interval}")


def scale_rules_to_htf(rules: PatternRuleSet, factor: float) -> PatternRuleSet:
    """把执行周期根数按更高周期换算（5m→15m 约 ÷3）。"""
    if factor <= 1:
        return rules

    def scale(n: int, *, floor: int = 1) -> int:
        return max(floor, int(round(n / factor)))

    box = replace(
        rules.box,
        lookback=scale(rules.box.lookback),
        min_lookback=scale(rules.box.min_lookback),
        retest_max_bars=scale(rules.box.retest_max_bars),
    )
    if box.min_lookback > box.lookback:
        box = replace(box, min_lookback=box.lookback)
    return replace(
        rules,
        structure_reset_lookback=scale(rules.structure_reset_lookback),
        box=box,
        higher_high=replace(
            rules.higher_high,
            lookback=scale(rules.higher_high.lookback),
        ),
        reclaim=replace(
            rules.reclaim,
            min_wave_leg_bars=scale(rules.reclaim.min_wave_leg_bars, floor=2),
        ),
    )


def htf_rules_for(rules: PatternRuleSet) -> PatternRuleSet | None:
    """若配置了更高过滤周期，返回换算后的规则；否则 None。"""
    htf = (rules.filter_interval or "").strip()
    if not htf or htf == rules.interval:
        return None
    factor = _interval_delta(htf) / _interval_delta(rules.interval)
    return scale_rules_to_htf(rules, float(factor))


def resolve_htf_bias(candles: list[ClosedCandle], rules: PatternRuleSet) -> HtfBias:
    """根据更高周期强摆动判断涨/跌/中性。"""
    if len(candles) < 20:
        return HtfBias.NEUTRAL
    min_h = rules.higher_high.min_swing_highs
    min_l = rules.higher_high.min_swing_lows

    long_window = candles_after_structure_reset(candles, rules, PatternSide.LONG)
    long_series = long_window[-rules.higher_high.lookback :]
    highs, lows = _structure_pivots(long_series, rules)
    rising_h = _keep_rising(highs)
    rising_l = _keep_rising(lows)
    rising = (
        len(rising_h) >= min_h
        and len(rising_l) >= min_l
        and _is_rising(rising_h, min_h)
        and _is_rising(rising_l, min_l)
    )

    short_window = candles_after_structure_reset(candles, rules, PatternSide.SHORT)
    short_series = short_window[-rules.higher_high.lookback :]
    highs_s, lows_s = _structure_pivots(short_series, rules)
    falling_h = _keep_falling(highs_s)
    falling_l = _keep_falling(lows_s)
    falling = (
        len(falling_h) >= min_h
        and len(falling_l) >= min_l
        and _is_falling(falling_h, min_h)
        and _is_falling(falling_l, min_l)
    )

    if rising and not falling:
        return HtfBias.RISING
    if falling and not rising:
        return HtfBias.FALLING
    return HtfBias.NEUTRAL


def filter_signals_by_htf_bias(
    signals: list[PatternSignal],
    htf_candles: list[ClosedCandle] | None,
    rules: PatternRuleSet,
) -> list[PatternSignal]:
    """
    5m 做多时：15m 仍明确下跌则跳过，除非 15m 自身也出现见底破横盘/波段多。
    5m 做空时：镜像。
    未配置更高周期或 K 线不足时不过滤。
    """
    if not signals or not htf_candles or len(htf_candles) < 20:
        return signals
    htf_rules = htf_rules_for(rules)
    if htf_rules is None:
        return signals

    bias = resolve_htf_bias(htf_candles, htf_rules)
    htf_reclaim = detect_reset_reclaim(htf_candles, htf_rules)
    htf_allows_long = bias != HtfBias.FALLING or (
        htf_reclaim is not None and htf_reclaim.side == PatternSide.LONG
    )
    htf_allows_short = bias != HtfBias.RISING or (
        htf_reclaim is not None and htf_reclaim.side == PatternSide.SHORT
    )

    out: list[PatternSignal] = []
    for signal in signals:
        if signal.side == PatternSide.LONG and not htf_allows_long:
            continue
        if signal.side == PatternSide.SHORT and not htf_allows_short:
            continue
        out.append(signal)
    return out
