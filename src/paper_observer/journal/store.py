"""SQLite 模拟买入存储：仅插入，历史不可改写。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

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


def has_open_buy(conn: sqlite3.Connection, symbol: str) -> bool:
    return get_open_buy(conn, symbol) is not None


def get_open_buy(conn: sqlite3.Connection, symbol: str) -> SimulatedBuy | None:
    row = conn.execute(
        "SELECT * FROM simulated_buys WHERE symbol = ? AND status = 'open' LIMIT 1",
        (symbol,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_buy(row)


def insert_simulated_buy(
    conn: sqlite3.Connection,
    signal: PatternSignal,
    quote_usdt: Decimal | None = None,
) -> SimulatedBuy | None:
    """插入模拟买入；若该符号已有 open 记录则跳过并返回 None。"""
    if has_open_buy(conn, signal.symbol):
        return None
    if quote_usdt is not None and quote_usdt <= 0:
        raise ValueError("quote_usdt must be positive")

    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry_time = signal.signal_time.astimezone(timezone.utc).isoformat()
    projected = (
        str(signal.projected_price) if signal.projected_price is not None else None
    )
    cur = conn.execute(
        """
        INSERT INTO simulated_buys (
          symbol, pattern_tag, buy_price, projected_price,
          entry_time, rule_version, status, quote_usdt, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)
        """,
        (
            signal.symbol,
            signal.pattern_tag.value,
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
    )
