"""PostgreSQL 交易日志存储。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from paper_observer.journal.models import SimulatedBuy
from paper_observer.patterns.types import PatternSignal

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


DbConnection = Connection[dict[str, Any]]


def connect(database_url: str) -> DbConnection:
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("database URL must use PostgreSQL")
    # 每条 store 操作本身都是单条原子 SQL。autocommit 可避免读取后遗留
    # idle transaction，也保证某条语句失败后连接仍可用于实盘补偿流程。
    return psycopg.connect(database_url, row_factory=dict_row, autocommit=True)


def init_db(conn: DbConnection) -> None:
    """初始化 PostgreSQL schema，并补齐旧 PostgreSQL 表的可选字段。"""
    schema = _SCHEMA_PATH.read_text(encoding="utf-8")
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(648311, hashtext(current_schema()))")
        for statement in schema.split(";"):
            sql = statement.strip()
            if sql:
                conn.execute(sql)
        columns = conn.execute(
            """
            SELECT COUNT(*) AS n FROM pg_attribute
            WHERE attrelid = 'simulated_buys'::regclass AND NOT attisdropped
              AND attname IN ('box_reentry_price', 'paper_checked_at')
            """
        ).fetchone()
        if columns["n"] != 2:
            conn.execute(
                """
                ALTER TABLE simulated_buys
                  ADD COLUMN IF NOT EXISTS box_reentry_price NUMERIC,
                  ADD COLUMN IF NOT EXISTS paper_checked_at TIMESTAMPTZ
                """
            )


def update_live_orders(
    conn: DbConnection,
    buy_id: int,
    *,
    entry_order_id: str | None,
    stop_order_id: str | None,
    position_qty: Decimal | None,
) -> None:
    conn.execute(
        """
        UPDATE simulated_buys
        SET entry_order_id = %s, stop_order_id = %s, position_qty = %s
        WHERE id = %s AND status = 'open'
        """,
        (
            entry_order_id,
            stop_order_id,
            str(position_qty) if position_qty is not None else None,
            buy_id,
        ),
    )
    conn.commit()


def update_live_stop(
    conn: DbConnection,
    buy_id: int,
    *,
    protective_price: Decimal,
    stop_order_id: str,
) -> None:
    """原子保存新保护价和对应 Algo ID，避免二者状态错位。"""
    conn.execute(
        """
        UPDATE simulated_buys
        SET protective_price = %s, stop_order_id = %s
        WHERE id = %s AND status = 'open'
        """,
        (str(protective_price), stop_order_id, buy_id),
    )
    conn.commit()


def enqueue_algo_cleanup(
    conn: DbConnection,
    *,
    symbol: str,
    algo_id: str | None = None,
    client_algo_id: str | None = None,
) -> None:
    """持久化待确认/待撤销条件单，后续轮询继续清理。"""
    if not algo_id and not client_algo_id:
        raise ValueError("algo cleanup id is required")
    conn.execute(
        """
        INSERT INTO pending_algo_cleanup (
          symbol, algo_id, client_algo_id, created_at
        ) VALUES (%s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (
            symbol,
            algo_id,
            client_algo_id,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()


def list_pending_algo_cleanups(conn: DbConnection) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT * FROM pending_algo_cleanup ORDER BY id ASC"
    ).fetchall()


def delete_pending_algo_cleanup(conn: DbConnection, cleanup_id: int) -> None:
    conn.execute("DELETE FROM pending_algo_cleanup WHERE id = %s", (cleanup_id,))
    conn.commit()


def enqueue_entry_reconciliation(
    conn: DbConnection,
    *,
    symbol: str,
    side: str,
    client_order_id: str,
) -> None:
    conn.execute(
        """
        INSERT INTO pending_entry_reconciliation (
          symbol, side, client_order_id, created_at
        ) VALUES (%s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (
            symbol,
            side,
            client_order_id,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()


def list_pending_entry_reconciliations(
    conn: DbConnection,
) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT * FROM pending_entry_reconciliation ORDER BY id ASC"
    ).fetchall()


def delete_pending_entry_reconciliation(
    conn: DbConnection, reconciliation_id: int
) -> None:
    conn.execute(
        "DELETE FROM pending_entry_reconciliation WHERE id = %s",
        (reconciliation_id,),
    )
    conn.commit()


def has_open_buy(
    conn: DbConnection,
    symbol: str,
    side: str | None = None,
) -> bool:
    if side is None:
        return bool(list_open_buys(conn, symbol))
    return get_open_buy(conn, symbol, side=side) is not None


def list_open_buys(conn: DbConnection, symbol: str | None = None) -> list[SimulatedBuy]:
    if symbol is None:
        rows = conn.execute(
            "SELECT * FROM simulated_buys WHERE status = 'open' ORDER BY id ASC"
        ).fetchall()
        return [_row_to_buy(row) for row in rows]
    rows = conn.execute(
        """
        SELECT * FROM simulated_buys
        WHERE symbol = %s AND status = 'open'
        ORDER BY id ASC
        """,
        (symbol,),
    ).fetchall()
    return [_row_to_buy(row) for row in rows]


def count_open_buys_by_side(conn: DbConnection, side: str) -> int:
    """全库同向未平仓笔数（跨合约）。"""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM simulated_buys
        WHERE status = 'open' AND side = %s
        """,
        (side,),
    ).fetchone()
    return int(row["n"] if row is not None else 0)


def get_open_buy(
    conn: DbConnection,
    symbol: str,
    side: str | None = None,
) -> SimulatedBuy | None:
    if side is None:
        opens = list_open_buys(conn, symbol)
        return opens[0] if opens else None
    row = conn.execute(
        """
        SELECT * FROM simulated_buys
        WHERE symbol = %s AND side = %s AND status = 'open'
        LIMIT 1
        """,
        (symbol, side),
    ).fetchone()
    if row is None:
        return None
    return _row_to_buy(row)


def insert_simulated_buy(
    conn: DbConnection,
    signal: PatternSignal,
    quote_usdt: Decimal | None = None,
    *,
    initial_protection: Decimal | None = None,
    paper_checked_at: datetime | None = None,
) -> SimulatedBuy | None:
    """插入模拟买入；同方向已有 open 时跳过。"""
    entry_time = signal.signal_time.astimezone(timezone.utc).isoformat()
    if has_open_buy(conn, signal.symbol, side=signal.side.value):
        return None
    if quote_usdt is not None and quote_usdt <= 0:
        raise ValueError("quote_usdt must be positive")

    now = datetime.now(timezone.utc).isoformat()
    projected = (
        str(signal.projected_price) if signal.projected_price is not None else None
    )
    cur = conn.execute(
        """
        INSERT INTO simulated_buys (
          symbol, pattern_tag, side, buy_price, projected_price,
          entry_time, rule_version, status, quote_usdt, created_at,
          protective_price, box_reentry_price, paper_checked_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'open', %s, %s, %s, %s, %s)
        ON CONFLICT (symbol, side) WHERE status = 'open' DO NOTHING
        RETURNING id
        """,
        (
            signal.symbol,
            signal.pattern_tag.value,
            signal.side.value,
            str(signal.buy_price),
            projected,
            entry_time,
            signal.rule_version,
            str(quote_usdt) if quote_usdt is not None else None,
            now,
            initial_protection,
            signal.box_reentry_price if paper_checked_at is not None else None,
            paper_checked_at,
        ),
    )
    row = cur.fetchone()
    conn.commit()
    return get_buy_by_id(conn, int(row["id"])) if row is not None else None


def update_protective_price(
    conn: DbConnection, buy_id: int, protective_price: Decimal
) -> None:
    """更新当前保护价，不改买入价和规则版本。"""
    conn.execute(
        "UPDATE simulated_buys SET protective_price = %s WHERE id = %s AND status = 'open'",
        (str(protective_price), buy_id),
    )
    conn.commit()


def save_paper_protection(
    conn: DbConnection,
    buy: SimulatedBuy,
    *,
    checked_at: datetime,
    protective_price: Decimal | None,
    box_reentry_price: Decimal | None,
) -> None:
    """保护价和标记价扫描位置一起提交，避免重启后用新价重判旧影线。"""
    conn.execute(
        """
        UPDATE simulated_buys
        SET protective_price = %s, paper_checked_at = %s,
            box_reentry_price = COALESCE(box_reentry_price, %s)
        WHERE id = %s AND status = 'open'
          AND paper_checked_at IS NOT DISTINCT FROM %s
        """,
        (protective_price, checked_at, box_reentry_price, buy.id, buy.paper_checked_at),
    )


def has_paper_exit_since(conn: DbConnection, signal: PatternSignal) -> bool:
    # 卖出时间在旧 schema 中保留到秒；同一收盘秒也算已处理。
    return conn.execute(
        """
        SELECT 1 FROM simulated_buys
        WHERE symbol = %s AND side = %s AND status = 'closed' AND sell_time >= %s
        LIMIT 1
        """,
        (signal.symbol, signal.side.value, signal.signal_time.replace(microsecond=0)),
    ).fetchone() is not None


def close_paper_buy(
    conn: DbConnection,
    buy: SimulatedBuy,
    *,
    checked_at: datetime,
    protective_price: Decimal | None,
    box_reentry_price: Decimal | None,
    sell_price: Decimal,
    sell_time: datetime,
) -> bool:
    """出场和本轮生效的保护价一起落账；旧扫描结果不能覆盖更新的进度。"""
    cur = conn.execute(
        """
        UPDATE simulated_buys
        SET status = 'closed', sell_price = %s, sell_time = %s,
            protective_price = %s, paper_checked_at = %s,
            box_reentry_price = COALESCE(box_reentry_price, %s)
        WHERE id = %s AND status = 'open'
          AND paper_checked_at IS NOT DISTINCT FROM %s
        """,
        (
            sell_price, sell_time.replace(microsecond=0), protective_price, checked_at,
            box_reentry_price, buy.id, buy.paper_checked_at,
        ),
    )
    return cur.rowcount == 1


def close_simulated_buy(
    conn: DbConnection,
    buy_id: int,
    *,
    sell_price: Decimal,
    sell_time: datetime,
) -> None:
    """收盘跌破保护价后记模拟卖出。买入价保持不变。"""
    moment = sell_time.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    conn.execute(
        """
        UPDATE simulated_buys
        SET status = 'closed', sell_price = %s, sell_time = %s
        WHERE id = %s AND status = 'open'
        """,
        (str(sell_price), moment, buy_id),
    )
    conn.commit()


def get_buy_by_id(conn: DbConnection, buy_id: int) -> SimulatedBuy | None:
    row = conn.execute(
        "SELECT * FROM simulated_buys WHERE id = %s",
        (buy_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_buy(row)


def upsert_buy_metrics(
    conn: DbConnection,
    buy_id: int,
    *,
    floating_change_pct: str,
    max_gain_pct: str,
    max_drawdown_pct: str,
    updated_at: str,
) -> None:
    """更新观察指标。只写派生表，不改模拟买入本身。"""
    conn.execute(
        """
        INSERT INTO buy_metrics (
          buy_id, floating_change_pct, max_gain_pct, max_drawdown_pct, updated_at
        ) VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT(buy_id) DO UPDATE SET
          floating_change_pct = excluded.floating_change_pct,
          max_gain_pct = excluded.max_gain_pct,
          max_drawdown_pct = excluded.max_drawdown_pct,
          updated_at = excluded.updated_at
        """,
        (buy_id, floating_change_pct, max_gain_pct, max_drawdown_pct, updated_at),
    )
    conn.commit()


def list_buy_metrics(conn: DbConnection) -> dict[int, dict[str, Any]]:
    rows = conn.execute("SELECT * FROM buy_metrics").fetchall()
    return {int(row["buy_id"]): row for row in rows}


def list_buys(conn: DbConnection) -> list[SimulatedBuy]:
    rows = conn.execute(
        "SELECT * FROM simulated_buys ORDER BY entry_time DESC, id DESC"
    ).fetchall()
    return [_row_to_buy(r) for r in rows]


def _optional_decimal(row: dict[str, Any], key: str) -> Decimal | None:
    if key not in row.keys() or row[key] is None:
        return None
    return Decimal(str(row[key]))


def _optional_time(row: dict[str, Any], key: str) -> datetime | None:
    if key not in row.keys() or row[key] is None:
        return None
    value = row[key]
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def _row_to_buy(row: dict[str, Any]) -> SimulatedBuy:
    projected = row["projected_price"]
    return SimulatedBuy(
        id=int(row["id"]),
        symbol=str(row["symbol"]),
        pattern_tag=str(row["pattern_tag"]),
        buy_price=Decimal(str(row["buy_price"])),
        projected_price=Decimal(str(projected)) if projected is not None else None,
        entry_time=_as_datetime(row["entry_time"]),
        rule_version=str(row["rule_version"]),
        status=str(row["status"]),
        created_at=_as_datetime(row["created_at"]),
        protective_price=_optional_decimal(row, "protective_price"),
        sell_price=_optional_decimal(row, "sell_price"),
        sell_time=_optional_time(row, "sell_time"),
        quote_usdt=_optional_decimal(row, "quote_usdt"),
        side=str(row["side"]) if "side" in row.keys() else "long",
        entry_order_id=(
            str(row["entry_order_id"])
            if "entry_order_id" in row.keys() and row["entry_order_id"] is not None
            else None
        ),
        stop_order_id=(
            str(row["stop_order_id"])
            if "stop_order_id" in row.keys() and row["stop_order_id"] is not None
            else None
        ),
        position_qty=_optional_decimal(row, "position_qty"),
        box_reentry_price=_optional_decimal(row, "box_reentry_price"),
        paper_checked_at=_optional_time(row, "paper_checked_at"),
    )


def upsert_scan_universe(
    conn: DbConnection,
    *,
    manual_symbols: list[str],
    hot_symbols: list[str],
    scan_symbols: list[str],
    refreshed_at: datetime | None = None,
) -> None:
    """写入当前扫描宇宙快照，供观察页展示。"""
    moment = refreshed_at or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    conn.execute(
        """
        INSERT INTO scan_universe (
          id, manual_symbols, hot_symbols, scan_symbols, refreshed_at
        ) VALUES (1, %s, %s, %s, %s)
        ON CONFLICT(id) DO UPDATE SET
          manual_symbols = excluded.manual_symbols,
          hot_symbols = excluded.hot_symbols,
          scan_symbols = excluded.scan_symbols,
          refreshed_at = excluded.refreshed_at
        """,
        (
            Jsonb(list(manual_symbols)),
            Jsonb(list(hot_symbols)),
            Jsonb(list(scan_symbols)),
            moment.astimezone(timezone.utc).isoformat(),
        ),
    )
    conn.commit()


def get_scan_universe(conn: DbConnection) -> dict[str, Any] | None:
    """读取扫描宇宙快照；尚无记录时返回 None。"""
    row = conn.execute(
        """
        SELECT manual_symbols, hot_symbols, scan_symbols, refreshed_at
        FROM scan_universe WHERE id = 1
        """
    ).fetchone()
    if row is None:
        return None
    return {
        "manual_symbols": _parse_symbol_list(row["manual_symbols"]),
        "hot_symbols": _parse_symbol_list(row["hot_symbols"]),
        "scan_symbols": _parse_symbol_list(row["scan_symbols"]),
        "refreshed_at": _as_datetime(row["refreshed_at"]),
    }


def _parse_symbol_list(raw: Any) -> list[str]:
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for item in data:
        if isinstance(item, str) and item.strip():
            out.append(item.strip().upper())
    return out


def _as_datetime(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
