"""分形摆动高低点提取（纯函数）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from paper_observer.market.models import ClosedCandle


@dataclass(frozen=True)
class SwingPivot:
    kind: str  # "high" | "low"
    index: int
    price: Decimal
    time: datetime


def extract_pivot_lows(
    candles: list[ClosedCandle], *, left: int = 2, right: int = 2
) -> list[SwingPivot]:
    """提取分形低点：比左右各 left/right 根邻居的 low 更低。"""
    return _extract(candles, kind="low", left=left, right=right)


def extract_pivot_highs(
    candles: list[ClosedCandle], *, left: int = 2, right: int = 2
) -> list[SwingPivot]:
    """提取分形高点：比左右各 left/right 根邻居的 high 更高。"""
    return _extract(candles, kind="high", left=left, right=right)


def extract_strong_pivot_lows(
    candles: list[ClosedCandle],
    *,
    left: int = 2,
    right: int = 2,
    min_wick_ratio: Decimal = Decimal("0.30"),
) -> list[SwingPivot]:
    """分形低点还需明显下影线，或后续收盘突破该棒高点。"""
    out: list[SwingPivot] = []
    highs = extract_pivot_highs(candles, left=left, right=right)
    for pivot in extract_pivot_lows(candles, left=left, right=right):
        candle = candles[pivot.index]
        span = candle.high - candle.low
        if span <= 0:
            continue
        lower_wick = min(candle.open, candle.close) - candle.low
        wick_rejection = (
            lower_wick / span >= min_wick_ratio
            and candle.close >= candle.low + span / Decimal("2")
        )
        reversal = any(
            candles[i].close > candle.high
            for i in range(
                pivot.index + 1,
                min(len(candles), pivot.index + right + 1),
            )
        )
        prior_highs = [high for high in highs if high.index < pivot.index]
        structure_break = bool(prior_highs) and any(
            candles[i].close > prior_highs[-1].price
            for i in range(
                pivot.index + 1,
                min(len(candles), pivot.index + right + 1),
            )
        )
        if wick_rejection or reversal or structure_break:
            out.append(pivot)
    return out


def extract_strong_pivot_highs(
    candles: list[ClosedCandle],
    *,
    left: int = 2,
    right: int = 2,
    min_wick_ratio: Decimal = Decimal("0.30"),
) -> list[SwingPivot]:
    """分形高点还需明显上影线，或后续收盘跌破该棒低点。"""
    out: list[SwingPivot] = []
    lows = extract_pivot_lows(candles, left=left, right=right)
    for pivot in extract_pivot_highs(candles, left=left, right=right):
        candle = candles[pivot.index]
        span = candle.high - candle.low
        if span <= 0:
            continue
        upper_wick = candle.high - max(candle.open, candle.close)
        wick_rejection = (
            upper_wick / span >= min_wick_ratio
            and candle.close <= candle.low + span / Decimal("2")
        )
        reversal = any(
            candles[i].close < candle.low
            for i in range(
                pivot.index + 1,
                min(len(candles), pivot.index + right + 1),
            )
        )
        prior_lows = [low for low in lows if low.index < pivot.index]
        structure_break = bool(prior_lows) and any(
            candles[i].close < prior_lows[-1].price
            for i in range(
                pivot.index + 1,
                min(len(candles), pivot.index + right + 1),
            )
        )
        if wick_rejection or reversal or structure_break:
            out.append(pivot)
    return out


def _extract(
    candles: list[ClosedCandle], *, kind: str, left: int, right: int
) -> list[SwingPivot]:
    if left < 1 or right < 1:
        raise ValueError("pivot left/right must be >= 1")
    n = len(candles)
    out: list[SwingPivot] = []
    for i in range(left, n - right):
        window = range(i - left, i + right + 1)
        if kind == "low":
            price = candles[i].low
            # 窗口内真正最低（同价取最左），避免双底同价漏掉，也避免横盘毛刺乱出点。
            min_price = min(candles[j].low for j in window)
            first = min(j for j in window if candles[j].low == min_price)
            ok = price == min_price and first == i
        else:
            price = candles[i].high
            max_price = max(candles[j].high for j in window)
            first = min(j for j in window if candles[j].high == max_price)
            ok = price == max_price and first == i
        if ok:
            out.append(
                SwingPivot(
                    kind=kind,
                    index=i,
                    price=price,
                    time=candles[i].open_time,
                )
            )
    return out


def candles_after_structure_reset(
    candles: list[ClosedCandle],
    rules: "PatternRuleSet",
    side: "PatternSide",
    *,
    include_equal_box_touches: bool = False,
) -> list[ClosedCandle]:
    """从最近确认的同侧强拐点截取结构，不要求刷新窗口极值。"""
    from paper_observer.patterns.types import PatternSide

    if not candles:
        return []
    search_n = getattr(rules, "structure_reset_lookback", rules.box.lookback * 3)
    search = candles[-search_n:] if len(candles) > search_n else list(candles)
    left = rules.pivot.left
    right = rules.pivot.right
    wick = rules.pivot.min_wick_ratio
    if side == PatternSide.LONG:
        pivots = extract_strong_pivot_lows(
            search, left=left, right=right, min_wick_ratio=wick
        )
    else:
        pivots = extract_strong_pivot_highs(
            search, left=left, right=right, min_wick_ratio=wick
        )
    if not pivots:
        return search
    anchor = pivots[-1]
    if include_equal_box_touches:
        # 同价反复触碰仍是同一箱沿；只为验证箱体保留连续同价触点。
        for earlier in reversed(pivots[:-1]):
            if earlier.price != anchor.price:
                break
            anchor = earlier
    return search[anchor.index :]
