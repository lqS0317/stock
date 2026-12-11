from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.trading.live_executor import LiveExecutor


def _config(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    local.write_text(
        example.replace("symbols: []", "symbols: [BTCUSDT]")
        .replace("database_path: data/paper_observer.db", f"database_path: {tmp_path / 't.db'}")
        .replace("live_trading: false", "live_trading: true")
        .replace('api_key: ""', 'api_key: "k"')
        .replace('api_secret: ""', 'api_secret: "s"'),
        encoding="utf-8",
    )
    return load_config(local)


def test_open_with_stop_writes_local_and_exchange_ids(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_path)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.return_value = ("11", Decimal("100"), Decimal("1"))
    client.place_stop_market.return_value = "22"
    executor = LiveExecutor(client, config)
    signal = PatternSignal(
        symbol="BTCUSDT",
        pattern_tag=PatternTag.BOX_BREAKOUT,
        buy_price=Decimal("100"),
        projected_price=None,
        signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        rule_version="v3",
        protective_price=Decimal("99"),
        side=PatternSide.LONG,
    )
    opened = executor.open_with_stop(conn, signal, protective_price=Decimal("99"))
    assert opened is not None
    assert opened.entry_order_id == "11"
    assert opened.stop_order_id == "22"
    buy = store.get_buy_by_id(conn, opened.buy.id)
    assert buy is not None
    assert buy.entry_order_id == "11"
    assert buy.stop_order_id == "22"
    assert buy.position_qty == Decimal("1")
    assert buy.protective_price == Decimal("99")
    client.ensure_symbol_ready.assert_called_once()
    client.place_stop_market.assert_called_once()


def test_sync_stop_replaces_order_when_protective_moves(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_path)
    store.init_db(conn)
    signal = PatternSignal(
        symbol="ETHUSDT",
        pattern_tag=PatternTag.HIGHER_HIGH,
        buy_price=Decimal("200"),
        projected_price=None,
        signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        rule_version="v3",
        side=PatternSide.LONG,
    )
    buy = store.insert_simulated_buy(conn, signal, quote_usdt=Decimal("100"))
    assert buy is not None
    store.update_protective_price(conn, buy.id, Decimal("190"))
    store.update_live_orders(
        conn,
        buy.id,
        entry_order_id="1",
        stop_order_id="2",
        position_qty=Decimal("0.5"),
    )
    buy = store.get_buy_by_id(conn, buy.id)
    assert buy is not None
    client = MagicMock()
    client.replace_stop.return_value = "3"
    executor = LiveExecutor(client, config)
    executor.sync_stop(conn, buy, Decimal("195"))
    client.replace_stop.assert_called_once()
    again = store.get_buy_by_id(conn, buy.id)
    assert again is not None
    assert again.protective_price == Decimal("195")
    assert again.stop_order_id == "3"
