"""检测编排：拉 K 线 → 形态 → 入账。"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from paper_observer.config.loader import AppConfig
from paper_observer.journal import store as journal_store
from paper_observer.journal.models import SimulatedBuy
from paper_observer.market.binance_um import BinanceUMPublicClient
from paper_observer.metrics.performance import compute_metrics
from paper_observer.market.models import ClosedCandle
from paper_observer.market.poller import require_closed_contiguous
from paper_observer.patterns.box_breakout import detect_box_breakout
from paper_observer.patterns.higher_high import detect_higher_high
from paper_observer.patterns.protective import resolve_protective_price
from paper_observer.patterns.types import PatternSignal

logger = logging.getLogger("paper_observer.scheduler")


def load_fixture_candles(path: Path) -> list[ClosedCandle]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    candles: list[ClosedCandle] = []
    for row in raw:
        candles.append(
            ClosedCandle(
                symbol=str(row["symbol"]),
                open_time=datetime.fromisoformat(row["open_time"]),
                close_time=datetime.fromisoformat(row["close_time"]),
                open=Decimal(str(row["open"])),
                high=Decimal(str(row["high"])),
                low=Decimal(str(row["low"])),
                close=Decimal(str(row["close"])),
                volume=Decimal(str(row["volume"])),
            )
        )
    return candles


def detect_signals(
    candles: list[ClosedCandle], config: AppConfig
) -> list[PatternSignal]:
    """对已校验的收盘序列跑形态；缺棒应由调用方先失败关闭。"""
    signals: list[PatternSignal] = []
    box = detect_box_breakout(candles, config.rules)
    if box is not None:
        signals.append(box)
    hh = detect_higher_high(candles, config.rules)
    if hh is not None:
        signals.append(hh)
    return signals


def process_symbol_candles(
    conn,
    config: AppConfig,
    candles: list[ClosedCandle],
    *,
    now: datetime | None = None,
) -> list[int]:
    """处理单符号 K 线；返回新插入的 buy id 列表。"""
    closed = require_closed_contiguous(candles, now=now)
    if closed is None:
        logger.info("fail-closed: missing bars or no closed candles")
        return []

    # 买入和保护价只看最近 lookback 根，再加上最新一根。
    signal_candles = _buy_window(closed, config)
    open_buy = journal_store.get_open_buy(conn, closed[-1].symbol)
    if open_buy is not None:
        if _maybe_sell(conn, open_buy, signal_candles, config):
            return []
        _save_metrics(conn, open_buy, closed, now)
        logger.info("skip %s: open simulated buy exists", open_buy.symbol)
        return []

    inserted_ids: list[int] = []
    for signal in detect_signals(signal_candles, config):
        buy = journal_store.insert_simulated_buy(
            conn, signal, quote_usdt=config.buy_quote_usdt
        )
        if buy is not None:
            _remember_protective_price(conn, buy.id, signal_candles, config)
            _save_metrics(conn, buy, closed, now)
            inserted_ids.append(buy.id)
            # 同一合约有未卖出的模拟买入时，不再记下一笔
            break
    return inserted_ids


def _buy_window(candles: list[ClosedCandle], config: AppConfig) -> list[ClosedCandle]:
    """买入计算使用最近 50 根已收盘 K 线，另加最新一根作为突破或回踩判断。"""
    size = config.rules.box.lookback + 1
    if len(candles) <= size:
        return candles
    return candles[-size:]


def _remember_protective_price(conn, buy_id: int, candles: list[ClosedCandle], config: AppConfig) -> None:
    level = resolve_protective_price(candles, config.rules)
    if level is not None:
        journal_store.update_protective_price(conn, buy_id, level)


def _maybe_sell(conn, buy: SimulatedBuy, candles: list[ClosedCandle], config: AppConfig) -> bool:
    """收盘价跌破当前保护价时记模拟卖出。返回是否已经卖出。"""
    level = resolve_protective_price(candles, config.rules)
    if level is None:
        level = buy.protective_price
    elif level != buy.protective_price:
        journal_store.update_protective_price(conn, buy.id, level)
    latest = candles[-1]
    entry = buy.entry_time if buy.entry_time.tzinfo else buy.entry_time.replace(tzinfo=timezone.utc)
    close_time = latest.close_time if latest.close_time.tzinfo else latest.close_time.replace(tzinfo=timezone.utc)
    if level is None or close_time <= entry or latest.close >= level:
        return False
    journal_store.close_simulated_buy(
        conn,
        buy.id,
        sell_price=latest.close,
        sell_time=close_time,
    )
    logger.info("sell %s at %s below protective %s", buy.symbol, latest.close, level)
    return True


def _save_metrics(conn, buy: SimulatedBuy, candles: list[ClosedCandle], now: datetime | None) -> None:
    """扫描时写下观察指标，网页只读数据库。"""
    metrics = compute_metrics(buy, candles, now=now)
    updated_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    journal_store.upsert_buy_metrics(
        conn,
        buy.id,
        floating_change_pct=f"{metrics.floating_change_pct:.4f}",
        max_gain_pct=f"{metrics.max_gain_pct:.4f}",
        max_drawdown_pct=f"{metrics.max_drawdown_pct:.4f}",
        updated_at=updated_at,
    )


def run_once(
    config: AppConfig,
    *,
    fixtures_dir: Path | None = None,
    client: BinanceUMPublicClient | None = None,
) -> int:
    """执行一轮检测；返回新插入笔数。"""
    conn = journal_store.connect(config.database_path)
    journal_store.init_db(conn)
    total = 0

    if fixtures_dir is not None:
        for path in sorted(Path(fixtures_dir).glob("*.json")):
            candles = load_fixture_candles(path)
            if not candles:
                continue
            # 用最后一根 close_time 作为“现在”，保证样本全部视为已收盘
            now = max(c.close_time for c in candles)
            total += len(process_symbol_candles(conn, config, candles, now=now))
        conn.close()
        return total

    um = client or BinanceUMPublicClient()
    try:
        # 未指定交易对时，每轮从公开 exchangeInfo 取全部正在交易的 U 本位永续。
        symbols = list(config.symbols) or um.list_usdt_perpetuals()
    except Exception as exc:
        logger.warning("market universe error: %s", exc)
        conn.close()
        return total
    logger.info(
        "scanning %s USDT-M perpetuals with concurrency %s",
        len(symbols),
        config.fetch_concurrency,
    )
    total += _scan_symbols(conn, config, um, symbols)
    conn.close()
    return total


def _scan_symbols(conn, config: AppConfig, um: BinanceUMPublicClient, symbols: list[str]) -> int:
    """并发拉取 K 线，回到当前线程后再写数据库。"""
    interval = config.rules.interval
    workers = max(1, min(config.fetch_concurrency, len(symbols)))
    candles_by_symbol: dict[str, list[ClosedCandle]] = {}
    errors: dict[str, Exception] = {}

    def fetch(symbol: str) -> tuple[str, list[ClosedCandle]]:
        candles = um.fetch_klines(symbol, interval=interval, limit=100)
        return symbol, candles

    if workers == 1:
        for symbol in symbols:
            try:
                _, candles = fetch(symbol)
                candles_by_symbol[symbol] = candles
            except Exception as exc:
                errors[symbol] = exc
            if config.request_delay_ms:
                time.sleep(config.request_delay_ms / 1000.0)
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="kline") as pool:
            futures = {pool.submit(fetch, symbol): symbol for symbol in symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    _, candles = future.result()
                    candles_by_symbol[symbol] = candles
                except Exception as exc:
                    errors[symbol] = exc

    total = 0
    for symbol in symbols:
        if symbol in errors:
            # 单个合约失败关闭，不影响本轮其他合约和已有记录。
            logger.warning("market error for %s: %s", symbol, errors[symbol])
            continue
        try:
            total += len(process_symbol_candles(conn, config, candles_by_symbol[symbol]))
        except Exception as exc:
            logger.warning("market error for %s: %s", symbol, exc)
    return total


def schedule_loop(config: AppConfig) -> None:
    """按配置间隔轮询。"""
    while True:
        run_once(config)
        time.sleep(config.poll_interval_seconds)
