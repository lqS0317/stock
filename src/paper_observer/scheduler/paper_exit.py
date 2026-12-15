"""模拟盘出场：按时间顺序处理标记价、1h 结构和 15m 锁盈。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.journal.models import SimulatedBuy
from paper_observer.market.models import ClosedCandle
from paper_observer.market.poller import require_closed_contiguous
from paper_observer.patterns.protective import (
    advance_protective_price,
    profit_step_protective_price,
    resolve_protective_price,
)
from paper_observer.patterns.types import PatternSide


MINUTE = timedelta(minutes=1)
MS = timedelta(milliseconds=1)


def new_checkpoint(now: datetime) -> datetime:
    """旧持仓从启用后的第一根完整分钟开始观察，不补记之前的成交。"""
    minute_start = now.replace(second=0, microsecond=0)
    if now > minute_start:
        minute_start += MINUTE
    return minute_start - MS


@dataclass(frozen=True)
class PaperExit:
    price: Decimal
    time: datetime
    reason: str


@dataclass(frozen=True)
class ProtectionProgress:
    checked_at: datetime
    protective_price: Decimal | None
    exit: PaperExit | None = None


def evaluate_paper_protection(
    buy: SimulatedBuy,
    rules: PatternRuleSet,
    *,
    checked_at: datetime,
    now: datetime,
    mark_candles: list[ClosedCandle],
    entry_candles: list[ClosedCandle],
    hourly_candles: list[ClosedCandle],
) -> ProtectionProgress:
    """只用已收盘的数据；同一分钟先检查原保护价，收盘后才更新它。"""
    long = buy.side == PatternSide.LONG.value
    side = PatternSide(buy.side)
    stop = buy.protective_price
    edge = buy.box_reentry_price
    entries = {
        bar.close_time: bar for bar in entry_candles
        if bar.symbol == buy.symbol and bar.close_time > buy.entry_time
    }
    hours = sorted(
        (bar for bar in hourly_candles if bar.symbol == buy.symbol),
        key=lambda bar: bar.close_time,
    )
    hourly_closes = {bar.close_time: bar for bar in hours}
    lookback = max(rules.structure_reset_lookback, rules.higher_high.lookback)

    for mark in sorted(mark_candles, key=lambda bar: bar.open_time):
        if mark.close_time <= checked_at:
            continue
        if (
            mark.close_time > now
            or mark.symbol != buy.symbol
            or mark.open_time != checked_at + MS
            or mark.close_time != mark.open_time + MINUTE - MS
        ):
            break
        if stop is not None and (mark.low <= stop if long else mark.high >= stop):
            # 估算成交：以触发价计；若开盘已跳过保护价，按更差的开盘价。
            price = min(stop, mark.open) if long else max(stop, mark.open)
            return ProtectionProgress(
                mark.close_time, stop, PaperExit(price, mark.close_time, "mark_stop")
            )

        hour = hourly_closes.get(mark.close_time)
        if hour is not None and hour.close_time > buy.entry_time:
            if edge is not None and (hour.close < edge if long else hour.close > edge):
                return ProtectionProgress(
                    mark.close_time, stop, PaperExit(hour.close, mark.close_time, "box_reentry")
                )
        entry_bar = entries.get(mark.close_time)
        boundary = mark.close_time + MS
        # 到了应有收盘的时刻但数据未到，留待下轮，避免跨过应更新保护价的收盘。
        if (boundary.minute % 15 == 0 and entry_bar is None) or (
            boundary.minute == 0 and hour is None
        ):
            break
        if hour is not None:
            window = [bar for bar in hours if bar.close_time <= mark.close_time][-lookback:]
            structure = require_closed_contiguous(window, now=mark.close_time, interval=60 * MINUTE)
            if structure is None:
                break
            stop = advance_protective_price(
                current=stop,
                candidate=resolve_protective_price(structure, rules, buy.pattern_tag, side),
                buy_price=buy.buy_price,
                side=side,
            )
        if entry_bar is not None:
            stop = advance_protective_price(
                current=stop,
                candidate=profit_step_protective_price(
                    buy_price=buy.buy_price, latest_price=entry_bar.close, side=side
                ),
                buy_price=buy.buy_price,
                side=side,
            )
        checked_at = mark.close_time
    return ProtectionProgress(checked_at, stop)
