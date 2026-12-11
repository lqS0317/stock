"""实盘执行：开仓挂止损，保护价变更时改挂止损。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

from paper_observer.config.loader import AppConfig
from paper_observer.journal import store as journal_store
from paper_observer.journal.models import SimulatedBuy
from paper_observer.market.trading_client import BinanceUMTradingClient
from paper_observer.patterns.types import PatternSide, PatternSignal

logger = logging.getLogger("paper_observer.trading")


@dataclass
class LiveOpenResult:
    buy: SimulatedBuy
    entry_order_id: str
    stop_order_id: str
    fill_price: Decimal
    quantity: Decimal


class LiveExecutor:
    def __init__(self, client: BinanceUMTradingClient, config: AppConfig) -> None:
        self.client = client
        self.config = config

    def open_with_stop(
        self,
        conn,
        signal: PatternSignal,
        *,
        protective_price: Decimal,
    ) -> LiveOpenResult | None:
        """市价开仓并挂标记价止损；成功后写入本地仓位。"""
        if journal_store.has_open_buy(conn, signal.symbol, side=signal.side.value):
            return None
        quote = self.config.buy_quote_usdt
        if quote is None or quote <= 0:
            raise ValueError("buy_quote_usdt required for live trading")

        self.client.ensure_symbol_ready(
            signal.symbol,
            leverage=self.config.leverage,
            margin_type=self.config.margin_type,
        )
        entry_id, fill_price, qty = self.client.place_market_entry(
            symbol=signal.symbol,
            side=signal.side,
            quote_usdt=quote,
            ref_price=signal.buy_price,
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
        buy = journal_store.insert_simulated_buy(conn, live_signal, quote_usdt=quote)
        if buy is None:
            logger.error("local insert failed after live entry symbol=%s", signal.symbol)
            return None
        journal_store.update_protective_price(conn, buy.id, protective_price)
        journal_store.update_live_orders(
            conn,
            buy.id,
            entry_order_id=entry_id,
            stop_order_id=None,
            position_qty=qty,
        )
        stop_id = self.client.place_stop_market(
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

    def sync_stop(self, conn, buy: SimulatedBuy, protective_price: Decimal) -> None:
        """保护价变化后撤旧挂新。"""
        if buy.position_qty is None or buy.position_qty <= 0:
            logger.warning("skip stop sync %s: missing qty", buy.symbol)
            return
        if buy.protective_price == protective_price and buy.stop_order_id:
            return
        stop_id = self.client.replace_stop(
            symbol=buy.symbol,
            side=PatternSide(buy.side),
            stop_price=protective_price,
            quantity=buy.position_qty,
            previous_order_id=buy.stop_order_id,
        )
        journal_store.update_protective_price(conn, buy.id, protective_price)
        journal_store.update_live_orders(
            conn,
            buy.id,
            entry_order_id=buy.entry_order_id,
            stop_order_id=stop_id,
            position_qty=buy.position_qty,
        )

    def ensure_stop(self, conn, buy: SimulatedBuy) -> None:
        """开仓后止损失败时，后续扫描补挂。"""
        if buy.stop_order_id or buy.protective_price is None or buy.position_qty is None:
            return
        stop_id = self.client.place_stop_market(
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

    def position_flat(self, buy: SimulatedBuy) -> bool:
        amt = self.client.position_amount(
            symbol=buy.symbol,
            side=PatternSide(buy.side),
        )
        return amt <= 0
