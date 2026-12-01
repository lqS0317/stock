"""轮询辅助：丢弃未收盘 K 线，缺棒失败关闭。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from paper_observer.market.models import ClosedCandle


def drop_forming_candles(
    candles: list[ClosedCandle], *, now: datetime | None = None
) -> list[ClosedCandle]:
    """丢弃 close_time 仍在未来的未收盘 K 线。"""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    closed: list[ClosedCandle] = []
    for c in candles:
        close_time = c.close_time
        if close_time.tzinfo is None:
            close_time = close_time.replace(tzinfo=timezone.utc)
        if close_time <= current:
            closed.append(c)
    return closed


def has_missing_bars(
    candles: list[ClosedCandle], *, interval: timedelta = timedelta(minutes=15)
) -> bool:
    """检测相邻已收盘 K 线是否存在缺棒（按 open_time 间隔）。"""
    if len(candles) < 2:
        return False
    ordered = sorted(candles, key=lambda c: c.open_time)
    for prev, cur in zip(ordered, ordered[1:]):
        expected = prev.open_time + interval
        # 允许毫秒误差
        delta = abs((cur.open_time - expected).total_seconds())
        if delta > 1:
            return True
    return False


def require_closed_contiguous(
    candles: list[ClosedCandle],
    *,
    now: datetime | None = None,
    interval: timedelta = timedelta(minutes=15),
) -> list[ClosedCandle] | None:
    """返回已收盘且连续的序列；若缺棒或结果为空则失败关闭返回 None。"""
    closed = drop_forming_candles(candles, now=now)
    if not closed:
        return None
    if has_missing_bars(closed, interval=interval):
        return None
    return sorted(closed, key=lambda c: c.open_time)
