"""SQLite 模拟买入存储：仅插入，历史不可改写。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from paper_observer.journal.models import SimulatedBuy
from paper_observer.patterns.types import PatternSignal

_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_PATH.read_text(encoding="utf-8"))
    _migrate_sell_columns(conn)
    _migrate_quote_amount(conn)
    _migrate_trade_direction(conn)
    _migrate_open_side_index(conn)
    _migrate_live_order_columns(conn)
    conn.commit()


def _migrate_sell_columns(conn: sqlite3.Connection) -> None:
    """旧库的 status 只能是 open，需要重建后才能记录卖出。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'simulated_buys'"
    ).fetchone()
    if row is None:
        return
    ddl = row[0] or ""
    columns = {item[1] for item in conn.execute("PRAGMA table_info(simulated_buys)")}
    if "protective_price" in columns and "IN ('open', 'closed')" in ddl:
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(
        """
        CREATE TABLE simulated_buys_v2 (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          symbol TEXT NOT NULL,
          pattern_tag TEXT NOT NULL CHECK (pattern_tag IN ('box_breakout', 'higher_high')),
          buy_price TEXT NOT NULL,
          projected_price TEXT,
          entry_time TEXT NOT NULL,
          rule_version TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
          protective_price TEXT,
          sell_price TEXT,
          sell_time TEXT,
          created_at TEXT NOT NULL
        );
        INSERT INTO simulated_buys_v2 (
          id, symbol, pattern_tag, buy_price, projected_price,
          entry_time, rule_version, status, created_at
        )
        SELECT
          id, symbol, pattern_tag, buy_price, projected_price,
          entry_time, rule_version, status, created_at
        FROM simulated_buys;
        DROP TABLE simulated_buys;
        ALTER TABLE simulated_buys_v2 RENAME TO simulated_buys;
        CREATE UNIQUE INDEX IF NOT EXISTS ux_simulated_buys_open_symbol
          ON simulated_buys(symbol)
          WHERE status = 'open';
        """
    )
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_quote_amount(conn: sqlite3.Connection) -> None:
    """给已有库补上每笔买入金额。旧记录保持为空。"""
    columns = {item[1] for item in conn.execute("PRAGMA table_info(simulated_buys)")}
    if "quote_usdt" in columns:
        return
    conn.execute("ALTER TABLE simulated_buys ADD COLUMN quote_usdt TEXT")


def _migrate_trade_direction(conn: sqlite3.Connection) -> None:
    """旧记录默认为做多，并扩展形态约束以支持做空。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'simulated_buys'"
    ).fetchone()
    if row is None:
        return
    ddl = row[0] or ""
    columns = {item[1] for item in conn.execute("PRAGMA table_info(simulated_buys)")}
    if "side" in columns and "box_breakdown" in ddl:
        return
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript(
        """
        CREATE TABLE simulated_buys_v3 (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          symbol TEXT NOT NULL,
          pattern_tag TEXT NOT NULL CHECK (
            pattern_tag IN ('box_breakout', 'box_breakdown', 'higher_high', 'lower_low')
          ),
          side TEXT NOT NULL DEFAULT 'long' CHECK (side IN ('long', 'short')),
          buy_price TEXT NOT NULL,
          projected_price TEXT,
          entry_time TEXT NOT NULL,
          rule_version TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
          protective_price TEXT,
          sell_price TEXT,
          sell_time TEXT,
          quote_usdt TEXT,
          created_at TEXT NOT NULL
        );
        INSERT INTO simulated_buys_v3 (
          id, symbol, pattern_tag, side, buy_price, projected_price,
          entry_time, rule_version, status, protective_price,
          sell_price, sell_time, quote_usdt, created_at
        )
        SELECT
          id, symbol, pattern_tag, 'long', buy_price, projected_price,
          entry_time, rule_version, status, protective_price,
          sell_price, sell_time, quote_usdt, created_at
        FROM simulated_buys;
        DROP TABLE simulated_buys;
        ALTER TABLE simulated_buys_v3 RENAME TO simulated_buys;
        CREATE UNIQUE INDEX IF NOT EXISTS ux_simulated_buys_open_symbol_side
          ON simulated_buys(symbol, side)
          WHERE status = 'open';
        """
    )
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_open_side_index(conn: sqlite3.Connection) -> None:
    """每个符号每个方向最多一笔未平仓，允许同时持有多空。"""
    indexes = {
        row[1]
        for row in conn.execute("PRAGMA index_list(simulated_buys)").fetchall()
    }
    if "ux_simulated_buys_open_symbol" in indexes:
        conn.execute("DROP INDEX IF EXISTS ux_simulated_buys_open_symbol")
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_simulated_buys_open_symbol_side
          ON simulated_buys(symbol, side)
          WHERE status = 'open'
        """
    )


def _migrate_live_order_columns(conn: sqlite3.Connection) -> None:
    """为实盘开仓/止损单号和持仓数量补列。"""
    columns = {item[1] for item in conn.execute("PRAGMA table_info(simulated_buys)")}
    if "entry_order_id" not in columns:
        conn.execute("ALTER TABLE simulated_buys ADD COLUMN entry_order_id TEXT")
    if "stop_order_id" not in columns:
        conn.execute("ALTER TABLE simulated_buys ADD COLUMN stop_order_id TEXT")
    if "position_qty" not in columns:
        conn.execute("ALTER TABLE simulated_buys ADD COLUMN position_qty TEXT")


