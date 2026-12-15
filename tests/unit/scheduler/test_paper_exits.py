from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from paper_observer.journal import store
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from paper_observer.scheduler.runner import _scan_symbols, detect_signals, process_symbol_candles
from tests.helpers import make_candle
from tests.unit.patterns.test_hourly_entries import _entry_series, _hourly_box, hourly_config

UTC = timezone.utc
MINUTE = timedelta(minutes=1)
MS = timedelta(milliseconds=1)
START = datetime(2026, 12, 14, tzinfo=UTC)
SYMBOL = "BTCUSDT"


def _bar(start, minutes, *, price="100", high=None, low=None, close=None):
    candle = make_candle(
        SYMBOL, start, open_=price, high=high or price,
        low=low or price, close=close or price, volume="1000",
    )
    return replace(candle, close_time=start + timedelta(minutes=minutes) - MS)


def _opened(conn, side, *, box_edge=None, stop=None):
    tag = PatternTag.BOX_BREAKOUT if side == PatternSide.LONG else PatternTag.BOX_BREAKDOWN
    entry = START - MS
    buy = store.insert_simulated_buy(
        conn,
        PatternSignal(
            SYMBOL, tag, Decimal("100"), None, entry, "v3", side=side,
            box_reentry_price=Decimal(box_edge) if box_edge else None,
        ),
        initial_protection=Decimal(stop or ("95" if side == PatternSide.LONG else "105")),
        paper_checked_at=entry,
    )
    assert buy is not None
    return buy


@pytest.mark.parametrize(
    "side,wick,expected",
    [
        (PatternSide.LONG, {"low": "95"}, "95"),
        (PatternSide.SHORT, {"high": "105"}, "105"),
        (PatternSide.LONG, {"price": "94", "high": "95"}, "94"),
    ],
)
def test_mark_touch_closes_before_next_15m_close(hourly_config, side, wick, expected):
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, side)
        process_symbol_candles(
            conn, hourly_config, [_bar(START - 15 * MINUTE, 15)], now=START + MINUTE,
            mark_candles=[_bar(START, 1, **wick)],
        )
        closed = store.get_buy_by_id(conn, buy.id)
        assert closed.status == "closed"
        assert closed.sell_time == START + timedelta(seconds=59)
        assert closed.sell_price == Decimal(expected)


@pytest.mark.parametrize(
    "side,edge,move",
    [
        (PatternSide.LONG, "99", {"low": "98", "close": "98"}),
        (PatternSide.SHORT, "101", {"high": "102", "close": "102"}),
    ],
)
def test_box_failure_waits_for_hour_close_and_persists_price(hourly_config, side, edge, move):
    entries = [_bar(START - 15 * MINUTE, 15)] + [
        _bar(START + i * 15 * MINUTE, 15, **move) for i in range(4)
    ]
    marks = [_bar(START + i * MINUTE, 1, **move) for i in range(60)]
    hour = _bar(START, 60, **move)
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, side, box_edge=edge)
        assert buy.box_reentry_price == Decimal(edge)
        process_symbol_candles(
            conn, hourly_config, entries, htf_candles=[hour],
            now=START + 59 * MINUTE, mark_candles=marks,
        )
        assert store.get_buy_by_id(conn, buy.id).status == "open"
        process_symbol_candles(
            conn, hourly_config, entries, htf_candles=[hour],
            now=START + 60 * MINUTE, mark_candles=marks,
        )
        closed = store.get_buy_by_id(conn, buy.id)
        assert closed.status == "closed"
        assert closed.sell_price == hour.close
        assert closed.sell_time == START + timedelta(minutes=59, seconds=59)


def test_same_minute_wick_cannot_hit_profit_stop_not_active_until_close(hourly_config):
    entries = [_bar(START - 15 * MINUTE, 15), _bar(START, 15, high="106", close="106")]
    marks = [_bar(START + i * MINUTE, 1) for i in range(14)]
    marks += [_bar(START + 14 * MINUTE, 1, high="106", low="99", close="106")]
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, PatternSide.LONG)
        process_symbol_candles(
            conn, hourly_config, entries, now=START + 15 * MINUTE, mark_candles=marks,
        )
        open_buy = store.get_buy_by_id(conn, buy.id)
        assert open_buy.status == "open"
        assert open_buy.protective_price == Decimal("102")
        # If a minute is missing, don't skip it and advance the stop state.
        hit = _bar(START + 16 * MINUTE, 1, price="106", low="102")
        process_symbol_candles(
            conn, hourly_config, entries, now=START + 17 * MINUTE, mark_candles=[hit],
        )
        assert store.get_buy_by_id(conn, buy.id).paper_checked_at == START + 15 * MINUTE - MS
        process_symbol_candles(
            conn, hourly_config, entries, now=START + 17 * MINUTE,
            mark_candles=[_bar(START + 15 * MINUTE, 1, price="106"), hit],
        )
        closed = store.get_buy_by_id(conn, buy.id)
        assert closed.status == "closed"
        assert closed.sell_price == Decimal("102")


