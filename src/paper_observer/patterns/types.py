"""形态信号类型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum


class PatternTag(str, Enum):
    BOX_BREAKOUT = "box_breakout"
    HIGHER_HIGH = "higher_high"


@dataclass(frozen=True)
class PatternSignal:
    symbol: str
    pattern_tag: PatternTag
    buy_price: Decimal
    projected_price: Decimal | None
    signal_time: datetime
    rule_version: str
