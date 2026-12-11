import hashlib
import hmac
from decimal import Decimal
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest

from paper_observer.market.trading_client import BinanceUMTradingClient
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


def test_replace_stop_cancels_previous_then_places_new():
    session = MagicMock()

    def request(method, url, headers=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 200
        resp.content = b"{}"
        if "positionSide/dual" in url:
            resp.json.return_value = {"dualSidePosition": False}
        elif method == "DELETE":
            resp.json.return_value = {"orderId": 1}
        elif method == "POST" and "order" in url:
            resp.json.return_value = {"orderId": 99}
        else:
            resp.json.return_value = {}
        return resp

    session.request.side_effect = request
    info = MagicMock()
    info.raise_for_status = MagicMock()
    info.json.return_value = {
        "symbols": [
            {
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
    methods = [c.args[0] for c in session.request.call_args_list]
    assert "DELETE" in methods
    assert methods.count("POST") >= 1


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
