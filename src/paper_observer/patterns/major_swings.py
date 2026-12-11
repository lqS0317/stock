"""大波段 ZigZag：抹平中间碎步，只保留幅度够的高低点。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.pivots import SwingPivot

# 相对转折至少这么大，才算一波；用于抹平 SOXL 中段那种来回毛刺。
_DEFAULT_MIN_REVERSAL_PCT = Decimal("3.0")


def min_reversal_pct(rules: PatternRuleSet) -> Decimal:
    box_amp = getattr(rules.box, "max_amplitude_pct", None)
    if box_amp is None:
        return _DEFAULT_MIN_REVERSAL_PCT
    # 至少 3%，也不低于箱体振幅的一半。
    return max(_DEFAULT_MIN_REVERSAL_PCT, Decimal(str(box_amp)) / Decimal("2"))


def extract_major_swings(
    candles: list[ClosedCandle],
    *,
    min_reversal_pct: Decimal = _DEFAULT_MIN_REVERSAL_PCT,
) -> list[SwingPivot]:
    """
    从序列起点做 ZigZag。
    起点取前几根里的最低点（多头结构常见），随后按 high/low 追踪，
    反向回撤达到 min_reversal_pct 才确认上一端点。
    """
    if len(candles) < 3 or min_reversal_pct <= 0:
        return []

    start_i = 0
    start_low = candles[0].low
    for i, bar in enumerate(candles[: min(5, len(candles))]):
        if bar.low < start_low or (bar.low == start_low and i < start_i):
            start_i = i
            start_low = bar.low

    swings: list[SwingPivot] = [
        SwingPivot(kind="low", index=start_i, price=start_low, time=candles[start_i].open_time)
    ]
    direction = "up"
    ext_i = start_i
    ext_price = candles[start_i].high

    for i in range(start_i + 1, len(candles)):
        bar = candles[i]
        if direction == "up":
            if bar.high >= ext_price:
                ext_i = i
                ext_price = bar.high
            elif ext_price > 0 and (ext_price - bar.low) / ext_price * Decimal(
                "100"
            ) >= min_reversal_pct:
                swings.append(
                    SwingPivot(
                        kind="high",
                        index=ext_i,
                        price=ext_price,
                        time=candles[ext_i].open_time,
                    )
                )
                direction = "down"
                ext_i = i
                ext_price = bar.low
        else:
            if bar.low <= ext_price:
                ext_i = i
                ext_price = bar.low
            elif ext_price > 0 and (bar.high - ext_price) / ext_price * Decimal(
                "100"
            ) >= min_reversal_pct:
                swings.append(
                    SwingPivot(
                        kind="low",
                        index=ext_i,
                        price=ext_price,
                        time=candles[ext_i].open_time,
                    )
                )
                direction = "up"
                ext_i = i
                ext_price = bar.high

    # 末段未反转也足够远时，把运行极值收成端点（否则峰顶 46.49 会丢）。
    last = swings[-1]
    if direction == "up" and ext_price > last.price:
        move = (ext_price - last.price) / last.price * Decimal("100")
        if move >= min_reversal_pct:
            swings.append(
                SwingPivot(
                    kind="high",
                    index=ext_i,
                    price=ext_price,
                    time=candles[ext_i].open_time,
                )
            )
    elif direction == "down" and ext_price < last.price:
        move = (last.price - ext_price) / last.price * Decimal("100")
        if move >= min_reversal_pct:
            swings.append(
                SwingPivot(
                    kind="low",
                    index=ext_i,
                    price=ext_price,
                    time=candles[ext_i].open_time,
                )
            )
    return swings


def first_major_high_exit_level(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> Decimal | None:
    """
    多头：结构低点后的「第一波段高」；仅当后面又 innov 出更高的大波段高时返回该价，
    用作跌破出场（止损/止盈）参考。中间碎高点忽略。
    """
    swings = extract_major_swings(candles, min_reversal_pct=min_reversal_pct(rules))
    highs = [s for s in swings if s.kind == "high"]
    if len(highs) < 2:
        return None
    first = highs[0]
    later = highs[-1]
    if later.price <= first.price:
        return None
    if later.index <= first.index:
        return None
    return first.price


def first_major_low_exit_level(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> Decimal | None:
    """空头镜像：第一波段低，仅当后面又 innov 出更低的大波段低时返回。"""
    if len(candles) < 3:
        return None
    from paper_observer.market.models import ClosedCandle as CC

    ceiling = max(c.high for c in candles) + Decimal("1")
    mirrored = [
        CC(
            symbol=c.symbol,
            open_time=c.open_time,
            close_time=c.close_time,
            open=ceiling - c.open,
            high=ceiling - c.low,
            low=ceiling - c.high,
            close=ceiling - c.close,
            volume=c.volume,
        )
        for c in candles
    ]
    level = first_major_high_exit_level(mirrored, rules)
    if level is None:
        return None
    return ceiling - level
