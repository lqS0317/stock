"""更高周期门禁与保护距/同向上限相关单测。"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_rules
from paper_observer.patterns.htf_bias import (
    HtfBias,
    filter_signals_by_htf_bias,
    htf_rules_for,
    scale_rules_to_htf,
)
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.scheduler.runner import _protective_distance_ok
from tests.helpers import make_candle

RULES = load_rules(Path("config/rules/v3.yaml"))
MTF_RULES = replace(
    RULES,
    interval="5m",
    filter_interval="15m",
    structure_reset_lookback=360,
    box=replace(RULES.box, lookback=120, min_lookback=40),
    higher_high=replace(RULES.higher_high, lookback=120),
)


def _signal(*, side: PatternSide = PatternSide.LONG) -> PatternSignal:
    now = datetime(2026, 3, 1, tzinfo=timezone.utc)
    return PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT
        if side == PatternSide.LONG
        else PatternTag.BOX_BREAKDOWN,
        buy_price=Decimal("100"),
        projected_price=None,
        signal_time=now,
        rule_version="v3",
        protective_price=Decimal("98") if side == PatternSide.LONG else Decimal("102"),
        side=side,
    )


def _falling_htf_series() -> list:
    """构造大致下跌的 15m 级样本（高低点逐步下移）。"""
    base = datetime(2026, 3, 1, tzinfo=timezone.utc)
    # 每根间隔当执行根；价格阶梯下行，便于强摆动识别。
    closes = [
        120, 118, 116, 117, 115, 113, 114, 112, 110, 111,
        109, 107, 108, 106, 104, 105, 103, 101, 102, 100,
        98, 99, 97, 95, 96, 94, 92, 93, 91, 90,
        88, 89, 87, 85, 86, 84, 82, 83, 81, 80,
    ]
    out = []
    for i, close in enumerate(closes):
        c = Decimal(str(close))
        out.append(
            make_candle(
                "BTCUSDT",
                base + timedelta(minutes=15 * i),
                open_=str(c + Decimal("0.5")),
                high=str(c + Decimal("1.5")),
                low=str(c - Decimal("1.5")),
                close=str(c),
                volume="1000",
            )
        )
    return out


def test_scale_rules_5m_to_15m_divides_lookbacks():
    scaled = scale_rules_to_htf(MTF_RULES, 3.0)
    assert scaled.structure_reset_lookback == 120
    assert scaled.box.lookback == 40
    assert scaled.higher_high.lookback == 40
    assert scaled.reclaim.min_wave_leg_bars >= 2


def test_htf_rules_for_v3_returns_scaled_set():
    scaled = htf_rules_for(MTF_RULES)
    assert scaled is not None
    assert scaled.structure_reset_lookback == 120


def test_filter_blocks_long_when_htf_falling_without_reclaim(monkeypatch):
    signals = [_signal(side=PatternSide.LONG), _signal(side=PatternSide.SHORT)]
    htf = _falling_htf_series()

    monkeypatch.setattr(
        "paper_observer.patterns.htf_bias.resolve_htf_bias",
        lambda *_a, **_k: HtfBias.FALLING,
    )
    monkeypatch.setattr(
        "paper_observer.patterns.htf_bias.detect_reset_reclaim",
        lambda *_a, **_k: None,
    )
    out = filter_signals_by_htf_bias(signals, htf, MTF_RULES)
    assert [s.side for s in out] == [PatternSide.SHORT]


def test_filter_allows_long_when_htf_falling_but_reclaim_fires(monkeypatch):
    signals = [_signal(side=PatternSide.LONG)]
    htf = _falling_htf_series()
    reclaim = _signal(side=PatternSide.LONG)

    monkeypatch.setattr(
        "paper_observer.patterns.htf_bias.resolve_htf_bias",
        lambda *_a, **_k: HtfBias.FALLING,
    )
    monkeypatch.setattr(
        "paper_observer.patterns.htf_bias.detect_reset_reclaim",
        lambda *_a, **_k: reclaim,
    )
    out = filter_signals_by_htf_bias(signals, htf, MTF_RULES)
    assert len(out) == 1


def test_protective_distance_rejects_tight_stop():
    assert _protective_distance_ok(
        Decimal("100"), Decimal("99.5"), PatternSide.LONG, 0.8
    ) is False
    assert _protective_distance_ok(
        Decimal("100"), Decimal("98.5"), PatternSide.LONG, 0.8
    ) is True
    assert _protective_distance_ok(
        Decimal("100"), Decimal("100.5"), PatternSide.SHORT, 0.8
    ) is False
    assert _protective_distance_ok(
        Decimal("100"), Decimal("101.5"), PatternSide.SHORT, 0.8
    ) is True


def test_protective_distance_rejects_wide_stop_above_5_pct():
    assert _protective_distance_ok(
        Decimal("100"), Decimal("95.0"), PatternSide.LONG, 0.3, 5.0
    ) is True
    assert _protective_distance_ok(
        Decimal("100"), Decimal("94.99"), PatternSide.LONG, 0.3, 5.0
    ) is False
    assert _protective_distance_ok(
        Decimal("100"), Decimal("105.0"), PatternSide.SHORT, 0.3, 5.0
    ) is True
    assert _protective_distance_ok(
        Decimal("100"), Decimal("105.01"), PatternSide.SHORT, 0.3, 5.0
    ) is False
