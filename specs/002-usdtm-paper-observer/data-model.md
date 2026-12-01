# Data Model: Binance USDT-M Paper Observer

**Feature**: `002-usdtm-paper-observer`  
**Date**: 2026-12-01

## Entities

### ClosedCandle

In-memory / fixture representation of one fully closed 15-minute bar.

| Field | Type | Notes |
|-------|------|-------|
| symbol | string | e.g. `BTCUSDT` |
| open_time | datetime (UTC) | Bar open |
| close_time | datetime (UTC) | Bar close; must be ≤ now for “closed” |
| open | decimal | |
| high | decimal | |
| low | decimal | |
| close | decimal | |
| volume | decimal | Base-asset volume from public kline |

**Validation**: `high >= max(open, close)`, `low <= min(open, close)`, `close_time > open_time`.
Forming bars (close_time in the future) are dropped before pattern evaluation.

### PatternRuleSet

Versioned configuration loaded from `config/rules/<version>.yaml`.

| Field | Type | Notes |
|-------|------|-------|
| rule_version | string | e.g. `v1`; stored on each buy |
| interval | string | fixed `15m` in v1 |
| box.lookback | int | default 20 |
| box.max_amplitude_pct | float | default 3.0 |
| box.min_valid_lows | int | default 3 |
| box.volume_multiple | float | default 1.5 |
| pivot.left | int | default 2 |
| pivot.right | int | default 2 |
| higher_high.min_swing_highs | int | default 2 |
| higher_high.min_swing_lows | int | default 2 |
| higher_high.pullback_tolerance_pct | float | default 1.0 (±%) |

**Validation**: positive lookback/pivots; amplitude/volume/tolerance > 0; min swings ≥ 2.

### SwingPivot

Derived (not persisted in v1).

| Field | Type | Notes |
|-------|------|-------|
| kind | enum | `high` \| `low` |
| index | int | Position in closed-candle series |
| price | decimal | Pivot high or low |
| time | datetime | Candle open/close time of pivot bar |

### PatternSignal

Transient detection result before journal insert.

| Field | Type | Notes |
|-------|------|-------|
| symbol | string | |
| pattern_tag | enum | `box_breakout` \| `higher_high` |
| buy_price | decimal | Closed trigger close |
| projected_price | decimal \| null | Required for `higher_high`; null for box |
| signal_time | datetime | Trigger bar close time |
| rule_version | string | Copied from active PatternRuleSet |

### SimulatedBuy

Persisted immutable journal row (SQLite).

| Field | Type | Notes |
|-------|------|-------|
| id | integer PK | Autoincrement |
| symbol | string | Indexed |
| pattern_tag | string | `box_breakout` \| `higher_high` |
| buy_price | decimal/text | Immutable |
| projected_price | decimal/text \| null | Higher-high only |
| entry_time | datetime | Immutable; UTC |
| rule_version | string | Immutable snapshot |
| status | string | Always `open` in v1 |
| created_at | datetime | Insert timestamp |

**Constraints**:
- At most one row with `status = 'open'` per `symbol` (enforced in application + unique
  partial index if SQLite version supports it; otherwise transactional check-before-insert).
- No updates to buy_price / projected_price / entry_time / rule_version / pattern_tag.
- No sell/exit columns in v1.

**State transitions**: `→ open` only. No closed/exited state in v1.

### PostEntryMetrics

Derived at read time (not necessarily stored).

| Field | Type | Notes |
|-------|------|-------|
| floating_change_pct | float | vs latest closed close |
| max_gain_pct | float | vs max high since entry |
| max_drawdown_pct | float | vs min low since entry |
| hold_duration | duration | now − entry_time |

### WatchUniverse

Config entity (not a DB table required).

| Field | Type | Notes |
|-------|------|-------|
| symbols | list[string] | USDT-M perpetuals to poll |
| poll_interval_seconds | int | default 60 |
| bind_host | string | must be `127.0.0.1` |
| bind_port | int | e.g. 8765 |
| database_path | path | local SQLite file |

## Relationships

```text
WatchUniverse ──polls──► ClosedCandle[]
PatternRuleSet ──used_by──► PatternSignal ──insert──► SimulatedBuy
SimulatedBuy + ClosedCandle[] (after entry) ──derive──► PostEntryMetrics
```

## SQLite sketch

```sql
CREATE TABLE simulated_buys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  pattern_tag TEXT NOT NULL CHECK (pattern_tag IN ('box_breakout', 'higher_high')),
  buy_price TEXT NOT NULL,
  projected_price TEXT,
  entry_time TEXT NOT NULL,
  rule_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status = 'open'),
  created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX ux_simulated_buys_open_symbol
  ON simulated_buys(symbol)
  WHERE status = 'open';
```

All writes use parameterized statements only.
