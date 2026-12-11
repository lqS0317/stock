"""币安 U 本位主网签名交易客户端（仅 live_trading 使用）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable
from urllib.parse import urlencode

import requests

from paper_observer.market.binance_um import DEFAULT_BASE_URL, _retry_after_seconds
from paper_observer.market.quantity import quantize_to_step, quantity_from_quote
from paper_observer.patterns.types import PatternSide

logger = logging.getLogger("paper_observer.trading")

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,32}$")
_MAX_RATE_LIMIT_ATTEMPTS = 3
_MAX_RETRY_AFTER_SECONDS = 120.0


class AmbiguousOrderResult(RuntimeError):
    """请求已发送，但响应无法证明订单是否成功。"""


class InsufficientMarginError(RuntimeError):
    """可用保证金不足，交易所明确拒绝了开仓。"""


class SymbolFilters:
    def __init__(self, *, tick_size: Decimal, step_size: Decimal, min_qty: Decimal) -> None:
        self.tick_size = tick_size
        self.step_size = step_size
        self.min_qty = min_qty


@dataclass(frozen=True)
class ExchangePosition:
    symbol: str
    side: PatternSide
    quantity: Decimal


class BinanceUMTradingClient:
    """主网签名 REST。密钥只用于请求头/签名，不写日志。"""

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        base_url: str = DEFAULT_BASE_URL,
        session: requests.Session | None = None,
        timeout: float = 10.0,
        clock_ms: Callable[[], int] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        if not api_key or not api_secret:
            raise ValueError("api_key and api_secret are required")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._api_secret = api_secret
        self.session = session or requests.Session()
        self.timeout = timeout
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._sleep = sleeper if sleeper is not None else time.sleep
        self._filters: dict[str, SymbolFilters] = {}
        self._hedge_mode: bool | None = None

    def ensure_symbol_ready(
        self,
        symbol: str,
        *,
        leverage: int,
        margin_type: str,
        auto_cap_leverage: bool = True,
    ) -> int:
        self._validate_symbol(symbol)
        actual_leverage = leverage
        if auto_cap_leverage:
            actual_leverage = min(leverage, self.max_leverage(symbol))
        self.set_margin_type(symbol, margin_type)
        self.set_leverage(symbol, actual_leverage)
        logger.info(
            "leverage ready %s requested=%s actual=%s",
            symbol,
            leverage,
            actual_leverage,
        )
        return actual_leverage

    def max_leverage(self, symbol: str) -> int:
        """查询币对当前可设置的最高杠杆；异常响应失败关闭。"""
        self._validate_symbol(symbol)
        payload = self._signed_request(
            "GET",
            "/fapi/v1/leverageBracket",
            {"symbol": symbol},
        )
        rows = payload if isinstance(payload, list) else [payload]
        for row in rows:
            if not isinstance(row, dict) or str(row.get("symbol") or "") != symbol:
                continue
            brackets = row.get("brackets")
            if not isinstance(brackets, list):
                break
            values = [
                item.get("initialLeverage")
                for item in brackets
                if isinstance(item, dict)
                and type(item.get("initialLeverage")) is int
                and 1 <= item["initialLeverage"] <= 125
            ]
            if values:
                return max(values)
        raise ValueError("leverageBracket missing valid maximum")

    def set_leverage(self, symbol: str, leverage: int) -> None:
        self._signed_request(
            "POST",
            "/fapi/v1/leverage",
            {"symbol": symbol, "leverage": leverage},
        )

    def set_margin_type(self, symbol: str, margin_type: str) -> None:
        try:
            self._signed_request(
                "POST",
                "/fapi/v1/marginType",
                {"symbol": symbol, "marginType": margin_type},
            )
        except requests.HTTPError as exc:
            # -4046 表示保证金模式未变化，可忽略。
            body = _safe_error_body(exc.response)
            if "-4046" in body or "No need to change margin type" in body:
                return
            raise

    def is_hedge_mode(self) -> bool:
        if self._hedge_mode is None:
            payload = self._signed_request("GET", "/fapi/v1/positionSide/dual", {})
            mode = payload.get("dualSidePosition")
            if not isinstance(mode, bool):
                raise ValueError("invalid position mode")
            self._hedge_mode = mode
        return self._hedge_mode

    def get_filters(self, symbol: str) -> SymbolFilters:
        self._validate_symbol(symbol)
        if symbol in self._filters:
            return self._filters[symbol]
        resp = self.session.get(
            f"{self.base_url}/fapi/v1/exchangeInfo",
            params={"symbol": symbol},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        rows = payload.get("symbols") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            raise ValueError("exchangeInfo missing symbol")
        symbol_row = next(
            (
                row
                for row in rows
                if isinstance(row, dict) and row.get("symbol") == symbol
            ),
            None,
        )
        if symbol_row is None:
            raise ValueError("exchangeInfo missing requested symbol")
        filters = symbol_row.get("filters")
        if not isinstance(filters, list):
            raise ValueError("exchangeInfo missing filters")
        tick = step = min_qty = None
        for item in filters:
            if not isinstance(item, dict):
                continue
            if item.get("filterType") == "PRICE_FILTER":
                tick = Decimal(str(item["tickSize"]))
            elif item.get("filterType") == "LOT_SIZE":
                step = Decimal(str(item["stepSize"]))
                min_qty = Decimal(str(item["minQty"]))
        if tick is None or step is None or min_qty is None:
            raise ValueError("symbol filters incomplete")
        parsed = SymbolFilters(tick_size=tick, step_size=step, min_qty=min_qty)
        self._filters[symbol] = parsed
        return parsed

    def place_market_entry(
        self,
        *,
        symbol: str,
        side: PatternSide,
        quote_usdt: Decimal,
        ref_price: Decimal,
        client_order_id: str,
    ) -> tuple[str, Decimal, Decimal]:
        """市价开仓。返回 (order_id, avg_price, qty)。"""
        filters = self.get_filters(symbol)
        qty = quantity_from_quote(
            quote_usdt=quote_usdt,
            price=ref_price,
            step_size=filters.step_size,
            min_qty=filters.min_qty,
        )
        params: dict[str, Any] = {
            "symbol": symbol,
            "side": "BUY" if side == PatternSide.LONG else "SELL",
            "type": "MARKET",
            "quantity": _decimal_str(qty),
            "newClientOrderId": client_order_id,
            "newOrderRespType": "RESULT",
        }
        if self.is_hedge_mode():
            params["positionSide"] = "LONG" if side == PatternSide.LONG else "SHORT"
        try:
            payload = self._signed_request("POST", "/fapi/v1/order", params)
            return self.parse_market_fill(payload)
        except ValueError as exc:
            raise AmbiguousOrderResult("market entry result is ambiguous") from exc

    @staticmethod
    def parse_market_fill(payload: Any) -> tuple[str, Decimal, Decimal]:
        """只接受已完全成交的市价单，拒绝用参考价伪造成交结果。"""
        if not isinstance(payload, dict) or payload.get("status") != "FILLED":
            raise ValueError("market entry fill not confirmed")
        order_id = str(payload.get("orderId") or "")
        avg = Decimal(str(payload.get("avgPrice") or "0"))
        filled = Decimal(str(payload.get("executedQty") or "0"))
        if avg <= 0 and filled > 0:
            quote = Decimal(str(payload.get("cumQuote") or "0"))
            if quote > 0:
                avg = quote / filled
        if avg <= 0:
            raise ValueError("market entry average price missing")
        if not order_id or filled <= 0:
            raise ValueError("market entry failed")
        return order_id, avg, filled

    def query_order(self, *, symbol: str, client_order_id: str) -> dict[str, Any]:
        """按客户端 ID 查询普通订单，用于开仓超时后的幂等确认。"""
        self._validate_symbol(symbol)
        payload = self._signed_request(
            "GET",
            "/fapi/v1/order",
            {"symbol": symbol, "origClientOrderId": client_order_id},
        )
        if not isinstance(payload, dict) or not payload.get("orderId"):
            raise ValueError("order query returned invalid payload")
        return payload

    def place_market_exit(
        self, *, symbol: str, side: PatternSide, quantity: Decimal
    ) -> Decimal:
        """只减指定仓位；单向模式强制 reduceOnly，双向模式指定被平的一腿。"""
        self._validate_symbol(symbol)
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError("invalid close quantity")
        params = {
            "symbol": symbol, "type": "MARKET", "quantity": _decimal_str(quantity),
            "side": "SELL" if side == PatternSide.LONG else "BUY",
            "newOrderRespType": "RESULT",
        }
        if self.is_hedge_mode():
            params["positionSide"] = side.value.upper()
        else:
            params["reduceOnly"] = "true"
        result = self._signed_request("POST", "/fapi/v1/order", params)
        avg = Decimal(str(result.get("avgPrice") or "0"))
        if result.get("status") != "FILLED" or not avg.is_finite() or avg <= 0:
            raise ValueError("market exit fill not confirmed")
        return avg

    def place_stop_market(
        self,
        *,
        symbol: str,
        side: PatternSide,
        stop_price: Decimal,
        quantity: Decimal,
        client_algo_id: str | None = None,
    ) -> str:
        """通过 Algo 条件单挂保护止损。多头卖出，空头买入。"""
        filters = self.get_filters(symbol)
        px = quantize_to_step(stop_price, filters.tick_size)
        qty = quantize_to_step(quantity, filters.step_size)
        if px <= 0 or qty <= 0:
            raise ValueError("invalid stop price or quantity")
        params: dict[str, Any] = {
            "algoType": "CONDITIONAL",
            "symbol": symbol,
            "side": "SELL" if side == PatternSide.LONG else "BUY",
            "type": "STOP_MARKET",
            "price": _decimal_str(px),
            "quantity": _decimal_str(qty),
            "reduceOnly": "true",
            "workingType": "MARK_PRICE",
        }
        if client_algo_id:
            params["clientAlgoId"] = client_algo_id
        if self.is_hedge_mode():
            params["positionSide"] = "LONG" if side == PatternSide.LONG else "SHORT"
            params.pop("reduceOnly", None)
        try:
            payload = self._signed_request("POST", "/fapi/v1/algoOrder", params)
        except ValueError as exc:
            raise AmbiguousOrderResult("stop algo result is ambiguous") from exc
        if not isinstance(payload, dict):
            raise AmbiguousOrderResult("stop algo result is not an object")
        algo_id = str(payload.get("algoId") or "")
        if not algo_id or str(payload.get("algoStatus") or "") != "NEW":
            raise AmbiguousOrderResult("stop algo order is not confirmed active")
        return algo_id

    def cancel_order(self, *, symbol: str, order_id: str) -> None:
        try:
            self._signed_request(
                "DELETE",
                "/fapi/v1/algoOrder",
                {"algoId": order_id},
            )
        except requests.HTTPError as exc:
            body = _safe_error_body(exc.response)
            # 已成交/已取消时视为成功，避免卡死改单。
            if any(code in body for code in ("-2011", "-2013", "Unknown order")):
                logger.info("stop order already gone symbol=%s", symbol)
                return
            raise

    def query_algo_order(
        self,
        *,
        client_algo_id: str | None = None,
        algo_id: str | None = None,
    ) -> dict[str, Any]:
        """按客户端幂等 ID 或交易所 ID 查询条件单。"""
        if bool(client_algo_id) == bool(algo_id):
            raise ValueError("exactly one algo order id is required")
        params = (
            {"clientAlgoId": client_algo_id}
            if client_algo_id
            else {"algoId": algo_id}
        )
        payload = self._signed_request("GET", "/fapi/v1/algoOrder", params)
        if not isinstance(payload, dict) or not payload.get("algoId"):
            raise ValueError("algo order query returned invalid payload")
        return payload

    def list_open_algo_orders(self) -> list[dict[str, Any]]:
        """列出交易所当前全部未完成条件单，用于发现崩溃窗口产生的孤儿单。"""
        payload = self._signed_request("GET", "/fapi/v1/openAlgoOrders", {})
        if not isinstance(payload, list):
            raise ValueError("open algo orders payload invalid")
        return [item for item in payload if isinstance(item, dict)]

    def replace_stop(
        self,
        *,
        symbol: str,
        side: PatternSide,
        stop_price: Decimal,
        quantity: Decimal,
        previous_order_id: str | None,
    ) -> str:
        new_id = self.place_stop_market(
            symbol=symbol,
            side=side,
            stop_price=stop_price,
            quantity=quantity,
        )
        if previous_order_id:
            self.cancel_order(symbol=symbol, order_id=previous_order_id)
        return new_id

    def position_amount(self, *, symbol: str, side: PatternSide) -> Decimal:
        rows = self._signed_request("GET", "/fapi/v2/positionRisk", {"symbol": symbol})
        if not isinstance(rows, list):
            raise ValueError("positionRisk payload invalid")
        hedge = self.is_hedge_mode()
        want = "LONG" if side == PatternSide.LONG else "SHORT"
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get("symbol")) != symbol:
                continue
            if row.get("positionSide") != (want if hedge else "BOTH"):
                continue
            amt = Decimal(str(row["positionAmt"]))
            if not amt.is_finite():
                raise ValueError("invalid position amount")
            if not hedge:
                if side == PatternSide.LONG:
                    return max(amt, Decimal("0"))
                return abs(min(amt, Decimal("0")))
            return abs(amt)
        raise ValueError("positionRisk missing requested position")

    def list_open_positions(self) -> list[ExchangePosition]:
        """列出所有非零仓位并统一为多/空方向和正数量。"""
        hedge = self.is_hedge_mode()
        rows = self._signed_request("GET", "/fapi/v2/positionRisk", {})
        if not isinstance(rows, list):
            raise ValueError("positionRisk payload invalid")
        out: list[ExchangePosition] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "")
            amount = Decimal(str(row.get("positionAmt") or "0"))
            if not amount.is_finite():
                raise ValueError("invalid position amount")
            if amount == 0:
                continue
            if _SYMBOL_RE.fullmatch(symbol) is None:
                raise ValueError("positionRisk contains invalid symbol")
            if hedge:
                raw_side = str(row.get("positionSide") or "")
                if raw_side not in {"LONG", "SHORT"}:
                    raise ValueError("invalid hedge position side")
                side = PatternSide(raw_side.lower())
            else:
                side = PatternSide.LONG if amount > 0 else PatternSide.SHORT
            out.append(
                ExchangePosition(
                    symbol=symbol,
                    side=side,
                    quantity=abs(amount),
                )
            )
        return out

    def _signed_request(self, method: str, path: str, params: dict[str, Any]) -> Any:
        payload = dict(params)
        payload["timestamp"] = self._clock_ms()
        payload.setdefault("recvWindow", 5000)
        query = urlencode(payload, doseq=True)
        signature = hmac.new(
            self._api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        signed_query = f"{query}&signature={signature}"
        url = f"{self.base_url}{path}?{signed_query}"
        headers = {"X-MBX-APIKEY": self._api_key}
        # Algo 创建由上层按 clientAlgoId 查询后重试，避免两层重试叠加。
        idempotent_order_post = (
            method == "POST"
            and path == "/fapi/v1/order"
            and bool(payload.get("newClientOrderId"))
        )
        immediate_order_post = (
            method == "POST" and path == "/fapi/v1/algoOrder"
        ) or idempotent_order_post
        attempts = 1 if immediate_order_post else _MAX_RATE_LIMIT_ATTEMPTS
        for attempt in range(attempts):
            resp = self.session.request(method, url, headers=headers, timeout=self.timeout)
            status = resp.status_code
            if type(status) is int and status in (429, 418):
                logger.warning("binance trading rate limit status=%s", status)
                if immediate_order_post:
                    resp.raise_for_status()
                delay = min(_retry_after_seconds(resp), _MAX_RETRY_AFTER_SECONDS)
                self._sleep(delay)
                if status == 418 or attempt == attempts - 1:
                    resp.raise_for_status()
                continue
            if status >= 400:
                body = _safe_error_body(resp)
                if _binance_error_code(body) == -2019:
                    raise InsufficientMarginError(
                        "available margin is insufficient"
                    )
                # 不把完整 URL（含签名）打进日志。
                logger.error(
                    "binance trading error method=%s path=%s status=%s body=%s",
                    method,
                    path,
                    status,
                    body[:300],
                )
                resp.raise_for_status()
            if not resp.content:
                return {}
            return resp.json()
        raise RuntimeError("trading rate limit retries exhausted")

    @staticmethod
    def _validate_symbol(symbol: str) -> None:
        if _SYMBOL_RE.fullmatch(symbol) is None:
            raise ValueError("invalid symbol")


def _decimal_str(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _safe_error_body(resp: requests.Response | None) -> str:
    if resp is None:
        return ""
    try:
        return resp.text or ""
    except Exception:
        return ""


def _binance_error_code(body: str) -> int | None:
    try:
        payload = json.loads(body)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    code = payload.get("code")
    return code if type(code) is int else None
