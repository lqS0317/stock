"""买入后浮动表现指标（仅使用已收盘 K 线）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from paper_observer.journal.models import SimulatedBuy
from paper_observer.market.models import ClosedCandle


@dataclass(frozen=True)
class PostEntryMetrics:
    floating_change_pct: float
    max_gain_pct: float
    max_drawdown_pct: float
    hold_duration_seconds: int


def candles_after_entry(
    candles: list[ClosedCandle],
    entry_time: datetime,
    *,
    now: datetime | None = None,
) -> list[ClosedCandle]:
    """入口之后且已收盘的 K 线；排除未收盘棒。"""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    entry = entry_time if entry_time.tzinfo else entry_time.replace(tzinfo=timezone.utc)
    out: list[ClosedCandle] = []
    for c in candles:
        ct = c.close_time if c.close_time.tzinfo else c.close_time.replace(tzinfo=timezone.utc)
        ot = c.open_time if c.open_time.tzinfo else c.open_time.replace(tzinfo=timezone.utc)
        if ct > current:
            continue
        if ot >= entry or ct >= entry:
            if ct >= entry:
                out.append(c)
    return sorted(out, key=lambda x: x.open_time)


def compute_metrics(
    buy: SimulatedBuy,
    candles: list[ClosedCandle],
    *,
    now: datetime | None = None,
) -> PostEntryMetrics:
    """计算浮动涨跌幅、最高涨幅、最大回撤与持有时长。"""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    entry = buy.entry_time if buy.entry_time.tzinfo else buy.entry_time.replace(tzinfo=timezone.utc)
    after = candles_after_entry(candles, entry, now=current)
    buy_price = buy.buy_price
    if buy_price <= 0:
        raise ValueError("buy_price must be positive")

    if not after:
        hold = int((current - entry).total_seconds())
        return PostEntryMetrics(0.0, 0.0, 0.0, max(hold, 0))

    latest_close = after[-1].close
    max_high = max(c.high for c in after)
    min_low = min(c.low for c in after)

    if buy.side == "short":
        floating = float((buy_price - latest_close) / buy_price * Decimal("100"))
        max_gain = float((buy_price - min_low) / buy_price * Decimal("100"))
        max_dd = float((buy_price - max_high) / buy_price * Decimal("100"))
    else:
        floating = float((latest_close - buy_price) / buy_price * Decimal("100"))
        max_gain = float((max_high - buy_price) / buy_price * Decimal("100"))
        max_dd = float((min_low - buy_price) / buy_price * Decimal("100"))
    hold = int((current - entry).total_seconds())
    return PostEntryMetrics(floating, max_gain, max_dd, max(hold, 0))


def price_change_pct(
    buy_price: Decimal,
    last_price: Decimal,
    *,
    side: str = "long",
) -> float:
    """当前价相对买入价的涨跌幅，单位是百分比。"""
    if buy_price <= 0:
        raise ValueError("buy_price must be positive")
    delta = (
        buy_price - last_price
        if side == "short"
        else last_price - buy_price
    )
    return float(delta / buy_price * Decimal("100"))


def format_hold_duration(seconds: int) -> str:
    """人类可读持有时长。"""
    seconds = max(0, seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}天")
    if hours or days:
        parts.append(f"{hours}小时")
    parts.append(f"{minutes}分钟")
    return "".join(parts)
