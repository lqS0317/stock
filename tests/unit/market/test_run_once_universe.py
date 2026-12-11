import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from paper_observer.config.loader import load_config
from paper_observer.scheduler.runner import run_once


def _config(tmp_path: Path, symbols_yaml: str, *, hot_top: int = 0):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    text = example.replace("data/paper_observer.db", str(tmp_path / "obs.db"))
    text = text.replace("symbols: []", symbols_yaml)
    text = text.replace("request_delay_ms: 200", "request_delay_ms: 0")
    text = text.replace("hot_symbols_top: 40", f"hot_symbols_top: {hot_top}")
    local = tmp_path / "local.yaml"
    local.write_text(text, encoding="utf-8")
    return load_config(local)


def test_run_once_scans_nothing_when_symbols_empty(tmp_path: Path):
    config = _config(tmp_path, "symbols: []", hot_top=0)
    client = MagicMock()

    assert run_once(config, client=client) == 0
    client.list_usdt_perpetuals.assert_not_called()
    client.fetch_klines.assert_not_called()


def test_run_once_merges_manual_and_hot_symbols(tmp_path: Path):
    config = _config(tmp_path, "symbols: [MYUSDT]", hot_top=2)
    client = MagicMock()
    client.list_usdt_perpetuals.return_value = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    client.fetch_24hr_tickers.return_value = [
        {"symbol": "ETHUSDT", "count": 200},
        {"symbol": "BTCUSDT", "count": 300},
        {"symbol": "SOLUSDT", "count": 100},
    ]
    client.fetch_klines.side_effect = ValueError("offline")

    assert run_once(config, client=client) == 0
    scanned = {call.args[0] for call in client.fetch_klines.call_args_list}
    assert scanned == {"MYUSDT", "BTCUSDT", "ETHUSDT"}
    client.list_usdt_perpetuals.assert_called_with(include_tradifi=False)


def test_run_once_keeps_explicit_symbol_subset(tmp_path: Path):
    config = _config(tmp_path, "symbols: [BTCUSDT]")
    client = MagicMock()
    client.fetch_klines.side_effect = ValueError("offline")

    assert run_once(config, client=client) == 0
    client.list_usdt_perpetuals.assert_not_called()
    assert {call.args[0] for call in client.fetch_klines.call_args_list} == {"BTCUSDT"}


def test_run_once_fetches_symbols_concurrently(tmp_path: Path):
    config = _config(tmp_path, "symbols: [BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT]")
    started: list[str] = []
    lock = threading.Lock()
    release = threading.Event()

    def fetch(symbol, **kwargs):
        with lock:
            started.append(symbol)
            if len(started) >= 4:
                release.set()
        assert release.wait(1)
        raise ValueError("offline")

    client = MagicMock()
    client.fetch_klines.side_effect = fetch

    assert run_once(config, client=client) == 0
    assert set(started) == {"BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"}


def test_live_trading_requires_key_without_echoing_it(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    local.write_text(
        example.replace("live_trading: false", "live_trading: true").replace(
            'api_key: ""', 'api_key: "super-secret-key"'
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="api_secret") as raised:
        load_config(local)
    assert "super-secret-key" not in str(raised.value)


def test_live_trading_uses_separate_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    text = (
        example.replace("symbols: []", "symbols: [BTCUSDT]")
        .replace("live_trading: false", "live_trading: true")
        .replace('api_key: ""', 'api_key: "k"')
        .replace('api_secret: ""', 'api_secret: "s"')
        .replace("hot_symbols_top: 40", "hot_symbols_top: 0")
        .replace("max_open_per_side: 0", "max_open_per_side: 1")
        .replace('telegram_bot_token: ""', 'telegram_bot_token: "test-token"')
        .replace('telegram_chat_id: ""', 'telegram_chat_id: "test-chat"')
    )
    local = tmp_path / "local.yaml"
    local.write_text(text, encoding="utf-8")
    paper_url = "postgresql://test:test@127.0.0.1:5432/paper"
    live_url = "postgresql://test:test@127.0.0.1:5432/live"
    monkeypatch.setenv("PAPER_OBSERVER_DATABASE_URL", paper_url)
    monkeypatch.setenv("PAPER_OBSERVER_LIVE_DATABASE_URL", live_url)

    config = load_config(local)

    assert config.database_url == live_url
    assert config.database_url != paper_url


def test_live_trading_accepts_configured_leverage(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    text = (
        example.replace("symbols: []", "symbols: [XRPUSDT]")
        .replace("live_trading: false", "live_trading: true")
        .replace('api_key: ""', 'api_key: "k"')
        .replace('api_secret: ""', 'api_secret: "s"')
        .replace("hot_symbols_top: 40", "hot_symbols_top: 0")
        .replace("max_open_per_side: 0", "max_open_per_side: 1")
        .replace("leverage: 1", "leverage: 3")
        .replace('telegram_bot_token: ""', 'telegram_bot_token: "test-token"')
        .replace('telegram_chat_id: ""', 'telegram_chat_id: "test-chat"')
    )
    local = tmp_path / "local.yaml"
    local.write_text(text, encoding="utf-8")

    assert load_config(local).leverage == 3


def test_live_trading_accepts_hot_universe(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    text = (
        example.replace("symbols: []", "symbols: [XRPUSDT]")
        .replace("live_trading: false", "live_trading: true")
        .replace('api_key: ""', 'api_key: "k"')
        .replace('api_secret: ""', 'api_secret: "s"')
        .replace("max_open_per_side: 0", "max_open_per_side: 1")
        .replace('telegram_bot_token: ""', 'telegram_bot_token: "test-token"')
        .replace('telegram_chat_id: ""', 'telegram_chat_id: "test-chat"')
    )
    local = tmp_path / "live.yaml"
    local.write_text(text, encoding="utf-8")

    assert load_config(local).hot_symbols_top == 40


def test_live_trading_rejects_unsafe_unbounded_configuration(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    text = (
        example.replace("symbols: []", "symbols: [BTCUSDT]")
        .replace("live_trading: false", "live_trading: true")
        .replace('api_key: ""', 'api_key: "k"')
        .replace('api_secret: ""', 'api_secret: "s"')
    )
    local = tmp_path / "local.yaml"
    local.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError, match="max_open_per_side"):
        load_config(local)


def test_leverage_and_margin_type_are_bounded(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    local.write_text(example.replace("leverage: 1", "leverage: 200"), encoding="utf-8")
    with pytest.raises(ValueError, match="leverage"):
        load_config(local)
    local.write_text(example.replace("margin_type: ISOLATED", "margin_type: BOTH"), encoding="utf-8")
    with pytest.raises(ValueError, match="margin_type"):
        load_config(local)


def test_auto_cap_leverage_defaults_true_and_must_be_boolean(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    local.write_text(example, encoding="utf-8")
    assert load_config(local).auto_cap_leverage is True

    local.write_text(example + '\nauto_cap_leverage: "maybe"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="auto_cap_leverage"):
        load_config(local)


def test_buy_quote_usdt_must_be_positive(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    local.write_text(example.replace("buy_quote_usdt: 100", "buy_quote_usdt: 0"), encoding="utf-8")
    with pytest.raises(ValueError, match="buy_quote_usdt"):
        load_config(local)


def test_fetch_concurrency_rejects_unbounded_burst(tmp_path: Path):
    example = Path("config/local.example.yaml").read_text(encoding="utf-8")
    text = example.replace("fetch_concurrency: 8", "fetch_concurrency: 50")
    local = tmp_path / "local.yaml"
    local.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="fetch_concurrency"):
        load_config(local)
