"""扫描宇宙：手动白名单 ∪ 按 24h 成交笔数（人气）刷新的热门永续。"""

from __future__ import annotations

import logging
import time
from typing import Protocol

logger = logging.getLogger("paper_observer.market")


class UniverseClient(Protocol):
    def list_usdt_perpetuals(self, *, include_tradifi: bool = True) -> list[str]: ...

    def fetch_24hr_tickers(self) -> list[dict]: ...


def select_hot_symbols(
    tickers: list[dict],
    *,
    allowed: set[str],
    top_n: int,
) -> list[str]:
    """
    按 24h 成交笔数 count 降序取前 N（人气：交易次数，而非成交额）。
    只保留 allowed 内的合约（通常为加密永续，不含股票类）。
    """
    if top_n <= 0:
        return []
    ranked: list[tuple[str, int]] = []
    for row in tickers:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        if symbol not in allowed:
            continue
        try:
            trade_count = int(float(row.get("count") or 0))
        except (TypeError, ValueError):
            continue
        if trade_count <= 0:
            continue
        ranked.append((symbol, trade_count))
    ranked.sort(key=lambda item: item[1], reverse=True)
    return [symbol for symbol, _ in ranked[:top_n]]


def merge_scan_symbols(manual: list[str], hot: list[str]) -> list[str]:
    """手动优先，热门去重追加。"""
    out: list[str] = []
    seen: set[str] = set()
    for symbol in list(manual) + list(hot):
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        out.append(symbol)
    return out


class HotUniverseCache:
    """内存缓存热门列表；失败时沿用上一份。"""

    def __init__(self) -> None:
        self._symbols: list[str] = []
        self._fetched_at: float = 0.0

    @property
    def symbols(self) -> list[str]:
        return list(self._symbols)

    def refresh_if_due(
        self,
        client: UniverseClient,
        *,
        top_n: int,
        refresh_seconds: int,
        now: float | None = None,
    ) -> list[str]:
        if top_n <= 0:
            self._symbols = []
            return []
        clock = time.monotonic if now is None else (lambda: now)
        current = clock()
        if self._symbols and (current - self._fetched_at) < refresh_seconds:
            return list(self._symbols)
        try:
            allowed = set(client.list_usdt_perpetuals(include_tradifi=False))
            hot = select_hot_symbols(
                client.fetch_24hr_tickers(),
                allowed=allowed,
                top_n=top_n,
            )
            if not hot:
                raise ValueError("hot symbol list empty")
            self._symbols = hot
            self._fetched_at = current
            logger.info("hot universe refreshed: %s symbols", len(hot))
        except Exception as exc:
            if self._symbols:
                logger.warning(
                    "hot universe refresh failed, keep previous %s: %s",
                    len(self._symbols),
                    exc,
                )
            else:
                logger.warning("hot universe refresh failed: %s", exc)
        return list(self._symbols)
