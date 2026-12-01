"""箱体突破识别（纯函数，无 IO）。"""

from __future__ import annotations

from decimal import Decimal

from paper_observer.config.loader import PatternRuleSet
from paper_observer.market.models import ClosedCandle
from paper_observer.patterns.pivots import extract_pivot_lows
from paper_observer.patterns.types import PatternSignal, PatternTag


def box_range_low(window: list[ClosedCandle], rules: PatternRuleSet) -> Decimal | None:
    """窗口本身是有效箱体时返回最低价。不要求已经突破。"""
    lookback = rules.box.lookback
    if len(window) < lookback:
        return None
    bars = window[-lookback:]
    box_high = max(c.high for c in bars)
    box_low = min(c.low for c in bars)
    if box_low <= 0:
        return None
    amplitude_pct = (box_high - box_low) / box_low * Decimal("100")
    if amplitude_pct > Decimal(str(rules.box.max_amplitude_pct)):
        return None
    pivots = extract_pivot_lows(bars, left=rules.pivot.left, right=rules.pivot.right)
    if len(pivots) < rules.box.min_valid_lows:
        return None
    return box_low


def detect_box_breakout(
    candles: list[ClosedCandle],
    rules: PatternRuleSet,
) -> PatternSignal | None:
    """
    在已收盘连续 K 线上检测箱体突破。
    lookback 窗口不含突破棒；收盘价必须严格高于箱体上沿。
    """
    lookback = rules.box.lookback
    if len(candles) < lookback + 1:
        return None

    window = candles[-(lookback + 1) : -1]
    breakout = candles[-1]
    box_low = box_range_low(window, rules)
    if box_low is None:
        return None
    box_high = max(c.high for c in window)

    avg_volume = sum((c.volume for c in window), Decimal("0")) / Decimal(len(window))
    if avg_volume <= 0:
        return None
    if breakout.volume < Decimal(str(rules.box.volume_multiple)) * avg_volume:
        return None

    # 必须严格高于箱体上沿
    if breakout.close <= box_high:
        return None

    return PatternSignal(
        symbol=breakout.symbol,
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=breakout.close,
        projected_price=None,
        signal_time=breakout.close_time,
        rule_version=rules.rule_version,
    )
