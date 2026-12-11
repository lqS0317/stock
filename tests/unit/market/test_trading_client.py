import hashlib
import hmac
from decimal import Decimal
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from paper_observer.market.trading_client import (
    AmbiguousOrderResult,
    BinanceUMTradingClient,
    InsufficientMarginError,
)
from paper_observer.patterns.types import PatternSide


def test_signed_request_uses_hmac_and_api_key_header():
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 200
    resp.content = b"{}"
    resp.json.return_value = {"dualSidePosition": False}
    session.request.return_value = resp

    client = BinanceUMTradingClient(
        api_key="key",
        api_secret="secret",
        session=session,
        clock_ms=lambda: 1_700_000_000_000,
    )
    client.is_hedge_mode()

    args, kwargs = session.request.call_args
    assert args[0] == "GET"
    parsed = urlparse(args[1])
    assert parsed.path.endswith("/fapi/v1/positionSide/dual")
    qs = parse_qs(parsed.query)
    assert "timestamp" in qs
    assert "signature" in qs
    raw = parsed.query.rsplit("&signature=", 1)[0]
    expect = hmac.new(b"secret", raw.encode(), hashlib.sha256).hexdigest()
    assert qs["signature"][0] == expect
    assert kwargs["headers"]["X-MBX-APIKEY"] == "key"
    # 日志/断言里不出现 secret 明文以外的误用：secret 仅用于计算。
    assert "secret" not in args[1]


def test_signed_request_classifies_insufficient_margin():
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 400
    resp.text = '{"code":-2019,"msg":"Margin is insufficient."}'
    session.request.return_value = resp
    client = BinanceUMTradingClient(
        api_key="key",
        api_secret="secret",
        session=session,
        clock_ms=lambda: 1_700_000_000_000,
    )

    with pytest.raises(InsufficientMarginError):
        client.is_hedge_mode()


def test_ensure_symbol_ready_caps_leverage_to_exchange_maximum():
    client = BinanceUMTradingClient(
        api_key="key",
        api_secret="secret",
        session=MagicMock(),
    )
    client.max_leverage = MagicMock(return_value=50)
    client.set_margin_type = MagicMock()
    client.set_leverage = MagicMock()

    actual = client.ensure_symbol_ready(
        "XRPUSDT",
        leverage=120,
        margin_type="ISOLATED",
        auto_cap_leverage=True,
    )

    assert actual == 50
    client.max_leverage.assert_called_once_with("XRPUSDT")
    client.set_leverage.assert_called_once_with("XRPUSDT", 50)


def test_max_leverage_reads_highest_exchange_bracket():
    client = BinanceUMTradingClient(
        api_key="key",
        api_secret="secret",
        session=MagicMock(),
    )
    client._signed_request = MagicMock(
        return_value=[
            {
                "symbol": "XRPUSDT",
                "brackets": [
                    {"bracket": 1, "initialLeverage": 75},
                    {"bracket": 2, "initialLeverage": 50},
                ],
            }
        ]
    )

    assert client.max_leverage("XRPUSDT") == 75


def test_get_filters_selects_requested_symbol_from_full_exchange_info():
    session = MagicMock()
    response = session.get.return_value
    response.json.return_value = {
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                ],
            },
            {
                "symbol": "IOTXUSDT",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.0000010"},
                    {"filterType": "LOT_SIZE", "stepSize": "1", "minQty": "1"},
                ],
            },
        ]
    }
    client = BinanceUMTradingClient(
        api_key="key",
        api_secret="secret",
        session=session,
    )

    filters = client.get_filters("IOTXUSDT")

    assert filters.tick_size == Decimal("0.0000010")
    assert filters.step_size == Decimal("1")
    assert filters.min_qty == Decimal("1")