@pytest.mark.parametrize("price_feed_fails", [False, True])
def test_scanner_manages_mark_stop_for_symbol_that_left_scan_pool(
    hourly_config, monkeypatch, price_feed_fails,
):
    import paper_observer.scheduler.runner as runner

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return START + MINUTE

    class Client:
        def fetch_klines(self, symbol, *, interval, limit):
            assert symbol == SYMBOL
            if interval == "15m" and price_feed_fails:
                raise TimeoutError
            return [_bar(START - 15 * MINUTE, 15)] if interval == "15m" else []

        def fetch_mark_klines(self, symbol, *, start_time_ms, end_time_ms, limit):
            assert symbol == SYMBOL
            assert start_time_ms == int(START.timestamp() * 1000)
            return [_bar(START, 1, low="94")]

    monkeypatch.setattr(runner, "datetime", Clock)
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, PatternSide.LONG)
        assert _scan_symbols(conn, hourly_config, Client(), []) == 0
        assert store.get_buy_by_id(conn, buy.id).status == "closed"


def test_legacy_box_recovers_the_original_edge_without_backdating_an_exit(hourly_config):
    hourly = _hourly_box()
    start = hourly[-1].close_time + MS
    entries = _entry_series(start)[:3]
    signal, = detect_signals(entries, hourly_config, htf_candles=hourly)
    with store.connect(hourly_config.database_url) as conn:
        buy = store.insert_simulated_buy(conn, signal, initial_protection=signal.protective_price)
        assert buy.paper_checked_at is None
        assert buy.box_reentry_price is None
        process_symbol_candles(
            conn, hourly_config, entries, htf_candles=hourly, now=start + 40 * MINUTE,
            mark_candles=[_bar(start + 35 * MINUTE, 1, low="90")],
        )
        current = store.get_buy_by_id(conn, buy.id)
        assert current.status == "open"
        assert current.box_reentry_price == signal.box_reentry_price
        assert current.paper_checked_at == start + 40 * MINUTE - MS


def test_old_postgres_schema_upgrade_preserves_paper_positions(hourly_config):
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, PatternSide.LONG)
        conn.execute("ALTER TABLE simulated_buys DROP box_reentry_price, DROP paper_checked_at")
        store.init_db(conn)
        store.init_db(conn)
        current = store.get_buy_by_id(conn, buy.id)
        assert current.status == "open"
        assert current.protective_price == Decimal("95")
        assert current.paper_checked_at is None


def test_exit_does_not_repeat_the_same_entry_signal(hourly_config):
    hourly = _hourly_box()
    start = hourly[-1].close_time + MS
    entries = _entry_series(start)[:3]
    with store.connect(hourly_config.database_url) as conn:
        buy_id, = process_symbol_candles(
            conn, hourly_config, entries, htf_candles=hourly, now=start + 30 * MINUTE,
        )
        buy = store.get_buy_by_id(conn, buy_id)
        assert buy.box_reentry_price == Decimal("101.20")
        marks = [_bar(start + 30 * MINUTE, 1, low="98")]
        for _ in range(2):
            assert process_symbol_candles(
                conn, hourly_config, entries, htf_candles=hourly,
                now=start + 31 * MINUTE, mark_candles=marks,
            ) == []
        assert store.get_buy_by_id(conn, buy_id).status == "closed"
        assert len(store.list_buys(conn)) == 1


def test_replay_closes_with_stop_ratchet_in_same_batch(hourly_config):
    entries = [_bar(START - 15 * MINUTE, 15), _bar(START, 15, high="106", close="106")]
    marks = [_bar(START + i * MINUTE, 1, high="106", close="106") for i in range(15)]
    marks += [_bar(START + 15 * MINUTE, 1, price="106", low="102")]
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, PatternSide.LONG)
        process_symbol_candles(
            conn, hourly_config, entries, now=START + 16 * MINUTE, mark_candles=marks,
        )
        closed = store.get_buy_by_id(conn, buy.id)
        assert closed.status == "closed"
        assert closed.sell_price == closed.protective_price == Decimal("102")
        short = PatternSignal(
            SYMBOL, PatternTag.BOX_BREAKDOWN, Decimal("102"), None,
            entries[-1].close_time, "v3", side=PatternSide.SHORT,
        )
        assert not store.has_paper_exit_since(conn, short)


def test_long_outage_fetches_trade_candles_in_historical_mark_window(hourly_config, monkeypatch):
    import paper_observer.scheduler.runner as runner

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return START + timedelta(days=20)

    class Client:
        def fetch_klines(self, symbol, *, interval, limit, end_time_ms):
            assert end_time_ms == int((START + 1500 * MINUTE - MS).timestamp() * 1000)
            return [_bar(START, 15)] if interval == "15m" else []

        def fetch_mark_klines(self, symbol, *, start_time_ms, end_time_ms, limit):
            assert start_time_ms == int(START.timestamp() * 1000)
            assert limit == 1500
            return [_bar(START + i * MINUTE, 1) for i in range(15)]

    monkeypatch.setattr(runner, "datetime", Clock)
    with store.connect(hourly_config.database_url) as conn:
        buy = _opened(conn, PatternSide.LONG, box_edge="98")
        assert _scan_symbols(conn, hourly_config, Client(), [SYMBOL]) == 0
        assert store.get_buy_by_id(conn, buy.id).paper_checked_at == START + 15 * MINUTE - MS
