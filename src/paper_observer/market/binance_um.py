"""币安 U 本位永续公开 REST 客户端（无交易密钥）。"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

import requests

from paper_observer.market.models import ClosedCandle

logger = logging.getLogger("paper_observer.market")

DEFAULT_BASE_URL = "https://fapi.binance.com"
# 只接受币安合约符号，避免把外部字符串拼进请求参数。
_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,32}$")
# 限流等待封顶，避免异常的 Retry-After 把轮询卡住。
_MAX_RETRY_AFTER_SECONDS = 120.0
_MAX_RATE_LIMIT_ATTEMPTS = 3


class BinanceUMPublicClient:
    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        session: requests.Session | None = None,
        timeout: float = 10.0,
        sleeper: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout
        self._sleep = sleeper or time.sleep
        self._clock = clock or time.monotonic
        self._pause_lock = threading.Lock()
        self._resume_at = 0.0
        self._local = threading.local()

    def _http(self) -> requests.Session:
        """测试可注入同一个 session；正式并发时每个线程使用自己的 session。"""
        if self.session is not None:
            return self.session
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def _wait_for_resume(self) -> None:
        with self._pause_lock:
            remaining = self._resume_at - self._clock()
        if remaining > 0:
            self._sleep(remaining)

    def _extend_pause(self, seconds: float) -> None:
        """任一请求被限流时，所有线程都停到 Retry-After 之后。"""
        delay = min(max(seconds, 0.0), _MAX_RETRY_AFTER_SECONDS)
        with self._pause_lock:
            resume_at = self._clock() + delay
            if resume_at > self._resume_at:
                self._resume_at = resume_at
        self._sleep(delay)

    def _request(self, url: str, params: dict[str, Any] | None = None) -> requests.Response:
        for attempt in range(_MAX_RATE_LIMIT_ATTEMPTS):
            self._wait_for_resume()
            resp = self._http().get(url, params=params, timeout=self.timeout)
            status = resp.status_code
            if type(status) is int and status in (429, 418):
                delay = _retry_after_seconds(resp)
                logger.warning("binance rate limit status=%s retry_after=%.1f", status, delay)
                self._extend_pause(delay)
                # 418 是 IP 封禁，等待一次后把本轮请求失败关掉，避免继续打。
                if status == 418 or attempt == _MAX_RATE_LIMIT_ATTEMPTS - 1:
                    resp.raise_for_status()
                continue
            resp.raise_for_status()
            return resp
        raise RuntimeError("rate limit retries exhausted")

    def list_usdt_perpetuals(self, *, include_tradifi: bool = True) -> list[str]:
        """列出正在交易的 U 本位 USDT 永续；默认含股票类，热门池可关掉。"""
        url = f"{self.base_url}/fapi/v1/exchangeInfo"
        resp = self._request(url)
        payload = resp.json()
        rows = payload.get("symbols") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ValueError("exchangeInfo missing symbols")

        allowed_types = {"PERPETUAL", "TRADIFI_PERPETUAL"} if include_tradifi else {"PERPETUAL"}
        found: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("status") != "TRADING":
                continue
            # PERPETUAL 是币类永续，TRADIFI_PERPETUAL 是美股等股票类永续。
            if row.get("contractType") not in allowed_types:
                continue
            if row.get("quoteAsset") != "USDT":
                continue
            symbol = str(row.get("symbol") or "")
            if _SYMBOL_RE.fullmatch(symbol) is None:
                continue
            found.append(symbol)
        symbols = sorted(set(found))
        if not symbols:
            raise ValueError("no trading USDT-M perpetuals")
        return symbols

    def fetch_24hr_tickers(self) -> list[dict]:
        """一次拉取全部合约 24h 行情（含 count 成交笔数等）。不带 symbol 时权重为 40。"""
        url = f"{self.base_url}/fapi/v1/ticker/24hr"
        resp = self._request(url)
        payload = resp.json()
        if not isinstance(payload, list):
            raise ValueError("24hr ticker payload must be a list")
        return [row for row in payload if isinstance(row, dict)]

    def fetch_last_prices(self) -> dict[str, str]:
        """一次拉取全部合约的最新成交价。不带 symbol 时权重为 2。"""
        url = f"{self.base_url}/fapi/v1/ticker/price"
        resp = self._request(url)
        payload = resp.json()
        if not isinstance(payload, list):
            raise ValueError("ticker price payload must be a list")
        prices: dict[str, str] = {}
        for row in payload:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "")
            price = str(row.get("price") or "")
            if _SYMBOL_RE.fullmatch(symbol) is None or not price:
                continue
            prices[symbol] = price
        if not prices:
            raise ValueError("ticker price payload was empty")
        return prices

    def fetch_klines(
        self,
        symbol: str,
        *,
        interval: str = "15m",
        limit: int = 100,
        end_time_ms: int | None = None,
    ) -> list[ClosedCandle]:
        """拉取公开 K 线；失败时抛出异常由上层失败关闭。"""
        if _SYMBOL_RE.fullmatch(symbol) is None:
            raise ValueError("invalid symbol")
        url = f"{self.base_url}/fapi/v1/klines"
        resp = self._request(
            url,
            params={"symbol": symbol, "interval": interval, "limit": limit,
                    **({"endTime": end_time_ms} if end_time_ms is not None else {})},
        )
        payload = resp.json()
        if not isinstance(payload, list) or (not payload and end_time_ms is None):
            raise ValueError("empty klines payload")
        return [self._parse_kline(symbol, row) for row in payload]

    def fetch_mark_klines(
        self, symbol: str, *, start_time_ms: int, end_time_ms: int, limit: int
    ) -> list[ClosedCandle]:
        """以 1m 标记价 K 线复现实盘 MARK_PRICE 保护触发。"""
        if _SYMBOL_RE.fullmatch(symbol) is None:
            raise ValueError("invalid symbol")
        payload = self._request(
            f"{self.base_url}/fapi/v1/markPriceKlines",
            params={
                "symbol": symbol, "interval": "1m", "limit": limit,
                "startTime": start_time_ms, "endTime": end_time_ms,
            },
        ).json()
        if not isinstance(payload, list):
            raise ValueError("invalid mark klines payload")
        # 标记价 K 线的 volume 字段没有成交量含义，平仓逻辑只使用 OHLC。
        return [self._parse_kline(symbol, row) for row in payload]

    @staticmethod
    def _parse_kline(symbol: str, row: list[Any]) -> ClosedCandle:
        # Binance: [open_time, o, h, l, c, volume, close_time, ...]
        open_ms = int(row[0])
        close_ms = int(row[6])
        return ClosedCandle(
            symbol=symbol,
            open_time=datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc),
            close_time=datetime.fromtimestamp(close_ms / 1000, tz=timezone.utc),
            open=Decimal(str(row[1])),
            high=Decimal(str(row[2])),
            low=Decimal(str(row[3])),
            close=Decimal(str(row[4])),
            volume=Decimal(str(row[5])),
        )


def _retry_after_seconds(resp: requests.Response) -> float:
    raw = resp.headers.get("Retry-After") if getattr(resp, "headers", None) else None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 1.0
