from paper_observer.market.universe import (
    HotUniverseCache,
    merge_scan_symbols,
    select_hot_symbols,
)


def test_select_hot_symbols_ranks_by_trade_count():
    tickers = [
        {"symbol": "AAAUSDT", "count": 100, "quoteVolume": "99999"},
        {"symbol": "BBBUSDT", "count": 900, "quoteVolume": "1"},
        {"symbol": "CCCUSDT", "count": 500, "quoteVolume": "1"},
        {"symbol": "SKIPUSDT", "count": 9999, "quoteVolume": "1"},
        {"symbol": "DDDUSDT", "count": 0, "quoteVolume": "1"},
    ]
    out = select_hot_symbols(
        tickers,
        allowed={"AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT"},
        top_n=2,
    )
    assert out == ["BBBUSDT", "CCCUSDT"]


def test_merge_keeps_manual_first_and_dedupes():
    assert merge_scan_symbols(
        ["BTCUSDT", "ETHUSDT"],
        ["ETHUSDT", "SOLUSDT", "BTCUSDT"],
    ) == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


def test_hot_cache_refreshes_and_reuses_until_due():
    calls = {"n": 0}

    class Client:
        def list_usdt_perpetuals(self, *, include_tradifi: bool = True):
            assert include_tradifi is False
            return ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

        def fetch_24hr_tickers(self):
            calls["n"] += 1
            return [
                {"symbol": "ETHUSDT", "count": 200},
                {"symbol": "BTCUSDT", "count": 300},
                {"symbol": "SOLUSDT", "count": 100},
            ]

    cache = HotUniverseCache()
    client = Client()
    first = cache.refresh_if_due(client, top_n=2, refresh_seconds=1800, now=100.0)
    assert first == ["BTCUSDT", "ETHUSDT"]
    assert calls["n"] == 1

    second = cache.refresh_if_due(client, top_n=2, refresh_seconds=1800, now=200.0)
    assert second == first
    assert calls["n"] == 1

    third = cache.refresh_if_due(client, top_n=2, refresh_seconds=1800, now=2000.0)
    assert third == first
    assert calls["n"] == 2


def test_hot_cache_keeps_previous_on_failure():
    class Client:
        def __init__(self) -> None:
            self.fail = False

        def list_usdt_perpetuals(self, *, include_tradifi: bool = True):
            return ["BTCUSDT", "ETHUSDT"]

        def fetch_24hr_tickers(self):
            if self.fail:
                raise RuntimeError("boom")
            return [
                {"symbol": "BTCUSDT", "count": 10},
                {"symbol": "ETHUSDT", "count": 5},
            ]

    cache = HotUniverseCache()
    client = Client()
    assert cache.refresh_if_due(client, top_n=1, refresh_seconds=1, now=1.0) == [
        "BTCUSDT"
    ]
    client.fail = True
    assert cache.refresh_if_due(client, top_n=1, refresh_seconds=1, now=10.0) == [
        "BTCUSDT"
    ]
