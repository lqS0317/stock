# Contract: Dashboard Routes

**Feature**: `002-usdtm-paper-observer`  
**Date**: 2026-12-01

## Binding

- Listen host: `127.0.0.1` only.
- Reject startup if configured/requested host is not exactly `127.0.0.1`.
- No reverse-proxy / tunnel assumptions.

## Routes

### `GET /`

Read-only observation table of simulated buys with computed metrics.

**Response**: `200 text/html` (Jinja).

**Row fields** (one row per `SimulatedBuy`):

| Column | Source |
|--------|--------|
| Symbol | `simulated_buys.symbol` |
| Pattern | `pattern_tag` (`box_breakout` / `higher_high`) |
| Projected price | `projected_price` (empty/hidden for box breakout) |
| Buy price | `buy_price` |
| Floating change % | metrics from closed candles after entry |
| Max gain % | metrics |
| Max drawdown % | metrics |
| Hold duration | metrics |
| Rule version | `rule_version` |
| Entry time | `entry_time` |

**Rules**:
- No forms that submit orders.
- No POST/PUT/PATCH/DELETE mutating journal rows in v1.
- Metrics exclude the forming candle.

### `GET /health`

Liveness for local checks.

**Response**: `200 application/json`  
Body example: `{ "status": "ok", "bind": "127.0.0.1" }`

## Explicitly absent

- Any route under `/order`, `/trade`, `/close`, `/sell`.
- Authenticated trading callbacks.
- WebSocket endpoints.
