from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.scheduler.runner import _maybe_sell, process_symbol_candles
from tests.helpers import build_box_retest_series, make_candle


def _config(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    example = example.replace("config/rules/v3.yaml", "config/rules/v2.yaml")
    local = tmp_path / "local.yaml"
    db = tmp_path / "sell.db"
    local.write_text(example.replace("data/paper_observer.db", str(db)), encoding="utf-8")
    return load_config(local), db


def test_close_below_box_low_sells_and_allows_another_buy(tmp_path: Path):
    config, db = _config(tmp_path)
    conn = store.connect(db)
    store.init_db(conn)
    candles = build_box_retest_series()
    assert process_symbol_candles(conn, config, candles) == [1]

    opened = store.get_open_buy(conn, "BTCUSDT")
    assert opened is not None
    assert opened.protective_price == Decimal("99.50")
    assert opened.buy_price == Decimal("101.30")

    last = candles[-1]
    broken = make_candle(
        "BTCUSDT",
        last.open_time + timedelta(minutes=15),
        open_="100.00",
        high="100.20",
        low="98.80",
        close="99.00",
        volume="1000",
    )
    assert process_symbol_candles(conn, config, candles + [broken]) == []
    sold = store.get_buy_by_id(conn, opened.id)
    assert sold is not None
    assert sold.status == "closed"
    assert sold.sell_price == Decimal("99.00")
    assert sold.buy_price == Decimal("101.30")
    assert store.get_open_buy(conn, "BTCUSDT") is None

    again = store.insert_simulated_buy(
        conn,
        PatternSignal(
            symbol="BTCUSDT",
            pattern_tag=PatternTag.BOX_BREAKOUT,
            buy_price=Decimal("110"),
            projected_price=None,
            signal_time=datetime(2026, 3, 1, tzinfo=timezone.utc),
            rule_version="v1",
        ),
    )
    assert again is not None
    assert again.id != sold.id


def test_close_equal_to_protective_price_does_not_sell(tmp_path: Path):
    config, db = _config(tmp_path)
    conn = store.connect(db)
    store.init_db(conn)
    candles = build_box_retest_series()
    process_symbol_candles(conn, config, candles)
    last = candles[-1]
    held = make_candle(
        "BTCUSDT",
        last.open_time + timedelta(minutes=15),
        open_="99.80",
        high="100.00",
        low="99.40",
        close="99.50",
        volume="1000",
    )
    process_symbol_candles(conn, config, candles + [held])
    assert store.get_open_buy(conn, "BTCUSDT") is not None


def test_postgres_schema_init_is_idempotent_and_can_record_a_sell(tmp_path: Path):
    conn = store.connect(tmp_path / "postgres.db")
    store.init_db(conn)
    store.init_db(conn)
    buy = store.insert_simulated_buy(
        conn,
        PatternSignal(
            symbol="BTCUSDT",
            pattern_tag=PatternTag.BOX_BREAKOUT,
            buy_price=Decimal("101.50"),
            projected_price=None,
            signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
            rule_version="v1",
        ),
    )
    assert buy is not None
    store.update_protective_price(conn, buy.id, Decimal("99.50"))
    store.close_simulated_buy(
        conn,
        buy.id,
        sell_price=Decimal("99.00"),
        sell_time=datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc),
    )
    sold = store.get_buy_by_id(conn, buy.id)
    assert sold is not None
    assert sold.status == "closed"
    assert sold.protective_price == Decimal("99.50")
    assert sold.sell_price == Decimal("99.00")
    assert sold.buy_price == Decimal("101.50")
