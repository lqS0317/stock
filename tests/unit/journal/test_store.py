from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.journal import store
from paper_observer.patterns.types import PatternSignal, PatternTag


def _signal(symbol: str = "BTCUSDT") -> PatternSignal:
    return PatternSignal(
        symbol=symbol,
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("101.5"),
        projected_price=None,
        signal_time=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        rule_version="v1",
    )


def test_insert_records_quote_amount(tmp_path: Path):
    db = tmp_path / "t.db"
    conn = store.connect(db)
    store.init_db(conn)
    buy = store.insert_simulated_buy(conn, _signal(), quote_usdt=Decimal("100"))
    assert buy is not None
    assert buy.quote_usdt == Decimal("100")


def test_insert_and_reject_second_open(tmp_path: Path):
    db = tmp_path / "t.db"
    conn = store.connect(db)
    store.init_db(conn)

    first = store.insert_simulated_buy(conn, _signal())
    assert first is not None
    assert first.pattern_tag == "box_breakout"
    assert first.rule_version == "v1"

    second = store.insert_simulated_buy(conn, _signal())
    assert second is None
    rows = store.list_buys(conn)
    assert len(rows) == 1


def test_open_symbol_blocks_other_pattern(tmp_path: Path):
    db = tmp_path / "t.db"
    conn = store.connect(db)
    store.init_db(conn)
    assert store.insert_simulated_buy(conn, _signal("ETHUSDT")) is not None
    hh = PatternSignal(
        symbol="ETHUSDT",
        pattern_tag=PatternTag.HIGHER_HIGH,
        buy_price=Decimal("102"),
        projected_price=Decimal("102"),
        signal_time=datetime(2026, 2, 1, tzinfo=timezone.utc),
        rule_version="v1",
    )
    assert store.insert_simulated_buy(conn, hh) is None


def test_history_not_rewritten_on_rerun(tmp_path: Path):
    db = tmp_path / "t.db"
    conn = store.connect(db)
    store.init_db(conn)
    buy = store.insert_simulated_buy(conn, _signal())
    assert buy is not None
    original_price = buy.buy_price

    # 再次尝试写入不同价格，应被 open 约束跳过
    altered = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("999"),
        projected_price=None,
        signal_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
        rule_version="v2",
    )
    assert store.insert_simulated_buy(conn, altered) is None
    again = store.get_buy_by_id(conn, buy.id)
    assert again is not None
    assert again.buy_price == original_price
    assert again.rule_version == "v1"


def test_metrics_update_does_not_rewrite_buy(tmp_path: Path):
    db = tmp_path / "t.db"
    conn = store.connect(db)
    store.init_db(conn)
    buy = store.insert_simulated_buy(conn, _signal())
    assert buy is not None

    store.upsert_buy_metrics(
        conn,
        buy.id,
        floating_change_pct="1.2500",
        max_gain_pct="2.0000",
        max_drawdown_pct="-0.5000",
        updated_at="2026-12-01T00:00:00+00:00",
    )
    store.upsert_buy_metrics(
        conn,
        buy.id,
        floating_change_pct="3.0000",
        max_gain_pct="4.0000",
        max_drawdown_pct="-1.0000",
        updated_at="2026-12-01T00:15:00+00:00",
    )

    again = store.get_buy_by_id(conn, buy.id)
    assert again is not None
    assert again.buy_price == Decimal("101.5")
    saved = store.list_buy_metrics(conn)[buy.id]
    assert saved["floating_change_pct"] == "3.0000"
    assert saved["max_drawdown_pct"] == "-1.0000"
