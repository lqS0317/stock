"""检测编排：拉 K 线 → 形态 → 入账。"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from paper_observer.config.loader import AppConfig
from paper_observer.journal import store as journal_store
from paper_observer.journal.models import SimulatedBuy
from paper_observer.market.binance_um import BinanceUMPublicClient
from paper_observer.market.trading_client import InsufficientMarginError
from paper_observer.metrics.performance import compute_metrics
from paper_observer.market.models import ClosedCandle
from paper_observer.market.poller import drop_forming_candles, require_closed_contiguous
from paper_observer.market.universe import HotUniverseCache, merge_scan_symbols
from paper_observer.patterns.box_breakout import (
    detect_box_breakout,
    detect_reset_box_break,
)
from paper_observer.patterns.higher_high import detect_higher_high, detect_lower_low
from paper_observer.patterns.htf_bias import filter_signals_by_htf_bias, htf_rules_for
from paper_observer.patterns.protective import (
    advance_protective_price,
    favorable_close,
    profit_step_protective_price,
    resolve_protective_price,
)
from paper_observer.patterns.reclaim import detect_reset_reclaim
from paper_observer.patterns.trend_invalidation import filter_signals_by_trend_validity
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.notify.notifier import Notifier
from paper_observer.scheduler.paper_exit import MS, MINUTE, evaluate_paper_protection, new_checkpoint
from paper_observer.trading.live_executor import LiveExecutor

logger = logging.getLogger("paper_observer.scheduler")
_INSUFFICIENT_BALANCE_COOLDOWN_SECONDS = 600.0


class InsufficientBalanceGuard:
    """余额不足后暂停新开仓；持仓同步和止损管理不受影响。"""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        cooldown_seconds: float = _INSUFFICIENT_BALANCE_COOLDOWN_SECONDS,
    ) -> None:
        self._clock = clock
        self._cooldown_seconds = cooldown_seconds
        self._blocked_until = 0.0

    def is_blocked(self) -> bool:
        return self._clock() < self._blocked_until

    def block(self) -> bool:
        if self.is_blocked():
            return False
        self._blocked_until = self._clock() + self._cooldown_seconds
        return True


def _build_notifier(config: AppConfig) -> Notifier | None:
    n = config.notify
    if not (
        n.telegram_bot_token
        or n.lark_webhook_url
        or n.dingtalk_webhook_url
    ):
        return None
    try:
        return Notifier(
            telegram_bot_token=n.telegram_bot_token,
            telegram_chat_id=n.telegram_chat_id,
            lark_webhook_url=n.lark_webhook_url,
            dingtalk_webhook_url=n.dingtalk_webhook_url,
            dingtalk_secret=n.dingtalk_secret,
        )
    except ValueError as exc:
        logger.error("notify config invalid: %s", exc)
        return None


def _notify(notifier: Notifier | None, message: str) -> None:
    if notifier is None:
        return
    try:
        notifier.notify(message)
    except Exception as exc:
        logger.error("notify dispatch failed: %s", type(exc).__name__)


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
    candles: list[ClosedCandle],
    config: AppConfig,
    *,
    htf_candles: list[ClosedCandle] | None = None,
) -> list[PatternSignal]:
    """对已校验的收盘序列跑形态；缺棒应由调用方先失败关闭。"""
    if config.rules.structure_interval:
        if len(candles) < 2:
            return []
        if config.entries_after is not None and candles[-1].close_time <= config.entries_after:
            return []
        hour_start = candles[-1].open_time.replace(minute=0, second=0, microsecond=0)
        hourly = _closed_hourly_at(htf_candles, hour_start, symbol=candles[-1].symbol)
        if not hourly:
            return []
        rules = config.rules
        candidates = [
            detect_reset_box_break(candles, rules, structure_candles=hourly)
            if rules.enable_reset_box_break else None,
            detect_higher_high(hourly, rules, entry_candles=candles),
            detect_lower_low(hourly, rules, entry_candles=candles),
            detect_reset_reclaim(hourly, rules, entry_candles=candles),
        ]
        return filter_signals_by_trend_validity(
            [signal for signal in candidates if signal is not None], hourly, rules
        )

    signals: list[PatternSignal] = []
    # 箱体突破、左右侧横盘、高低点抬高或降低。
    box = detect_box_breakout(candles, config.rules)
    if box is not None:
        signals.append(box)
    if config.rules.enable_reset_box_break:
        reset_break = detect_reset_box_break(candles, config.rules)
        if reset_break is not None:
            signals.append(reset_break)
    hh = detect_higher_high(candles, config.rules)
    if hh is not None:
        signals.append(hh)
    ll = detect_lower_low(candles, config.rules)
    if ll is not None:
        signals.append(ll)
    reclaim = detect_reset_reclaim(candles, config.rules)
    if reclaim is not None:
        signals.append(reclaim)
    # 抬高趋势跌破前低禁多；下跌趋势涨破前高禁空。
    signals = filter_signals_by_trend_validity(signals, candles, config.rules)
    return filter_signals_by_htf_bias(signals, htf_candles, config.rules)


def _closed_hourly_at(
    candles: list[ClosedCandle] | None, hour_start: datetime, *, symbol: str
) -> list[ClosedCandle] | None:
    """截至整点已经完整收盘的小时序列；缺失或过期时不用旧结构。"""
    hour = timedelta(hours=1)
    closed = require_closed_contiguous(candles or [], now=hour_start, interval=hour)
    if (
        not closed
        or closed[-1].open_time != hour_start - hour
        or any(bar.symbol != symbol for bar in closed)
    ):
        return None
    return closed


def open_quote_usdt(config: AppConfig, signal: PatternSignal) -> Decimal:
    """普通结构用基础金额；强结构走势乘配置倍数。"""
    if signal.strong_structure:
        return config.buy_quote_usdt * config.strong_structure_quote_multiple
    return config.buy_quote_usdt


def _protective_distance_ok(
    buy_price: Decimal,
    protective: Decimal,
    side: PatternSide,
    min_pct: float,
    max_pct: float = 0.0,
) -> bool:
    """保护价相对进场距离需落在 [min_pct, max_pct] 内；0 表示不检查该边界。"""
    if (min_pct <= 0 and max_pct <= 0) or buy_price <= 0:
        return True
    if side == PatternSide.LONG and protective >= buy_price:
        return False
    if side == PatternSide.SHORT and protective <= buy_price:
        return False
    dist_pct = abs(buy_price - protective) / buy_price * Decimal("100")
    if min_pct > 0 and dist_pct < Decimal(str(min_pct)):
        return False
    if max_pct > 0 and dist_pct > Decimal(str(max_pct)):
        return False
    return True


def process_symbol_candles(
    conn,
    config: AppConfig,
    candles: list[ClosedCandle],
    *,
    now: datetime | None = None,
    live: LiveExecutor | None = None,
    notifier: Notifier | None = None,
    htf_candles: list[ClosedCandle] | None = None,
    balance_guard: InsufficientBalanceGuard | None = None,
    mark_candles: list[ClosedCandle] | None = None,
    allow_entries: bool = True,
    recovered_edges: dict[int, Decimal] | None = None,
) -> list[int]:
    """处理单符号 K 线；返回新插入的 buy id 列表。"""
    paper_mtf = bool(config.rules.structure_interval and not config.live_trading and live is None)
    closed = require_closed_contiguous(
        candles,
        now=now,
        interval=_interval_delta(config.rules.interval),
    )
    if closed is None:
        logger.info("fail-closed: missing bars or no closed candles")
        if paper_mtf and mark_candles:
            # 15m 失败不妨碍已挂保护价；仅缺少必须重算的那根收盘时暂停回放。
            symbol = mark_candles[0].symbol
            for buy in journal_store.list_open_buys(conn, symbol):
                _manage_paper_protection(
                    conn, buy, config, drop_forming_candles(candles, now=now),
                    htf_candles or [], mark_candles, now=now or datetime.now(timezone.utc),
                    recovered_edge=(recovered_edges or {}).get(buy.id),
                )
        return []

    htf_closed: list[ClosedCandle] | None = None
    if htf_candles is not None and config.rules.filter_interval:
        htf_closed = require_closed_contiguous(
            htf_candles,
            now=now,
            interval=_interval_delta(config.rules.filter_interval),
        )

    # 执行和盈亏管理保留近期收盘 K 线；小时结构单独校验。
    signal_candles = _buy_window(closed, config)
    symbol = closed[-1].symbol
    protection_candles = None
    if config.rules.structure_interval and not paper_mtf:
        # 实盘保留原来的结构保护价更新逻辑。
        last_entry_bar = closed[-1]
        hour_start = last_entry_bar.open_time.replace(minute=0, second=0, microsecond=0)
        if last_entry_bar.open_time.minute == 45:
            hour_start += timedelta(hours=1)
        protection_candles = _closed_hourly_at(htf_candles, hour_start, symbol=symbol)
        if protection_candles and protection_candles[-1].close_time > last_entry_bar.close_time:
            protection_candles = None
    open_sides: set[str] = set()
    for open_buy in journal_store.list_open_buys(conn, symbol):
        sold = (
            _manage_paper_protection(
                conn, open_buy, config, closed, htf_candles or [], mark_candles or [],
                now=now or datetime.now(timezone.utc),
                recovered_edge=(recovered_edges or {}).get(open_buy.id),
            )
            if paper_mtf else _maybe_sell(
                conn, open_buy, signal_candles, config, live=live, notifier=notifier,
                protection_candles=protection_candles,
            )
        )
        if sold:
            continue
        _save_metrics(conn, open_buy, closed, now)
        open_sides.add(open_buy.side)

    if not allow_entries:
        return []
    inserted_ids: list[int] = []
    signals = detect_signals(
        signal_candles,
        config,
        htf_candles=htf_candles if config.rules.structure_interval else htf_closed,
    )
    if signals:
        logger.info(
            "signal %s: %s",
            symbol,
            ", ".join(f"{s.pattern_tag.value}/{s.side.value}" for s in signals),
        )
    for signal in signals:
        if paper_mtf and journal_store.has_paper_exit_since(conn, signal):
            continue
        if signal.side.value in open_sides:
            logger.info(
                "skip %s %s: open simulated buy exists",
                signal.symbol,
                signal.side.value,
            )
            continue
        if config.max_open_per_side > 0:
            open_count = journal_store.count_open_buys_by_side(
                conn, signal.side.value
            )
            if open_count >= config.max_open_per_side:
                logger.info(
                    "skip %s %s: max_open_per_side=%s reached",
                    signal.symbol,
                    signal.side.value,
                    config.max_open_per_side,
                )
                continue
        initial_protection = advance_protective_price(
            current=None,
            candidate=signal.protective_price,
            buy_price=signal.buy_price,
            side=signal.side,
        )
        if initial_protection is None:
            logger.info("skip %s: no valid initial protective price", signal.symbol)
            continue
        if not _protective_distance_ok(
            signal.buy_price,
            initial_protection,
            signal.side,
            config.rules.min_protective_distance_pct,
            config.rules.max_protective_distance_pct,
        ):
            logger.info(
                "skip %s: protective distance outside [%.2f%%, %.2f%%]",
                signal.symbol,
                config.rules.min_protective_distance_pct,
                config.rules.max_protective_distance_pct,
            )
            continue
        quote = open_quote_usdt(config, signal)
        if signal.strong_structure:
            logger.info(
                "strong structure %s %s quote=%s",
                signal.symbol,
                signal.side.value,
                quote,
            )
        if live is not None:
            if balance_guard is not None and balance_guard.is_blocked():
                logger.info("skip %s: insufficient-balance cooldown active", signal.symbol)
                continue
            try:
                opened = live.open_with_stop(
                    conn,
                    signal,
                    protective_price=initial_protection,
                    quote_usdt=quote,
                )
            except InsufficientMarginError:
                first_failure = (
                    balance_guard.block() if balance_guard is not None else True
                )
                logger.warning(
                    "live open skipped %s: insufficient margin", signal.symbol
                )
                if first_failure:
                    _notify(
                        notifier,
                        "live open paused for 10 minutes: insufficient USDT margin",
                    )
                break
            except Exception as exc:
                error_name = type(exc).__name__
                logger.error("live open failed %s: %s", signal.symbol, error_name)
                _notify(notifier, f"live open failed {signal.symbol}: {error_name}")
                continue
            if opened is None:
                _notify(
                    notifier,
                    f"live open skipped {signal.symbol}: local insert failed after entry",
                )
                continue
            _save_metrics(conn, opened.buy, closed, now)
            inserted_ids.append(opened.buy.id)
            open_sides.add(opened.buy.side)
            _notify(
                notifier,
                (
                    f"live opened {signal.symbol} {signal.side.value} "
                    f"price={opened.fill_price} qty={opened.quantity} "
                    f"stop={initial_protection}"
                ),
            )
            continue
        buy = journal_store.insert_simulated_buy(
            conn, signal, quote_usdt=quote, initial_protection=initial_protection,
            paper_checked_at=signal.signal_time if paper_mtf else None,
        )
        if buy is not None:
            _save_metrics(conn, buy, closed, now)
            inserted_ids.append(buy.id)
            open_sides.add(buy.side)
    return inserted_ids


def _buy_window(candles: list[ClosedCandle], config: AppConfig) -> list[ClosedCandle]:
    """保留结构重置搜索窗口，以及突破后的回踩确认棒。"""
    reset = getattr(config.rules, "structure_reset_lookback", config.rules.box.lookback * 3)
    size = max(
        reset,
        config.rules.box.lookback,
        config.rules.higher_high.lookback,
        120 if config.rules.structure_interval else 0,
    ) + config.rules.box.retest_max_bars + 1
    if len(candles) <= size:
        return candles
    return candles[-size:]


def _interval_delta(interval: str) -> timedelta:
    if interval == "1m":
        return timedelta(minutes=1)
    if interval == "5m":
        return timedelta(minutes=5)
    if interval == "15m":
        return timedelta(minutes=15)
    raise ValueError(f"unsupported interval: {interval}")


def _recover_box_edge(
    buy: SimulatedBuy, config: AppConfig, candles: list[ClosedCandle], hourly: list[ClosedCandle],
) -> Decimal | None:
    """精确重现原开仓才补齐原箱沿；不拿当前箱体冒充。"""
    if buy.pattern_tag not in (PatternTag.BOX_BREAKOUT, PatternTag.BOX_BREAKDOWN):
        return None
    at_entry = require_closed_contiguous(candles, now=buy.entry_time)
    if not at_entry or at_entry[-1].close_time != buy.entry_time:
        return None
    for signal in detect_signals(
        at_entry, replace(config, entries_after=None), htf_candles=hourly
    ):
        if (
            signal.pattern_tag.value == buy.pattern_tag
            and signal.side.value == buy.side
            and signal.buy_price == buy.buy_price
        ):
            return signal.box_reentry_price
    return None


def _manage_paper_protection(
    conn,
    buy: SimulatedBuy,
    config: AppConfig,
    candles: list[ClosedCandle],
    hourly: list[ClosedCandle],
    marks: list[ClosedCandle],
    *,
    now: datetime,
    recovered_edge: Decimal | None = None,
) -> bool:
    edge = buy.box_reentry_price
    if edge is None:
        edge = recovered_edge or _recover_box_edge(buy, config, candles, hourly)
        if (
            edge is None and buy.paper_checked_at is None
            and buy.pattern_tag in (PatternTag.BOX_BREAKOUT, PatternTag.BOX_BREAKDOWN)
        ):
            logger.info("original box edge unavailable for paper buy %s; keep price stop", buy.id)

    start = buy.paper_checked_at if buy.paper_checked_at is not None else new_checkpoint(now)
    progress = evaluate_paper_protection(
        replace(buy, box_reentry_price=edge), config.rules,
        checked_at=start, now=now, mark_candles=marks, entry_candles=candles,
        hourly_candles=hourly,
    )
    if progress.exit is not None:
        exit = progress.exit
        sold = journal_store.close_paper_buy(
            conn, buy, checked_at=progress.checked_at,
            protective_price=progress.protective_price, box_reentry_price=edge,
            sell_price=exit.price, sell_time=exit.time,
        )
        if sold:
            logger.info("paper sell %s %s at %s: %s", buy.symbol, buy.side, exit.price, exit.reason)
        return sold
    if progress.checked_at != buy.paper_checked_at or edge != buy.box_reentry_price:
        journal_store.save_paper_protection(
            conn, buy, checked_at=progress.checked_at,
            protective_price=progress.protective_price, box_reentry_price=edge,
        )
    return False


def _maybe_sell(
    conn,
    buy: SimulatedBuy,
    candles: list[ClosedCandle],
    config: AppConfig,
    *,
    live: LiveExecutor | None = None,
    notifier: Notifier | None = None,
    protection_candles: list[ClosedCandle] | None = None,
) -> bool:
    """更新保护价；实盘以交易所仓位为准，模拟以收盘跌破保护价为准。"""
    latest = candles[-1]
    side = PatternSide(buy.side)
    entry = buy.entry_time if buy.entry_time.tzinfo else buy.entry_time.replace(tzinfo=timezone.utc)
    close_time = (
        latest.close_time
        if latest.close_time.tzinfo
        else latest.close_time.replace(tzinfo=timezone.utc)
    )

    if live is not None:
        try:
            if live.position_flat(buy):
                if buy.stop_order_id:
                    live.client.cancel_order(symbol=buy.symbol, order_id=buy.stop_order_id)
                journal_store.close_simulated_buy(conn, buy.id, sell_price=latest.close,
                                                  sell_time=close_time)
                _notify(
                    notifier,
                    (
                        f"live position closed {buy.symbol} {buy.side} "
                        f"detected_price={latest.close}"
                    ),
                )
                return True
            live.ensure_stop(conn, buy)
            buy = journal_store.get_buy_by_id(conn, buy.id) or buy
        except Exception as exc:
            logger.error("live position/stop check failed %s: %s", buy.symbol, type(exc).__name__)
            _notify(notifier, f"live position/stop check failed {buy.symbol}: {type(exc).__name__}")
            return False

    # 开仓这根只保留入场时的结构极值，避免同一根上被更近的锚点改掉。
    if close_time <= entry:
        return False

    structure = protection_candles if config.rules.structure_interval else candles
    candidate = None
    if structure and (not config.rules.structure_interval or structure[-1].close_time > entry):
        candidate = resolve_protective_price(
            structure, config.rules, buy.pattern_tag, buy.side
        )
    level = advance_protective_price(
        current=buy.protective_price,
        candidate=candidate,
        buy_price=buy.buy_price,
        side=side,
    )
    # 收盘浮盈满 3% 起分档锁利；更紧的保护价仍来自新结构极值。
    favorable = favorable_close(candles, entry_time=entry, side=side)
    profit_candidate = (
        profit_step_protective_price(
            buy_price=buy.buy_price,
            latest_price=favorable,
            side=side,
        )
        if favorable is not None
        else None
    )
    level = advance_protective_price(
        current=level,
        candidate=profit_candidate,
        buy_price=buy.buy_price,
        side=side,
    )

    if live is not None:
        if level is not None and level != buy.protective_price:
            try:
                live.sync_stop(conn, buy, level)
                buy = journal_store.get_buy_by_id(conn, buy.id) or buy
            except Exception as exc:
                error_name = type(exc).__name__
                logger.error("live stop sync failed %s: %s", buy.symbol, error_name)
                _notify(
                    notifier,
                    f"live stop sync failed {buy.symbol}: {error_name}",
                )
        return False

    if level is not None and level != buy.protective_price:
        journal_store.update_protective_price(conn, buy.id, level)
    crossed = (
        latest.close < level
        if side == PatternSide.LONG
        else latest.close > level
    ) if level is not None else False
    if level is None or close_time <= entry or not crossed:
        return False
    journal_store.close_simulated_buy(
        conn,
        buy.id,
        sell_price=latest.close,
        sell_time=close_time,
    )
    logger.info("sell %s at %s beyond protective %s", buy.symbol, latest.close, level)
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
    live: LiveExecutor | None = None,
    notifier: Notifier | None = None,
    hot_cache: HotUniverseCache | None = None,
    balance_guard: InsufficientBalanceGuard | None = None,
) -> int:
    """执行一轮检测；返回新插入笔数。"""
    conn = journal_store.connect(config.database_url)
    try:
        journal_store.init_db(conn)
        return _run_once_connected(
            conn,
            config,
            fixtures_dir=fixtures_dir,
            client=client,
            live=live,
            notifier=notifier,
            hot_cache=hot_cache,
            balance_guard=balance_guard or InsufficientBalanceGuard(),
        )
    finally:
        conn.close()


def _run_once_connected(
    conn,
    config: AppConfig,
    *,
    fixtures_dir: Path | None = None,
    client: BinanceUMPublicClient | None = None,
    live: LiveExecutor | None = None,
    notifier: Notifier | None = None,
    hot_cache: HotUniverseCache | None = None,
    balance_guard: InsufficientBalanceGuard | None = None,
) -> int:
    total = 0
    executor = live
    alerts = notifier if notifier is not None else _build_notifier(config)
    if executor is None and config.live_trading:
        from paper_observer.market.trading_client import BinanceUMTradingClient

        executor = LiveExecutor(
            BinanceUMTradingClient(
                api_key=config.api_key,
                api_secret=config.api_secret,
            ),
            config,
        )
        logger.warning("live_trading enabled on mainnet: real orders will be sent")
    if executor is not None and not executor.reconcile_before_scan(conn):
        logger.error("skip live scan: exchange/local reconciliation failed")
        return 0

    if fixtures_dir is not None:
        for path in sorted(Path(fixtures_dir).glob("*.json")):
            if config.rules.structure_interval and path.name.endswith((".1h.json", ".mark-1m.json")):
                continue
            candles = load_fixture_candles(path)
            if not candles:
                continue
            # 用最后一根 close_time 作为“现在”，保证样本全部视为已收盘
            now = max(c.close_time for c in candles)
            hourly_path = path.with_suffix(".1h.json")
            hourly = (
                load_fixture_candles(hourly_path)
                if config.rules.structure_interval and hourly_path.is_file()
                else None
            )
            marks_path = path.with_suffix(".mark-1m.json")
            marks = (
                load_fixture_candles(marks_path)
                if config.rules.structure_interval and marks_path.is_file()
                else None
            )
            if marks:
                now = max(now, max(mark.close_time for mark in marks))
            total += len(
                process_symbol_candles(
                    conn,
                    config,
                    candles,
                    now=now,
                    live=executor,
                    notifier=alerts,
                    htf_candles=hourly,
                    balance_guard=balance_guard,
                    mark_candles=marks,
                )
            )
        return total

    um = client or BinanceUMPublicClient()
    hot: list[str] = []
    if config.hot_symbols_top > 0:
        cache = hot_cache if hot_cache is not None else HotUniverseCache()
        hot = cache.refresh_if_due(
            um,
            top_n=config.hot_symbols_top,
            refresh_seconds=config.hot_symbols_refresh_seconds,
        )
    symbols = merge_scan_symbols(config.symbols, hot)
    journal_store.upsert_scan_universe(
        conn,
        manual_symbols=config.symbols,
        hot_symbols=hot,
        scan_symbols=symbols,
    )
    if not symbols and not (config.rules.structure_interval and executor is None):
        logger.info("skip scan: no manual symbols and hot universe empty")
        return total
    logger.info(
        "scanning %s USDT-M perpetuals (manual=%s hot=%s) concurrency %s",
        len(symbols),
        len(config.symbols),
        len(hot),
        config.fetch_concurrency,
    )
    if config.rules.structure_interval:
        logger.info("structure=%s entry=%s", config.rules.structure_interval, config.rules.interval)
    total += _scan_symbols(
        conn,
        config,
        um,
        symbols,
        live=executor,
        notifier=alerts,
        balance_guard=balance_guard,
    )
    if config.rules.structure_interval:
        logger.info("dual-timeframe scan complete: inserted=%s", total)
    return total


@dataclass(frozen=True)
class _SymbolBars:
    candles: list[ClosedCandle]
    hourly: list[ClosedCandle] | None
    marks: list[ClosedCandle]
    recovered_edges: dict[int, Decimal]
    catching_up: bool


def _scan_symbols(
    conn,
    config: AppConfig,
    um: BinanceUMPublicClient,
    symbols: list[str],
    *,
    live: LiveExecutor | None = None,
    notifier: Notifier | None = None,
    balance_guard: InsufficientBalanceGuard | None = None,
) -> int:
    """并发拉取 K 线，回到当前线程后再写数据库。"""
    interval = config.rules.interval
    filter_interval = config.rules.structure_interval or config.rules.filter_interval
    need_htf = bool(filter_interval and filter_interval != interval)
    paper_mtf = bool(config.rules.structure_interval and not config.live_trading and live is None)
    scanned_at = datetime.now(timezone.utc)
    mark_starts: dict[str, datetime] = {}
    legacy_boxes: dict[str, list[SimulatedBuy]] = {}
    if paper_mtf:
        for buy in journal_store.list_open_buys(conn):
            start = (buy.paper_checked_at or new_checkpoint(scanned_at)) + MS
            mark_starts[buy.symbol] = min(mark_starts.get(buy.symbol, start), start)
            if buy.box_reentry_price is None and buy.pattern_tag in (
                PatternTag.BOX_BREAKOUT, PatternTag.BOX_BREAKDOWN
            ):
                legacy_boxes.setdefault(buy.symbol, []).append(buy)
    entry_symbols = set(symbols)
    managed_symbols = merge_scan_symbols(symbols, list(mark_starts))
    workers = max(1, min(config.fetch_concurrency, len(managed_symbols)))
    results: dict[str, _SymbolBars] = {}
    errors: dict[str, Exception] = {}

    def fetch(symbol: str) -> _SymbolBars:
        mark_start = mark_starts.get(symbol)
        pending_minutes = max(0, (scanned_at - mark_start) // MINUTE) if mark_start else 0
        batch = min(pending_minutes, 1500)
        end = mark_start + batch * MINUTE - MS if mark_start and batch else None
        catching_up = pending_minutes > batch
        # 长时间停机时按同一历史批次取 15m/1h，避免标记价与最新 K 线互不重叠。
        end_arg = {"end_time_ms": int(end.timestamp() * 1000)} if catching_up and end else {}
        limit = max(
            200,
            getattr(config.rules, "structure_reset_lookback", config.rules.box.lookback * 3)
            + config.rules.box.retest_max_bars
            + 1,
            batch // 15 + 2,
        )
        try:
            candles = um.fetch_klines(symbol, interval=interval, limit=min(limit, 1500), **end_arg)
        except Exception as exc:
            if mark_start is None:
                raise
            candles = []
            logger.warning("entry candles unavailable for %s: %s", symbol, type(exc).__name__)
        htf: list[ClosedCandle] | None = None
        if need_htf:
            htf_scaled = htf_rules_for(config.rules)
            htf_limit = 200
            if htf_scaled is not None:
                htf_limit = max(
                    200,
                    htf_scaled.structure_reset_lookback
                    + htf_scaled.box.retest_max_bars
                    + 1,
                )
            if config.rules.structure_interval:
                htf_limit = max(
                    htf_limit, config.rules.structure_reset_lookback,
                    config.rules.higher_high.lookback,
                    batch // 60 + config.rules.structure_reset_lookback + 2,
                )
            try:
                htf = um.fetch_klines(
                    symbol, interval=filter_interval, limit=min(htf_limit, 1500), **end_arg
                )
            except Exception as exc:
                if not config.rules.structure_interval:
                    raise
                logger.warning("hourly structure unavailable for %s: %s", symbol, type(exc).__name__)
        marks: list[ClosedCandle] = []
        if mark_start is not None and end is not None:
            try:
                marks = um.fetch_mark_klines(
                    symbol, start_time_ms=int(mark_start.timestamp() * 1000),
                    end_time_ms=int(end.timestamp() * 1000), limit=batch,
                )
            except Exception as exc:
                logger.warning("mark prices unavailable for %s: %s", symbol, type(exc).__name__)
        recovered: dict[int, Decimal] = {}
        for buy in legacy_boxes.get(symbol, []):
            if candles and htf and candles[0].close_time <= buy.entry_time and (
                htf[0].open_time + timedelta(hours=config.rules.structure_reset_lookback)
                <= buy.entry_time
            ):
                continue  # 正常扫描窗口本身已覆盖原始结构。
            try:
                at_entry = int(buy.entry_time.timestamp() * 1000)
                original_trades = um.fetch_klines(symbol, interval="15m", limit=3, end_time_ms=at_entry)
                original_hours = um.fetch_klines(
                    symbol, interval="1h", limit=config.rules.structure_reset_lookback + 2,
                    end_time_ms=at_entry,
                )
                edge = _recover_box_edge(buy, config, original_trades, original_hours)
                if edge is not None:
                    recovered[buy.id] = edge
            except Exception as exc:
                logger.info("original box replay unavailable for %s: %s", symbol, type(exc).__name__)
        return _SymbolBars(candles, htf, marks, recovered, catching_up)

    if workers == 1:
        for symbol in managed_symbols:
            try:
                results[symbol] = fetch(symbol)
            except Exception as exc:
                errors[symbol] = exc
            if config.request_delay_ms:
                time.sleep(config.request_delay_ms / 1000.0)
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="kline") as pool:
            futures = {pool.submit(fetch, symbol): symbol for symbol in managed_symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    results[symbol] = future.result()
                except Exception as exc:
                    errors[symbol] = exc

    total = 0
    for symbol in managed_symbols:
        if symbol in errors:
            # 单个合约失败关闭，不影响本轮其他合约和已有记录。
            logger.warning("market error for %s: %s", symbol, errors[symbol])
            continue
        try:
            bars = results[symbol]
            total += len(
                process_symbol_candles(
                    conn,
                    config,
                    bars.candles,
                    now=scanned_at if paper_mtf else None,
                    live=live,
                    notifier=notifier,
                    htf_candles=bars.hourly,
                    balance_guard=balance_guard,
                    mark_candles=bars.marks,
                    allow_entries=symbol in entry_symbols and not bars.catching_up,
                    recovered_edges=bars.recovered_edges,
                )
            )
        except Exception as exc:
            logger.warning("market error for %s: %s", symbol, exc)
            _notify(notifier, f"market error {symbol}: {exc}")
    return total


def schedule_loop(
    config: AppConfig,
    *,
    run_cycle: Callable[[AppConfig], int | None] | None = None,
    sleeper: Callable[[float], None] | None = None,
) -> None:
    """按配置间隔轮询。"""
    delay = sleeper if sleeper is not None else time.sleep
    if run_cycle is None:
        if config.rules.structure_interval:
            # 重启不补开启动前已收盘的信号；持仓管理照常执行。
            started_at = datetime.now(timezone.utc)
            config = replace(config, entries_after=started_at)
            logger.info("new entries require a close after %s", started_at.isoformat())
        hot_cache = HotUniverseCache()
        balance_guard = InsufficientBalanceGuard()

        def cycle(current: AppConfig) -> int:
            return run_once(
                current,
                hot_cache=hot_cache,
                balance_guard=balance_guard,
            )
    else:
        cycle = run_cycle
    while True:
        try:
            cycle(config)
        except Exception as exc:
            # 不记录异常文本，避免 requests 把带签名 URL 写入日志。
            logger.error("schedule cycle failed: %s", type(exc).__name__)
        delay(config.poll_interval_seconds)
