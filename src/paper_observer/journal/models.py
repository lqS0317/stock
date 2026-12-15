"""模拟买入日志模型。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class SimulatedBuy:
    id: int
    symbol: str
    pattern_tag: str
    buy_price: Decimal
    projected_price: Decimal | None
    entry_time: datetime
    rule_version: str
    status: str
    created_at: datetime
    protective_price: Decimal | None = None
    sell_price: Decimal | None = None
    sell_time: datetime | None = None
    quote_usdt: Decimal | None = None
    side: str = "long"
    entry_order_id: str | None = None
    stop_order_id: str | None = None
    position_qty: Decimal | None = None
    box_reentry_price: Decimal | None = None
    paper_checked_at: datetime | None = None
