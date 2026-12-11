"""测试辅助：加载/构造离线 K 线。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.market.models import ClosedCandle

FIXTURES = Path(__file__).parent / "fixtures" / "candles"


def load_candles(name: str) -> list[ClosedCandle]:
    path = FIXTURES / name
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: list[ClosedCandle] = []
    for row in raw:
        out.append(
            ClosedCandle(
                symbol=str(row["symbol"]),
                open_time=datetime.fromisoformat(row["open_time"]),
                close_time=datetime.fromisoformat(row["close_time"]),
                open=Decimal(str(row["open"])),
                high=Decimal(str(row["high"])),
                low=Decimal(str(row["low"])),
                close=Decimal(str(row["close"])),
                volume=Decimal(str(row["volume"])),
            )
        )
    return out


def make_candle(
    symbol: str,
    open_time: datetime,
    *,
    open_: str,
    high: str,
    low: str,
    close: str,
    volume: str,
) -> ClosedCandle:
    return ClosedCandle(
        symbol=symbol,
        open_time=open_time,
        close_time=open_time + timedelta(minutes=15) - timedelta(milliseconds=1),
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal(volume),
    )


def dump_candles(path: Path, candles: list[ClosedCandle]) -> None:
    payload = []
    for c in candles:
        payload.append(
            {
                "symbol": c.symbol,
                "open_time": c.open_time.isoformat(),
                "close_time": c.close_time.isoformat(),
                "open": str(c.open),
                "high": str(c.high),
                "low": str(c.low),
                "close": str(c.close),
                "volume": str(c.volume),
            }
        )
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def build_box_series(
    *,
    symbol: str = "BTCUSDT",
    start: datetime | None = None,
    lookback: int = 50,
    breakout: bool = True,
    equal_high: bool = False,
    low_volume: bool = False,
    missing_bar: bool = False,
    strong_highs: bool = False,
) -> list[ClosedCandle]:
    """构造满足/破坏箱体突破条件的离线样本。"""
    base = start or datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    candles: list[ClosedCandle] = []

    # 基础窄幅震荡：high~101, low~100 → 振幅 1%
    # 在 lookback 内植入 3 个分形低点（索引 2, 7, 12 相对 window）
    pivot_rel = {2, 7, 12}
    high_pivot_rel = {4, 9, 14}

    for i in range(lookback):
        t = base + timedelta(minutes=15 * i)
        is_pivot = i in pivot_rel
        low = "99.50" if is_pivot else "100.00"
        # 非 pivot 的邻居不能更低
        high = "101.20" if strong_highs and i in high_pivot_rel else "101.00"
        open_ = "100.40"
        close = "100.60"
        vol = "1000"
        candles.append(
            make_candle(
                symbol,
                t,
                open_=open_,
                high=high,
                low=low,
                close=close,
                volume=vol,
            )
        )

    # 突破棒
    t_b = base + timedelta(minutes=15 * lookback)
    box_high = Decimal("101.00")
    if equal_high:
        close_b = str(box_high)
        high_b = str(box_high)
    elif breakout:
        close_b = "101.50"
        high_b = "101.80"
    else:
        close_b = "100.80"
        high_b = "101.00"

    vol_b = "500" if low_volume else "2000"
    candles.append(
        make_candle(
            symbol,
            t_b,
            open_="101.00",
            high=high_b,
            low="100.80",
            close=close_b,
            volume=vol_b,
        )
    )

    if missing_bar:
        # 删除中间一根制造缺棒
        del candles[5]

    return candles


def build_higher_high_reversal_series(
    *,
    symbol: str = "ETHUSDT",
    include_reversal: bool = True,
) -> list[ClosedCandle]:
    """构造三组高低点抬高、突破、回踩和重新转强的样本。"""
    base = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    highs = [
        "106", "107", "106", "107", "108", "110", "108", "109",
        "108", "109", "110", "113", "110", "111", "110", "112",
        "113", "116", "113", "114", "118", "105.50", "106.50",
    ]
    lows = [
        "101", "101", "100", "101", "103", "103", "104", "104",
        "102", "104", "105", "105", "106", "106", "104", "106",
        "107", "107", "108", "108", "109", "103.80", "104.20",
    ]
    closes = [
        "104", "105", "102", "105", "106", "108", "106", "107",
        "104", "107", "108", "111", "108", "109", "106", "110",
        "111", "114", "111", "112", "117", "104.50", "106.00",
    ]
    candles = [
        make_candle(
            symbol,
            base + timedelta(minutes=15 * i),
            open_=closes[i],
            high=highs[i],
            low=lows[i],
            close=closes[i],
            volume="1000",
        )
        for i in range(len(highs))
    ]
    return candles if include_reversal else candles[:-1]


def build_box_retest_series(**kwargs) -> list[ClosedCandle]:
    candles = build_box_series(**kwargs)
    last = candles[-1]
    candles.append(
        make_candle(
            last.symbol,
            last.open_time + timedelta(minutes=15),
            open_="101.50",
            high="101.60",
            low="100.90",
            close="101.30",
            volume="1000",
        )
    )
    return candles


def build_lower_low_reversal_series(
    *, symbol: str = "ETHUSDT"
) -> list[ClosedCandle]:
    """把多头样本沿价格 200 镜像，得到空头反弹转弱样本。"""
    out: list[ClosedCandle] = []
    ceiling = Decimal("200")
    for candle in build_higher_high_reversal_series(symbol=symbol):
        out.append(
            make_candle(
                symbol,
                candle.open_time,
                open_=str(ceiling - candle.open),
                high=str(ceiling - candle.low),
                low=str(ceiling - candle.high),
                close=str(ceiling - candle.close),
                volume=str(candle.volume),
            )
        )
    return out


def mirror_candles(
    candles: list[ClosedCandle],
    *,
    ceiling: Decimal = Decimal("200"),
) -> list[ClosedCandle]:
    return [
        replace(
            candle,
            open=ceiling - candle.open,
            high=ceiling - candle.low,
            low=ceiling - candle.high,
            close=ceiling - candle.close,
        )
        for candle in candles
    ]
