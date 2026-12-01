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


def _extract(
    candles: list[ClosedCandle], *, kind: str, left: int, right: int
) -> list[SwingPivot]:
    if left < 1 or right < 1:
        raise ValueError("pivot left/right must be >= 1")
    n = len(candles)
    out: list[SwingPivot] = []
    for i in range(left, n - right):
        if kind == "low":
            price = candles[i].low
            ok = all(price < candles[j].low for j in range(i - left, i)) and all(
                price < candles[j].low for j in range(i + 1, i + right + 1)
            )
        else:
            price = candles[i].high
            ok = all(price > candles[j].high for j in range(i - left, i)) and all(
                price > candles[j].high for j in range(i + 1, i + right + 1)
            )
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
