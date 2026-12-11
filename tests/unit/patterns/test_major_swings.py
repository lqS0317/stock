"""大波段抹平：第一波段高在创新高后作为跌破出场位。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.major_swings import (
    extract_major_swings,
    first_major_high_exit_level,
)
from tests.helpers import make_candle

RULES = load_rules(Path("config/rules/v3.yaml"))


def _c(t0, i, o, h, l, c):
    return make_candle(
        "SOXLUSDT",
        t0 + timedelta(minutes=15 * i),
        open_=o,
        high=h,
        low=l,
        close=c,
        volume="1000",
    )


def build_major_wave_series():
    """39 低 → 44 第一波段高 → 回踩 → 46.5 新高；中间碎步不应盖过第一高。"""
    t0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = [
        ("40", "40.5", "39.05", "39.5"),  # reset low
        ("39.5", "40.2", "39.4", "40.0"),
        ("40.0", "41.0", "39.9", "40.8"),
        ("40.8", "42.0", "40.7", "41.8"),
        ("41.8", "43.0", "41.7", "42.8"),
        ("42.8", "43.94", "42.5", "43.5"),  # first major high ~43.94
        ("43.5", "43.6", "42.8", "43.0"),
        ("43.0", "43.2", "41.5", "41.8"),
        ("41.8", "42.0", "41.23", "41.5"),  # pullback low
        ("41.5", "42.5", "41.4", "42.3"),
        ("42.3", "43.0", "42.2", "42.8"),
        ("42.8", "44.0", "42.7", "43.8"),  # middle noise high, still < later
        ("43.8", "44.1", "43.0", "43.2"),
        ("43.2", "43.5", "41.6", "42.0"),
        ("42.0", "45.0", "41.9", "44.8"),
        ("44.8", "46.49", "44.5", "46.0"),  # new major high
    ]
    return [_c(t0, i, *row) for i, row in enumerate(rows)]


def test_zigzag_keeps_first_high_and_later_higher_high():
    candles = build_major_wave_series()
    swings = extract_major_swings(candles, min_reversal_pct=Decimal("3.0"))
    highs = [s for s in swings if s.kind == "high"]
    assert len(highs) >= 2
    assert highs[0].price == Decimal("43.94")
    assert highs[-1].price == Decimal("46.49")


def test_exit_level_is_first_major_high_after_newer_high():
    candles = build_major_wave_series()
    assert first_major_high_exit_level(candles, RULES) == Decimal("43.94")


def test_no_exit_level_before_newer_major_high():
    candles = build_major_wave_series()[:9]  # stop at pullback, no 46.49 yet
    assert first_major_high_exit_level(candles, RULES) is None
