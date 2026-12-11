from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.market.trading_client import ExchangePosition
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.trading.live_executor import LiveExecutor


def _config(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    local.write_text(
        example.replace("symbols: []", "symbols: [BTCUSDT]")
        .replace("live_trading: false", "live_trading: true")
        .replace('api_key: ""', 'api_key: "k"')
        .replace('api_secret: ""', 'api_secret: "s"')
        .replace("hot_symbols_top: 40", "hot_symbols_top: 0")
        .replace("max_open_per_side: 0", "max_open_per_side: 1")
        .replace('telegram_bot_token: ""', 'telegram_bot_token: "test-token"')
        .replace('telegram_chat_id: ""', 'telegram_chat_id: "test-chat"'),
        encoding="utf-8",
    )
    return load_config(local)


def test_open_with_stop_writes_local_and_exchange_ids(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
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


def test_stop_timeout_queries_by_client_id_without_duplicate_order(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.return_value = ("11", Decimal("100"), Decimal("1"))
    client.place_stop_market.side_effect = requests.Timeout("unknown result")
    client.query_algo_order.return_value = {"algoId": 22, "algoStatus": "NEW"}
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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
    assert opened.stop_order_id == "22"
    assert client.place_stop_market.call_count == 1
    client.query_algo_order.assert_called_once()
    client_algo_id = client.place_stop_market.call_args.kwargs["client_algo_id"]
    assert client.query_algo_order.call_args.kwargs["client_algo_id"] == client_algo_id


def test_triggered_stop_is_not_accepted_as_active_protection(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.return_value = ("11", Decimal("100"), Decimal("1"))
    client.place_stop_market.side_effect = requests.Timeout("unknown result")
    client.query_algo_order.return_value = {
        "algoId": 22,
        "algoStatus": "FINISHED",
    }
    client.place_market_exit.return_value = Decimal("99.5")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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

    with pytest.raises(requests.Timeout):
        executor.open_with_stop(conn, signal, protective_price=Decimal("99"))

    assert client.query_algo_order.call_count == 3
    client.place_market_exit.assert_called_once()


def test_entry_timeout_queries_by_client_id_without_duplicate_order(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.side_effect = requests.Timeout("unknown result")
    client.query_order.return_value = {
        "orderId": 11,
        "status": "FILLED",
        "avgPrice": "100",
        "executedQty": "1",
    }
    client.place_stop_market.return_value = "22"
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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
    assert client.place_market_entry.call_count == 1
    client.query_order.assert_called_once()
    client_order_id = client.place_market_entry.call_args.kwargs["client_order_id"]
    assert client.query_order.call_args.kwargs["client_order_id"] == client_order_id


def test_unresolved_entry_is_persisted_before_failing_closed(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.side_effect = requests.Timeout("unknown result")
    client.query_order.side_effect = requests.ConnectionError("offline")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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

    with pytest.raises(requests.Timeout):
        executor.open_with_stop(conn, signal, protective_price=Decimal("99"))

    assert client.place_market_entry.call_count == 1
    pending = conn.execute(
        """
        SELECT symbol, side, client_order_id
        FROM pending_entry_reconciliation
        """
    ).fetchall()
    assert len(pending) == 1
    assert pending[0]["symbol"] == "BTCUSDT"
    assert pending[0]["side"] == "long"
    assert pending[0]["client_order_id"]


def test_stop_rejection_closes_new_position_immediately(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.return_value = ("11", Decimal("100"), Decimal("1"))
    client.place_stop_market.side_effect = ValueError("invalid stop")
    client.place_market_exit.return_value = Decimal("99.5")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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

    with pytest.raises(ValueError, match="invalid stop"):
        executor.open_with_stop(conn, signal, protective_price=Decimal("99"))

    client.place_market_exit.assert_called_once_with(
        symbol="BTCUSDT",
        side=PatternSide.LONG,
        quantity=Decimal("1"),
    )
    saved = store.list_buys(conn)
    assert len(saved) == 1
    assert saved[0].status == "closed"
    assert saved[0].sell_price == Decimal("99.5")


def test_local_insert_failure_closes_exchange_position(
    tmp_path: Path, monkeypatch
):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.return_value = ("11", Decimal("100"), Decimal("1"))
    client.place_market_exit.return_value = Decimal("99.5")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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
    monkeypatch.setattr(
        store,
        "insert_simulated_buy",
        MagicMock(side_effect=RuntimeError("disk unavailable")),
    )

    with pytest.raises(RuntimeError, match="disk unavailable"):
        executor.open_with_stop(conn, signal, protective_price=Decimal("99"))

    client.place_market_exit.assert_called_once_with(
        symbol="BTCUSDT",
        side=PatternSide.LONG,
        quantity=Decimal("1"),
    )


def test_transient_stop_failure_retries_three_times_before_rollback(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.place_market_entry.return_value = ("11", Decimal("100"), Decimal("1"))
    client.place_stop_market.side_effect = requests.ConnectionError("offline")
    client.query_algo_order.side_effect = requests.ConnectionError("offline")
    client.place_market_exit.return_value = Decimal("99.5")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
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

    with pytest.raises(requests.ConnectionError):
        executor.open_with_stop(conn, signal, protective_price=Decimal("99"))

    assert client.place_stop_market.call_count == 1
    assert client.query_algo_order.call_count == 3
    client.place_market_exit.assert_called_once()
    pending = conn.execute(
        "SELECT symbol, client_algo_id FROM pending_algo_cleanup"
    ).fetchall()
    assert len(pending) == 1
    assert pending[0]["symbol"] == "BTCUSDT"
    assert pending[0]["client_algo_id"]


def test_sync_stop_replaces_order_when_protective_moves(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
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
    client.place_stop_market.return_value = "3"
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
    executor.sync_stop(conn, buy, Decimal("195"))
    client.place_stop_market.assert_called_once()
    client.cancel_order.assert_called_once_with(symbol="ETHUSDT", order_id="2")
    methods = [call[0] for call in client.method_calls]
    assert methods.index("place_stop_market") < methods.index("cancel_order")
    again = store.get_buy_by_id(conn, buy.id)
    assert again is not None
    assert again.protective_price == Decimal("195")
    assert again.stop_order_id == "3"


def test_failed_old_stop_cancel_is_persisted_for_cleanup(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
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
    client = MagicMock()
    client.place_stop_market.return_value = "3"
    client.cancel_order.side_effect = requests.ConnectionError("offline")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)

    executor.sync_stop(conn, buy, Decimal("195"))

    pending = conn.execute(
        "SELECT symbol, algo_id FROM pending_algo_cleanup"
    ).fetchall()
    assert [(row["symbol"], row["algo_id"]) for row in pending] == [
        ("ETHUSDT", "2")
    ]


def test_unresolved_pending_cleanup_fails_closed(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    store.enqueue_algo_cleanup(conn, symbol="BTCUSDT", algo_id="7")
    client = MagicMock()
    client.query_algo_order.side_effect = requests.ConnectionError("offline")
    executor = LiveExecutor(client, config, sleeper=lambda _: None)

    assert executor.cleanup_pending_stops(conn) is False
    assert len(store.list_pending_algo_cleanups(conn)) == 1


def test_sync_persistence_failure_cancels_new_stop(
    tmp_path: Path, monkeypatch
):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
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
    client = MagicMock()
    client.place_stop_market.return_value = "3"
    executor = LiveExecutor(client, config, sleeper=lambda _: None)
    monkeypatch.setattr(
        store,
        "update_live_stop",
        MagicMock(side_effect=RuntimeError("disk unavailable")),
    )

    with pytest.raises(RuntimeError, match="disk unavailable"):
        executor.sync_stop(conn, buy, Decimal("195"))

    client.cancel_order.assert_called_once_with(symbol="ETHUSDT", order_id="3")


def test_reconciliation_blocks_untracked_exchange_position(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.list_open_positions.return_value = [
        ExchangePosition("BTCUSDT", PatternSide.LONG, Decimal("1"))
    ]
    executor = LiveExecutor(client, config, sleeper=lambda _: None)

    assert executor.reconcile_before_scan(conn) is False


def test_reconciliation_blocks_orphan_managed_algo_stop(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    client = MagicMock()
    client.list_open_positions.return_value = []
    client.list_open_algo_orders.return_value = [
        {
            "algoId": 22,
            "clientAlgoId": "po-sl-orphan",
            "algoStatus": "NEW",
        }
    ]
    executor = LiveExecutor(client, config, sleeper=lambda _: None)

    assert executor.reconcile_before_scan(conn) is False


def test_reconciliation_closes_ambiguous_filled_entry(tmp_path: Path):
    config = _config(tmp_path)
    conn = store.connect(config.database_url)
    store.init_db(conn)
    store.enqueue_entry_reconciliation(
        conn,
        symbol="BTCUSDT",
        side="long",
        client_order_id="po-en-pending",
    )
    client = MagicMock()
    client.query_order.return_value = {
        "orderId": 11,
        "status": "FILLED",
        "avgPrice": "100",
        "executedQty": "1",
    }
    client.place_market_exit.return_value = Decimal("99.5")
    client.list_open_positions.return_value = []
    client.list_open_algo_orders.return_value = []
    executor = LiveExecutor(client, config, sleeper=lambda _: None)

    assert executor.reconcile_before_scan(conn) is True
    client.place_market_exit.assert_called_once_with(
        symbol="BTCUSDT",
        side=PatternSide.LONG,
        quantity=Decimal("1"),
    )
    assert store.list_pending_entry_reconciliations(conn) == []
