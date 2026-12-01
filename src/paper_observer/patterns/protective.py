"""持仓保护价：箱体优先，否则用最近的波段低点。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.box_breakout import box_range_low
from paper_observer.patterns.higher_high import previous_swing_low


def resolve_protective_price(
    candles: list[ClosedCandle], rules: PatternRuleSet
) -> Decimal | None:
    """按最新一根之前的结构给出保护价。本根收盘只用来判断是否跌破。"""
    if len(candles) < 2:
        return None
    prior = candles[:-1]
    lookback = rules.box.lookback
    if len(prior) >= lookback:
        boxed = box_range_low(prior[-lookback:], rules)
        if boxed is not None:
            return boxed
    return previous_swing_low(prior, rules)
