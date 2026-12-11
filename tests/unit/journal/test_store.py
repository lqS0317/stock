from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import errors

from paper_observer.journal import store
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag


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


def test_insert_records_short_direction(tmp_path: Path):
    conn = store.connect(tmp_path / "short.db")
    store.init_db(conn)
    signal = PatternSignal(
        symbol="ETHUSDT",
        pattern_tag=PatternTag.LOWER_LOW,
        buy_price=Decimal("90"),
        projected_price=Decimal("95"),
        signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        rule_version="v3",
        protective_price=Decimal("95"),
        side=PatternSide.SHORT,
    )
    buy = store.insert_simulated_buy(conn, signal)
    assert buy is not None
    assert buy.side == "short"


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


def test_upsert_and_get_scan_universe(tmp_path: Path):
    conn = store.connect(tmp_path / "universe.db")
    store.init_db(conn)
    assert store.get_scan_universe(conn) is None
    store.upsert_scan_universe(
        conn,
        manual_symbols=["BTCUSDT"],
        hot_symbols=["ETHUSDT", "SOLUSDT"],
        scan_symbols=["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        refreshed_at=datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc),
    )
    snap = store.get_scan_universe(conn)
    assert snap is not None
    assert snap["manual_symbols"] == ["BTCUSDT"]
    assert snap["hot_symbols"] == ["ETHUSDT", "SOLUSDT"]
    assert snap["scan_symbols"] == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    assert snap["refreshed_at"].year == 2026


def test_count_open_buys_by_side_across_symbols(tmp_path: Path):
    conn = store.connect(tmp_path / "sides.db")
    store.init_db(conn)
    assert store.insert_simulated_buy(conn, _signal("BTCUSDT")) is not None
    assert store.insert_simulated_buy(conn, _signal("ETHUSDT")) is not None
    short = PatternSignal(
        symbol="SOLUSDT",
        pattern_tag=PatternTag.LOWER_LOW,
        buy_price=Decimal("90"),
        projected_price=None,
        signal_time=datetime(2026, 1, 2, tzinfo=timezone.utc),
        rule_version="v3",
        side=PatternSide.SHORT,
    )
    assert store.insert_simulated_buy(conn, short) is not None
    assert store.count_open_buys_by_side(conn, "long") == 2
    assert store.count_open_buys_by_side(conn, "short") == 1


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
    assert saved["floating_change_pct"] == Decimal("3.0000")
    assert saved["max_drawdown_pct"] == Decimal("-1.0000")


def test_allows_open_long_and_short_on_same_symbol(tmp_path: Path):
    conn = store.connect(tmp_path / "both.db")
    store.init_db(conn)
    long_buy = store.insert_simulated_buy(conn, _signal("BTCUSDT"))
    assert long_buy is not None
    short = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKDOWN,
        buy_price=Decimal("99"),
        projected_price=None,
        signal_time=datetime(2026, 1, 1, 13, 0, tzinfo=timezone.utc),
        rule_version="v3",
        side=PatternSide.SHORT,
    )
    short_buy = store.insert_simulated_buy(conn, short)
    assert short_buy is not None
    opens = store.list_open_buys(conn, "BTCUSDT")
    assert {b.side for b in opens} == {"long", "short"}


def test_same_side_still_rejects_second_open(tmp_path: Path):
    conn = store.connect(tmp_path / "same.db")
    store.init_db(conn)
    assert store.insert_simulated_buy(conn, _signal("ETHUSDT")) is not None
    again = PatternSignal(
        symbol="ETHUSDT",
        pattern_tag=PatternTag.HIGHER_HIGH,
        buy_price=Decimal("102"),
        projected_price=Decimal("102"),
        signal_time=datetime(2026, 2, 1, tzinfo=timezone.utc),
        rule_version="v3",
        side=PatternSide.LONG,
    )
    assert store.insert_simulated_buy(conn, again) is None


def test_failed_statement_does_not_poison_connection(tmp_path: Path):
    conn = store.connect(tmp_path / "recovery.db")
    store.init_db(conn)
    with pytest.raises(errors.UndefinedTable):
        conn.execute("SELECT * FROM table_that_does_not_exist")
    assert store.insert_simulated_buy(conn, _signal()) is not None


def test_unique_open_constraint_applies_across_connections(tmp_path: Path):
    first_conn = store.connect(tmp_path / "first.db")
    second_conn = store.connect(tmp_path / "second.db")
    store.init_db(first_conn)
    assert store.insert_simulated_buy(first_conn, _signal()) is not None
    assert store.insert_simulated_buy(second_conn, _signal()) is None