def test_replace_stop_places_new_algo_before_cancelling_previous():
    session = MagicMock()

    def request(method, url, headers=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 200
        resp.content = b"{}"
        if "positionSide/dual" in url:
            resp.json.return_value = {"dualSidePosition": False}
        elif method == "DELETE":
            resp.json.return_value = {"algoId": 55, "code": "200"}
        elif method == "POST" and "algoOrder" in url:
            resp.json.return_value = {"algoId": 99, "algoStatus": "NEW"}
        else:
            resp.json.return_value = {}
        return resp

    session.request.side_effect = request
    info = MagicMock()
    info.raise_for_status = MagicMock()
    info.json.return_value = {
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "filters": [
                    {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                    {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                ]
            }
        ]
    }
    session.get.return_value = info

    client = BinanceUMTradingClient(
        api_key="key",
        api_secret="secret",
        session=session,
        clock_ms=lambda: 1_700_000_000_000,
    )
    order_id = client.replace_stop(
        symbol="BTCUSDT",
        side=PatternSide.LONG,
        stop_price=Decimal("100.12"),
        quantity=Decimal("0.01"),
        previous_order_id="55",
    )
    assert order_id == "99"
    calls = session.request.call_args_list
    methods = [c.args[0] for c in calls]
    assert methods == ["GET", "POST", "DELETE"]
    post_url = urlparse(calls[1].args[1])
    assert post_url.path.endswith("/fapi/v1/algoOrder")
    post_params = parse_qs(post_url.query)
    assert post_params["algoType"] == ["CONDITIONAL"]
    assert post_params["type"] == ["STOP_MARKET"]
    assert post_params["price"] == ["100.12"]
    assert "stopPrice" not in post_params
    delete_url = urlparse(calls[2].args[1])
    assert delete_url.path.endswith("/fapi/v1/algoOrder")
    assert parse_qs(delete_url.query)["algoId"] == ["55"]


def test_market_entry_uses_idempotent_client_id_and_requires_filled_result():
    session = MagicMock()
    client = BinanceUMTradingClient(
        api_key="mock",
        api_secret="mock",
        session=session,
    )
    client._hedge_mode = False
    client.get_filters = MagicMock(
        return_value=type(
            "Filters",
            (),
            {
                "step_size": Decimal("0.001"),
                "min_qty": Decimal("0.001"),
            },
        )()
    )
    response = session.request.return_value
    response.status_code = 200
    response.json.return_value = {
        "orderId": 123,
        "status": "FILLED",
        "avgPrice": "100.5",
        "executedQty": "1",
    }

    result = client.place_market_entry(
        symbol="BTCUSDT",
        side=PatternSide.LONG,
        quote_usdt=Decimal("100"),
        ref_price=Decimal("100"),
        client_order_id="po-en-test",
    )

    assert result == ("123", Decimal("100.5"), Decimal("1"))
    _, url = session.request.call_args.args
    params = parse_qs(urlparse(url).query)
    assert params["newClientOrderId"] == ["po-en-test"]
    assert params["newOrderRespType"] == ["RESULT"]


def test_market_entry_malformed_success_response_is_ambiguous():
    session = MagicMock()
    client = BinanceUMTradingClient(
        api_key="mock",
        api_secret="mock",
        session=session,
    )
    client._hedge_mode = False
    client.get_filters = MagicMock(
        return_value=type(
            "Filters",
            (),
            {
                "step_size": Decimal("0.001"),
                "min_qty": Decimal("0.001"),
            },
        )()
    )
    response = session.request.return_value
    response.status_code = 200
    response.json.return_value = {}

    with pytest.raises(AmbiguousOrderResult):
        client.place_market_entry(
            symbol="BTCUSDT",
            side=PatternSide.LONG,
            quote_usdt=Decimal("100"),
            ref_price=Decimal("100"),
            client_order_id="po-en-test",
        )


def test_query_market_order_uses_original_client_id():
    session = MagicMock()
    response = session.request.return_value
    response.status_code = 200
    response.json.return_value = {
        "orderId": 123,
        "status": "FILLED",
        "avgPrice": "100",
        "executedQty": "1",
    }
    client = BinanceUMTradingClient(
        api_key="mock",
        api_secret="mock",
        session=session,
    )

    payload = client.query_order(
        symbol="BTCUSDT",
        client_order_id="po-en-test",
    )

    assert payload["orderId"] == 123
    method, url = session.request.call_args.args
    assert method == "GET"
    params = parse_qs(urlparse(url).query)
    assert params["origClientOrderId"] == ["po-en-test"]


def test_list_open_positions_normalizes_one_way_sides():
    client = BinanceUMTradingClient(
        api_key="mock",
        api_secret="mock",
        session=MagicMock(),
    )
    client._hedge_mode = False
    client._signed_request = MagicMock(
        return_value=[
            {
                "symbol": "BTCUSDT_261225",
                "positionSide": "BOTH",
                "positionAmt": "0",
            },
            {"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "0.5"},
            {"symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "-2"},
            {"symbol": "SOLUSDT", "positionSide": "BOTH", "positionAmt": "0"},
        ]
    )

    positions = client.list_open_positions()

    assert [(p.symbol, p.side, p.quantity) for p in positions] == [
        ("BTCUSDT", PatternSide.LONG, Decimal("0.5")),
        ("ETHUSDT", PatternSide.SHORT, Decimal("2")),
    ]


def test_list_open_algo_orders_uses_exchange_wide_endpoint():
    client = BinanceUMTradingClient(
        api_key="mock",
        api_secret="mock",
        session=MagicMock(),
    )
    client._signed_request = MagicMock(
        return_value=[
            {
                "algoId": 22,
                "clientAlgoId": "po-sl-test",
                "algoStatus": "NEW",
            }
        ]
    )

    rows = client.list_open_algo_orders()

    assert rows[0]["algoId"] == 22
    client._signed_request.assert_called_once_with(
        "GET", "/fapi/v1/openAlgoOrders", {}
    )


@pytest.mark.parametrize("side", [PatternSide.LONG, PatternSide.SHORT])
@pytest.mark.parametrize("hedge", [False, True])
def test_market_exit_reduces_only_requested_leg(side, hedge):
    session = MagicMock()
    client = BinanceUMTradingClient(api_key="mock", api_secret="mock", session=session)
    client._hedge_mode = hedge
    response = session.request.return_value
    response.status_code = 200
    response.json.return_value = {"status": "FILLED", "avgPrice": "99.5"}
    assert client.place_market_exit(symbol="BTCUSDT", side=side, quantity=Decimal("1.2")) == Decimal("99.5")
    method, url = session.request.call_args.args
    params = parse_qs(urlparse(url).query)
    assert method == "POST"
    assert params["type"] == ["MARKET"] and params["quantity"] == ["1.2"]
    assert params["side"] == ["SELL" if side == PatternSide.LONG else "BUY"]
    if hedge:
        assert params["positionSide"] == [side.value.upper()] and "reduceOnly" not in params
    else:
        assert params["reduceOnly"] == ["true"] and "positionSide" not in params


@pytest.mark.parametrize("rows", [[], [{"symbol": "BTCUSDT", "positionSide": "LONG"}],
                                      [{"symbol": "BTCUSDT", "positionSide": "SHORT", "positionAmt": "0"}]])
def test_absent_or_malformed_position_not_flat(rows):
    client = BinanceUMTradingClient(api_key="mock", api_secret="mock", session=MagicMock())
    client._hedge_mode = True
    client._signed_request = MagicMock(return_value=rows)
    with pytest.raises((ValueError, KeyError)):
        client.position_amount(symbol="BTCUSDT", side=PatternSide.LONG)


def test_algo_order_rate_limit_does_not_sleep_with_unprotected_position():
    session = MagicMock()
    response = session.request.return_value
    response.status_code = 429
    response.headers = {"Retry-After": "120"}
    error = requests.HTTPError("rate limited", response=response)
    response.raise_for_status.side_effect = error
    sleeper = MagicMock()
    client = BinanceUMTradingClient(
        api_key="mock",
        api_secret="mock",
        session=session,
        sleeper=sleeper,
    )

    with pytest.raises(requests.HTTPError):
        client._signed_request(
            "POST",
            "/fapi/v1/algoOrder",
            {"clientAlgoId": "po-sl-test"},
        )

    sleeper.assert_not_called()