def update_live_orders(
    conn: sqlite3.Connection,
    buy_id: int,
    *,
    entry_order_id: str | None,
    stop_order_id: str | None,
    position_qty: Decimal | None,
) -> None:
    conn.execute(
        """
        UPDATE simulated_buys
        SET entry_order_id = ?, stop_order_id = ?, position_qty = ?
        WHERE id = ? AND status = 'open'
        """,
        (
            entry_order_id,
            stop_order_id,
            str(position_qty) if position_qty is not None else None,
            buy_id,
        ),
    )
    conn.commit()


def has_open_buy(
    conn: sqlite3.Connection,
    symbol: str,
    side: str | None = None,
) -> bool:
    if side is None:
        return bool(list_open_buys(conn, symbol))
    return get_open_buy(conn, symbol, side=side) is not None


def list_open_buys(conn: sqlite3.Connection, symbol: str) -> list[SimulatedBuy]:
    rows = conn.execute(
        """
        SELECT * FROM simulated_buys
        WHERE symbol = ? AND status = 'open'
        ORDER BY id ASC
        """,
        (symbol,),
    ).fetchall()
    return [_row_to_buy(row) for row in rows]


def count_open_buys_by_side(conn: sqlite3.Connection, side: str) -> int:
    """全库同向未平仓笔数（跨合约）。"""
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM simulated_buys
        WHERE status = 'open' AND side = ?
        """,
        (side,),
    ).fetchone()
    return int(row["n"] if row is not None else 0)


def get_open_buy(
    conn: sqlite3.Connection,
    symbol: str,
    side: str | None = None,
) -> SimulatedBuy | None:
    if side is None:
        opens = list_open_buys(conn, symbol)
        return opens[0] if opens else None
    row = conn.execute(
        """
        SELECT * FROM simulated_buys
        WHERE symbol = ? AND side = ? AND status = 'open'
        LIMIT 1
        """,
        (symbol, side),
    ).fetchone()
    if row is None:
        return None
    return _row_to_buy(row)


def insert_simulated_buy(
    conn: sqlite3.Connection,
    signal: PatternSignal,
    quote_usdt: Decimal | None = None,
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
          entry_time, rule_version, status, quote_usdt, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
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
        ),
    )
    conn.commit()
    return get_buy_by_id(conn, int(cur.lastrowid))


def update_protective_price(
    conn: sqlite3.Connection, buy_id: int, protective_price: Decimal
) -> None:
    """更新当前保护价，不改买入价和规则版本。"""
    conn.execute(
        "UPDATE simulated_buys SET protective_price = ? WHERE id = ? AND status = 'open'",
        (str(protective_price), buy_id),
    )
    conn.commit()


def close_simulated_buy(
    conn: sqlite3.Connection,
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
        SET status = 'closed', sell_price = ?, sell_time = ?
        WHERE id = ? AND status = 'open'
        """,
        (str(sell_price), moment, buy_id),
    )
    conn.commit()


def get_buy_by_id(conn: sqlite3.Connection, buy_id: int) -> SimulatedBuy | None:
    row = conn.execute(
        "SELECT * FROM simulated_buys WHERE id = ?",
        (buy_id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_buy(row)


def upsert_buy_metrics(
    conn: sqlite3.Connection,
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
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(buy_id) DO UPDATE SET
          floating_change_pct = excluded.floating_change_pct,
          max_gain_pct = excluded.max_gain_pct,
          max_drawdown_pct = excluded.max_drawdown_pct,
          updated_at = excluded.updated_at
        """,
        (buy_id, floating_change_pct, max_gain_pct, max_drawdown_pct, updated_at),
    )
    conn.commit()


def list_buy_metrics(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    rows = conn.execute("SELECT * FROM buy_metrics").fetchall()
    return {int(row["buy_id"]): row for row in rows}


def list_buys(conn: sqlite3.Connection) -> list[SimulatedBuy]:
    rows = conn.execute(
        "SELECT * FROM simulated_buys ORDER BY entry_time DESC, id DESC"
    ).fetchall()
    return [_row_to_buy(r) for r in rows]


def _optional_decimal(row: sqlite3.Row, key: str) -> Decimal | None:
    if key not in row.keys() or row[key] is None:
        return None
    return Decimal(str(row[key]))


def _optional_time(row: sqlite3.Row, key: str) -> datetime | None:
    if key not in row.keys() or row[key] is None:
        return None
    return datetime.fromisoformat(str(row[key]))


def _row_to_buy(row: sqlite3.Row) -> SimulatedBuy:
    projected = row["projected_price"]
    return SimulatedBuy(
        id=int(row["id"]),
        symbol=str(row["symbol"]),
        pattern_tag=str(row["pattern_tag"]),
        buy_price=Decimal(str(row["buy_price"])),
        projected_price=Decimal(str(projected)) if projected is not None else None,
        entry_time=datetime.fromisoformat(str(row["entry_time"])),
        rule_version=str(row["rule_version"]),
        status=str(row["status"]),
        created_at=datetime.fromisoformat(str(row["created_at"])),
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
    )


def upsert_scan_universe(
    conn: sqlite3.Connection,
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
        ) VALUES (1, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          manual_symbols = excluded.manual_symbols,
          hot_symbols = excluded.hot_symbols,
          scan_symbols = excluded.scan_symbols,
          refreshed_at = excluded.refreshed_at
        """,
        (
            json.dumps(list(manual_symbols), ensure_ascii=False),
            json.dumps(list(hot_symbols), ensure_ascii=False),
            json.dumps(list(scan_symbols), ensure_ascii=False),
            moment.astimezone(timezone.utc).isoformat(),
        ),
    )
    conn.commit()


def get_scan_universe(conn: sqlite3.Connection) -> dict[str, Any] | None:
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
        "refreshed_at": datetime.fromisoformat(str(row["refreshed_at"])),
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
