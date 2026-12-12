"""实盘执行：开仓挂止损，保护价变更时改挂止损。"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable

import requests

from paper_observer.config.loader import AppConfig
from paper_observer.journal import store as journal_store
from paper_observer.journal.models import SimulatedBuy
from paper_observer.market.trading_client import (
    AmbiguousOrderResult,
    BinanceUMTradingClient,
)
from paper_observer.patterns.types import PatternSide, PatternSignal

logger = logging.getLogger("paper_observer.trading")
_STOP_ATTEMPTS = 3


@dataclass
class LiveOpenResult:
    buy: SimulatedBuy
    entry_order_id: str
    stop_order_id: str
    fill_price: Decimal
    quantity: Decimal


class LiveExecutor:
    def __init__(
        self,
        client: BinanceUMTradingClient,
        config: AppConfig,
        *,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self._sleep = sleeper or time.sleep

    def open_with_stop(
        self,
        conn,
        signal: PatternSignal,
        *,
        protective_price: Decimal,
        quote_usdt: Decimal | None = None,
    ) -> LiveOpenResult | None:
        """市价开仓并挂标记价止损；成功后写入本地仓位。"""
        if journal_store.has_open_buy(conn, signal.symbol, side=signal.side.value):
            return None
        quote = quote_usdt if quote_usdt is not None else self.config.buy_quote_usdt
        if quote is None or quote <= 0:
            raise ValueError("buy_quote_usdt required for live trading")

        self.client.ensure_symbol_ready(
            signal.symbol,
            leverage=self.config.leverage,
            margin_type=self.config.margin_type,
            auto_cap_leverage=self.config.auto_cap_leverage,
        )
        entry_id, fill_price, qty = self._place_entry_with_retry(
            conn=conn,
            signal=signal,
            quote_usdt=quote,
        )
        live_signal = PatternSignal(
            symbol=signal.symbol,
            pattern_tag=signal.pattern_tag,
            buy_price=fill_price,
            projected_price=signal.projected_price,
            signal_time=signal.signal_time,
            rule_version=signal.rule_version,
            protective_price=protective_price,
            side=signal.side,
        )
        buy: SimulatedBuy | None = None
        stop_id: str | None = None
        try:
            buy = journal_store.insert_simulated_buy(
                conn, live_signal, quote_usdt=quote
            )
            if buy is None:
                raise RuntimeError("local insert failed after live entry")
            journal_store.update_protective_price(conn, buy.id, protective_price)
            journal_store.update_live_orders(
                conn,
                buy.id,
                entry_order_id=entry_id,
                stop_order_id=None,
                position_qty=qty,
            )
            stop_id = self._place_stop_with_retry(
                conn=conn,
                symbol=signal.symbol,
                side=signal.side,
                stop_price=protective_price,
                quantity=qty,
            )
            journal_store.update_live_orders(
                conn,
                buy.id,
                entry_order_id=entry_id,
                stop_order_id=stop_id,
                position_qty=qty,
            )
        except Exception:
            if stop_id:
                try:
                    self.client.cancel_order(
                        symbol=signal.symbol,
                        order_id=stop_id,
                    )
                except Exception:
                    try:
                        journal_store.enqueue_algo_cleanup(
                            conn,
                            symbol=signal.symbol,
                            algo_id=stop_id,
                        )
                    except Exception:
                        logger.critical(
                            "failed to persist orphan stop id %s",
                            signal.symbol,
                        )
            self._emergency_close(signal.symbol, signal.side, qty, buy=buy, conn=conn)
            raise
        buy = journal_store.get_buy_by_id(conn, buy.id)
        assert buy is not None
        logger.info(
            "live opened %s %s qty=%s stop=%s",
            signal.symbol,
            signal.side.value,
            qty,
            protective_price,
        )
        return LiveOpenResult(
            buy=buy,
            entry_order_id=entry_id,
            stop_order_id=stop_id,
            fill_price=fill_price,
            quantity=qty,
        )

    def _place_entry_with_retry(
        self,
        *,
        conn,
        signal: PatternSignal,
        quote_usdt: Decimal,
    ) -> tuple[str, Decimal, Decimal]:
        """市价开仓按客户端 ID 幂等确认，避免超时后重复下单。"""
        client_order_id = f"po-en-{uuid.uuid4().hex[:30]}"
        try:
            return self.client.place_market_entry(
                symbol=signal.symbol,
                side=signal.side,
                quote_usdt=quote_usdt,
                ref_price=signal.buy_price,
                client_order_id=client_order_id,
            )
        except Exception as exc:
            if not _is_retryable_stop_error(exc):
                raise
            placement_error = exc
            for attempt in range(_STOP_ATTEMPTS):
                try:
                    found = self.client.query_order(
                        symbol=signal.symbol,
                        client_order_id=client_order_id,
                    )
                    return BinanceUMTradingClient.parse_market_fill(found)
                except Exception:
                    pass
                if attempt < _STOP_ATTEMPTS - 1:
                    self._sleep(0.5 * (2**attempt))
            journal_store.enqueue_entry_reconciliation(
                conn,
                symbol=signal.symbol,
                side=signal.side.value,
                client_order_id=client_order_id,
            )
            raise placement_error

    def sync_stop(self, conn, buy: SimulatedBuy, protective_price: Decimal) -> None:
        """保护价变化后撤旧挂新。"""
        if buy.position_qty is None or buy.position_qty <= 0:
            logger.warning("skip stop sync %s: missing qty", buy.symbol)
            return
        if buy.protective_price == protective_price and buy.stop_order_id:
            return
        stop_id = self._place_stop_with_retry(
            conn=conn,
            symbol=buy.symbol,
            side=PatternSide(buy.side),
            stop_price=protective_price,
            quantity=buy.position_qty,
        )
        try:
            journal_store.update_live_stop(
                conn,
                buy.id,
                protective_price=protective_price,
                stop_order_id=stop_id,
            )
        except Exception:
            try:
                self.client.cancel_order(symbol=buy.symbol, order_id=stop_id)
            except Exception:
                try:
                    journal_store.enqueue_algo_cleanup(
                        conn,
                        symbol=buy.symbol,
                        algo_id=stop_id,
                    )
                except Exception:
                    logger.critical(
                        "failed to persist replacement orphan id %s",
                        buy.symbol,
                    )
            raise
        if buy.stop_order_id:
            try:
                self.client.cancel_order(
                    symbol=buy.symbol,
                    order_id=buy.stop_order_id,
                )
            except Exception as exc:
                # 新止损已生效；旧止损保留比撤单失败后裸仓更安全。
                journal_store.enqueue_algo_cleanup(
                    conn,
                    symbol=buy.symbol,
                    algo_id=buy.stop_order_id,
                )
                logger.warning(
                    "old stop cancel failed %s: %s",
                    buy.symbol,
                    type(exc).__name__,
                )

    def ensure_stop(self, conn, buy: SimulatedBuy) -> None:
        """开仓后止损失败时，后续扫描补挂。"""
        if buy.stop_order_id or buy.protective_price is None or buy.position_qty is None:
            return
        stop_id = self._place_stop_with_retry(
            conn=conn,
            symbol=buy.symbol,
            side=PatternSide(buy.side),
            stop_price=buy.protective_price,
            quantity=buy.position_qty,
        )
        journal_store.update_live_orders(
            conn,
            buy.id,
            entry_order_id=buy.entry_order_id,
            stop_order_id=stop_id,
            position_qty=buy.position_qty,
        )

    def _place_stop_with_retry(
        self,
        *,
        conn,
        symbol: str,
        side: PatternSide,
        stop_price: Decimal,
        quantity: Decimal,
    ) -> str:
        """条件单结果不确定时按幂等 ID 查询；仅临时错误有限重试。"""
        client_algo_id = f"po-sl-{uuid.uuid4().hex[:30]}"
        try:
            return self.client.place_stop_market(
                symbol=symbol,
                side=side,
                stop_price=stop_price,
                quantity=quantity,
                client_algo_id=client_algo_id,
            )
        except Exception as exc:
            if not _is_retryable_stop_error(exc):
                raise
            placement_error = exc
            for attempt in range(_STOP_ATTEMPTS):
                try:
                    found = self.client.query_algo_order(
                        client_algo_id=client_algo_id
                    )
                    status = str(found.get("algoStatus") or "")
                    if status == "NEW":
                        algo_id = str(found.get("algoId") or "")
                        if algo_id:
                            return algo_id
                except Exception:
                    pass
                if attempt < _STOP_ATTEMPTS - 1:
                    self._sleep(0.5 * (2**attempt))
            journal_store.enqueue_algo_cleanup(
                conn,
                symbol=symbol,
                client_algo_id=client_algo_id,
            )
            raise placement_error

    def cleanup_pending_stops(self, conn) -> bool:
        """每轮开仓前查询并撤销此前结果不确定或撤单失败的条件单。"""
        all_clean = True
        for item in journal_store.list_pending_algo_cleanups(conn):
            try:
                payload = self.client.query_algo_order(
                    client_algo_id=item["client_algo_id"],
                    algo_id=item["algo_id"],
                )
                algo_id = str(payload.get("algoId") or "")
                status = str(payload.get("algoStatus") or "")
                if algo_id and status not in {
                    "CANCELED",
                    "EXPIRED",
                    "FINISHED",
                    "REJECTED",
                }:
                    self.client.cancel_order(
                        symbol=item["symbol"],
                        order_id=algo_id,
                    )
                journal_store.delete_pending_algo_cleanup(conn, int(item["id"]))
            except Exception as exc:
                all_clean = False
                logger.warning(
                    "pending algo cleanup failed %s: %s",
                    item["symbol"],
                    type(exc).__name__,
                )
        return all_clean

    def reconcile_before_scan(self, conn) -> bool:
        """开仓前双向核对未决订单、交易所仓位、本地仓位和保护单。"""
        if not self._reconcile_pending_entries(conn):
            return False
        if not self.cleanup_pending_stops(conn):
            return False
        try:
            exchange_positions = self.client.list_open_positions()
        except Exception as exc:
            logger.error(
                "exchange position reconciliation failed: %s",
                type(exc).__name__,
            )
            return False

        exchange = {
            (position.symbol, position.side.value): position
            for position in exchange_positions
        }
        local_buys = [buy for buy in journal_store.list_buys(conn) if buy.status == "open"]
        local = {(buy.symbol, buy.side): buy for buy in local_buys}
        if set(exchange) != set(local):
            logger.error(
                "live reconciliation mismatch exchange=%s local=%s",
                len(exchange),
                len(local),
            )
            return False

        for key, buy in local.items():
            position = exchange[key]
            if buy.position_qty is None or buy.position_qty != position.quantity:
                logger.error("live quantity mismatch %s %s", buy.symbol, buy.side)
                return False
            if buy.protective_price is None:
                logger.error("live protective price missing %s", buy.symbol)
                return False
            if not buy.stop_order_id:
                try:
                    self.ensure_stop(conn, buy)
                except Exception as exc:
                    logger.error(
                        "live stop recovery failed %s: %s",
                        buy.symbol,
                        type(exc).__name__,
                    )
                    return False
                continue
            try:
                payload = self.client.query_algo_order(
                    algo_id=buy.stop_order_id
                )
            except Exception as exc:
                logger.error(
                    "live stop reconciliation failed %s: %s",
                    buy.symbol,
                    type(exc).__name__,
                )
                return False
            if str(payload.get("algoStatus") or "") != "NEW":
                logger.error("live stop is not active %s", buy.symbol)
                return False
        try:
            open_algos = self.client.list_open_algo_orders()
        except Exception as exc:
            logger.error(
                "open algo reconciliation failed: %s",
                type(exc).__name__,
            )
            return False
        exchange_managed_ids = {
            str(item.get("algoId"))
            for item in open_algos
            if str(item.get("clientAlgoId") or "").startswith("po-sl-")
            and item.get("algoId")
        }
        local_stop_ids = {
            str(buy.stop_order_id)
            for buy in local.values()
            if buy.stop_order_id
        }
        if exchange_managed_ids != local_stop_ids:
            logger.error(
                "managed algo reconciliation mismatch exchange=%s local=%s",
                len(exchange_managed_ids),
                len(local_stop_ids),
            )
            return False
        return True

    def _reconcile_pending_entries(self, conn) -> bool:
        all_clean = True
        for item in journal_store.list_pending_entry_reconciliations(conn):
            try:
                payload = self.client.query_order(
                    symbol=item["symbol"],
                    client_order_id=item["client_order_id"],
                )
                status = str(payload.get("status") or "")
                if status == "FILLED":
                    _, _, quantity = BinanceUMTradingClient.parse_market_fill(payload)
                    self.client.place_market_exit(
                        symbol=item["symbol"],
                        side=PatternSide(item["side"]),
                        quantity=quantity,
                    )
                elif status not in {"CANCELED", "EXPIRED", "REJECTED"}:
                    all_clean = False
                    continue
                journal_store.delete_pending_entry_reconciliation(
                    conn, int(item["id"])
                )
            except Exception as exc:
                all_clean = False
                logger.warning(
                    "pending entry reconciliation failed %s: %s",
                    item["symbol"],
                    type(exc).__name__,
                )
        return all_clean

    def _emergency_close(
        self,
        symbol: str,
        side: PatternSide,
        quantity: Decimal,
        *,
        buy: SimulatedBuy | None,
        conn=None,
    ) -> None:
        """止损无法确认时立即只减仓；失败则保留本地 open 供后续补救。"""
        try:
            exit_price = self.client.place_market_exit(
                symbol=symbol,
                side=side,
                quantity=quantity,
            )
        except Exception as exc:
            logger.critical(
                "emergency exit failed %s %s: %s",
                symbol,
                side.value,
                type(exc).__name__,
            )
            raise RuntimeError("stop placement and emergency exit both failed") from exc
        if buy is not None and conn is not None:
            try:
                journal_store.close_simulated_buy(
                    conn,
                    buy.id,
                    sell_price=exit_price,
                    sell_time=datetime.now(timezone.utc),
                )
            except Exception as exc:
                logger.error(
                    "emergency exit local close failed %s: %s",
                    symbol,
                    type(exc).__name__,
                )
                raise RuntimeError(
                    "exchange position closed but local close failed"
                ) from exc
        logger.error("unprotected live entry closed immediately %s", symbol)

    def position_flat(self, buy: SimulatedBuy) -> bool:
        amt = self.client.position_amount(
            symbol=buy.symbol,
            side=PatternSide(buy.side),
        )
        return amt <= 0


def _is_retryable_stop_error(exc: Exception) -> bool:
    if isinstance(exc, AmbiguousOrderResult):
        return True
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return True
    if isinstance(exc, requests.HTTPError):
        response = exc.response
        status = getattr(response, "status_code", 0) if response is not None else 0
        return status == 429 or status >= 500
    return False
