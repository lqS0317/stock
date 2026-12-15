"""形态信号类型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum


class PatternTag(str, Enum):
    BOX_BREAKOUT = "box_breakout"
    BOX_BREAKDOWN = "box_breakdown"
    RANGE_BREAKOUT = "range_breakout"
    RANGE_BREAKDOWN = "range_breakdown"
    HIGHER_HIGH = "higher_high"
    LOWER_LOW = "lower_low"


class PatternSide(str, Enum):
    LONG = "long"
    SHORT = "short"


@dataclass(frozen=True)
class PatternSignal:
    symbol: str
    pattern_tag: PatternTag
    buy_price: Decimal
    projected_price: Decimal | None
    signal_time: datetime
    rule_version: str
    protective_price: Decimal | None = None
    side: PatternSide = PatternSide.LONG
    strong_structure: bool = False
    box_reentry_price: Decimal | None = None
