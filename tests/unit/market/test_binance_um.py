from datetime import timezone
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
import requests

from paper_observer.market.binance_um import BinanceUMPublicClient


def test_fetch_klines_parses_public_payload():
    session = MagicMock()
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    # open_time, o,h,l,c, volume, close_time
    resp.json.return_value = [
        [
            1_704_067_200_000,
            "100",
            "110",
            "90",
            "105",
            "12.5",
            1_704_068_099_999,
            "0",
            0,
            "0",
            "0",
            "0",
        ]
    ]
    session.get.return_value = resp

    client = BinanceUMPublicClient(session=session)
    candles = client.fetch_klines("BTCUSDT", interval="15m", limit=1)
    assert len(candles) == 1
    c = candles[0]
    assert c.symbol == "BTCUSDT"
    assert c.open == Decimal("100")
    assert c.high == Decimal("110")
    assert c.low == Decimal("90")
    assert c.close == Decimal("105")
    assert c.volume == Decimal("12.5")
    assert c.open_time.tzinfo == timezone.utc
    session.get.assert_called_once()
    args, kwargs = session.get.call_args
    assert args[0].endswith("/fapi/v1/klines")
    assert kwargs["params"]["symbol"] == "BTCUSDT"


def test_list_usdt_perpetuals_keeps_only_trading_usdt_perpetuals():
    session = MagicMock()
    resp = MagicMock()
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {
        "symbols": [
            {
                "symbol": "ETHUSDT",
                "status": "TRADING",
                "contractType": "PERPETUAL",
                "quoteAsset": "USDT",
            },
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "contractType": "PERPETUAL",
                "quoteAsset": "USDT",
            },
            {
                "symbol": "SOXLUSDT",
                "status": "TRADING",
                "contractType": "TRADIFI_PERPETUAL",
                "quoteAsset": "USDT",
            },
            {
                "symbol": "BTCUSDT_241227",
                "status": "TRADING",
                "contractType": "CURRENT_QUARTER",
                "quoteAsset": "USDT",
            },
            {
                "symbol": "SOLUSDT",
                "status": "SETTLING",
                "contractType": "PERPETUAL",
                "quoteAsset": "USDT",
            },
            {
                "symbol": "BTCUSD",
                "status": "TRADING",
                "contractType": "PERPETUAL",
                "quoteAsset": "USD",
            },
        ]
    }
    session.get.return_value = resp

    client = BinanceUMPublicClient(session=session)
    assert client.list_usdt_perpetuals() == ["BTCUSDT", "ETHUSDT", "SOXLUSDT"]
    assert client.list_usdt_perpetuals(include_tradifi=False) == ["BTCUSDT", "ETHUSDT"]
    args, kwargs = session.get.call_args
    assert args[0].endswith("/fapi/v1/exchangeInfo")
    assert "params" not in kwargs or not kwargs["params"]


def _response(status: int, *, retry_after: str = "2", payload=None):
    resp = MagicMock()
    resp.status_code = status
    resp.headers = {"Retry-After": retry_after}
    resp.json.return_value = payload
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(str(status))
    return resp


def _ok_kline():
    return _response(
        200,
        payload=[
            [
                1_704_067_200_000,
                "100",
                "110",
                "90",
                "105",
                "12.5",
                1_704_068_099_999,
                "0",
                0,
                "0",
                "0",
                "0",
            ]
        ],
    )


class _Clock:
    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_fetch_klines_retries_after_429_using_retry_after():
    session = MagicMock()
    session.get.side_effect = [_response(429, retry_after="2"), _ok_kline()]
    clock = _Clock()
    client = BinanceUMPublicClient(session=session, sleeper=clock.sleep, clock=clock)

    candles = client.fetch_klines("BTCUSDT", interval="15m", limit=1)

    assert len(candles) == 1
    assert clock.slept == [2.0]
    assert session.get.call_count == 2


def test_fetch_klines_stops_after_418_ban():
    session = MagicMock()
    session.get.return_value = _response(418, retry_after="5")
    clock = _Clock()
    client = BinanceUMPublicClient(session=session, sleeper=clock.sleep, clock=clock)

    with pytest.raises(requests.HTTPError):
        client.fetch_klines("BTCUSDT")
    assert clock.slept == [5.0]
    session.get.assert_called_once()


def test_fetch_last_prices_keeps_valid_symbols_from_one_response():
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = [
        {"symbol": "ETHUSDT", "price": "3000.1", "time": 1},
        {"symbol": "BTCUSDT", "price": "6000.01", "time": 1},
        {"symbol": "../etc", "price": "1"},
        {"symbol": "SOLUSDT", "price": ""},
    ]
    session.get.return_value = resp
    client = BinanceUMPublicClient(session=session)

    assert client.fetch_last_prices() == {"BTCUSDT": "6000.01", "ETHUSDT": "3000.1"}
    args, kwargs = session.get.call_args
    assert args[0].endswith("/fapi/v1/ticker/price")
    assert not kwargs.get("params")


def test_fetch_klines_rejects_invalid_symbol():
    session = MagicMock()
    client = BinanceUMPublicClient(session=session)
    with pytest.raises(ValueError, match="invalid symbol"):
        client.fetch_klines("../etc")
    session.get.assert_not_called()
