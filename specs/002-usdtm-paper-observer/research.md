# Research: Binance USDT-M Paper Observer

**Feature**: `002-usdtm-paper-observer`  
**Date**: 2026-12-01

## 1. Market data transport

**Decision**: Poll Binance USDT-M public REST `GET /fapi/v1/klines` for interval `15m`.
Drop the last bar if its close time is still in the future (forming candle). On HTTP
errors, empty payloads, or detected missing bars in the required lookback window, fail
closed for that symbol/cycle (skip signal creation; keep existing journal rows).

**Rationale**: Spec and constitution require closed-candle confirmation only; REST polling
is enough to catch newly closed 15m bars without WebSocket complexity or trading auth.

**Alternatives considered**:
- WebSocket kline stream — rejected for v1 (explicit non-goal).
- Spot or coin-margined endpoints — rejected (market scope is USDT-M perpetual only).
- Combined stream multiplex — unnecessary for a small configurable universe.

## 2. Symbol universe and rate limits

**Decision**: Configurable watch list in `config/local.example.yaml` (copied to a gitignored
local file by the operator). Default liquid subset examples: `BTCUSDT`, `ETHUSDT`,
`SOLUSDT`, `BNBUSDT`, `XRPUSDT` (exact default list editable). Poll cadence default
`60s`. Serialize symbol requests with a small delay (e.g. 50–100ms) to stay under public
REST weight limits.

**Rationale**: Spec assumes a configurable liquid subset; full exchange listing risks
rate-limit failures and is deferred.

**Alternatives considered**:
- Scan all tradable USDT-M perpetuals each cycle — deferred; rate-limit risk too high for v1.
- ExchangeInfo-driven auto universe — optional later; not required for MVP.

## 3. Box breakout algorithm

**Decision** (defaults, all versioned in `config/rules/v1.yaml`):

| Parameter | Default | Meaning |
|-----------|---------|---------|
| `lookback` | 20 | Closed bars used for box (excluding breakout bar) |
| `max_amplitude_pct` | 3.0 | `(box_high - box_low) / box_low * 100 <= 3` |
| `min_valid_lows` | 3 | Minimum local pivot lows inside the box window |
| `volume_multiple` | 1.5 | Breakout bar volume ≥ multiple × average volume of lookback bars |
| `pivot_left` / `pivot_right` | 2 / 2 | Fractal pivot: low is valid if lower than `left` and `right` neighbors |

**Valid low**: a fractal pivot low inside the lookback window — not every candle’s low.

**Box high / low**: max high / min low over the lookback window (pre-breakout bars).

**Signal**: newest closed bar close `>` box high **and** volume condition; buy price = that close.
Close equal to box high does **not** qualify (exact boundary fails closed for buy).

**Rationale**: Matches constitution + user-fixed plan rules; pivot definition removes noise
from counting every bar low as “valid”.

**Alternatives considered**:
- Count every bar low as valid low — rejected (too weak / noisy).
- Close `>=` box high — rejected; spec/plan require close **above** box high.

## 4. Higher-high / projected pullback algorithm

**Decision**:

1. Extract fractal swing highs/lows with the same `pivot_left` / `pivot_right` (default 2/2).
2. Require at least 2 strictly rising swing highs and 2 strictly rising swing lows
   (chronological order).
3. **Confirm** when a later closed close is `>` the most recent prior swing high before that
   bar. Confirmation alone creates **no** buy.
4. **Projected pullback**:
   - Take the last `N` rising swing lows used for structure (`N = max(2, min_swing_lows)`).
   - Compute consecutive rises: `rise_i = swing_low[i] - swing_low[i-1]`.
   - `avg_rise = mean(rise_i)`.
   - `projected = latest_swing_low - avg_rise`.
5. **Buy trigger**: a later closed close `C` satisfies
   `projected * 0.99 <= C <= projected * 1.01` (band edges inclusive).
   Buy price = that closed close; store `projected_price`.

**Rationale**: Matches “latest swing low minus average rise of recent swing lows” and
inclusive ±1% band from the plan brief.

**Alternatives considered**:
- Buy on breakout of prior high — rejected by constitution.
- Projected = latest low + avg rise — rejected; would project continuation, not pullback.
- Exclusive band edges — rejected; plan requires inclusive endpoints.

## 5. Journal immutability and one-open-per-symbol

**Decision**: `INSERT` only for new simulated buys. No `UPDATE` of price/tag/version/time.
Enforce at most one **open** row per symbol (v1 all rows stay open). Before insert, query
open buy by symbol; if present, skip. Rule version string copied from active config at
insert time.

**Rationale**: Spec FR-008/FR-009; constitution versioning + no silent rewrite.

**Alternatives considered**:
- Soft-delete / rewrite on rerun — rejected.
- Multiple concurrent opens per symbol — rejected for v1 (no exit path).

## 6. Metrics definitions

**Decision** (closed candles strictly after entry open-time; exclude forming bar):

- Floating change % = `(latest_close - buy_price) / buy_price * 100`
- Max gain % = `(max_high_since_entry - buy_price) / buy_price * 100`
- Max drawdown % = `(min_low_since_entry - buy_price) / buy_price * 100` (typically ≤ 0)
- Hold duration = now − entry_time (display as human-readable duration)

**Rationale**: Aligns with spec observation metrics; avoids intra-bar noise.

## 7. Observation UI and bind security

**Decision**: Flask + Jinja read-only `GET /` listing journal rows joined with computed
metrics. Application factory accepts host only if host == `127.0.0.1`; contract/unit test
asserts rejection of `0.0.0.0`, `::`, and LAN-like addresses. No POST/order actions.

**Rationale**: Constitution localhost binding; user-selected stack.

**Alternatives considered**:
- FastAPI/React SPA — unnecessary for a single read-only table.
- Binding `0.0.0.0` for “LAN convenience” — forbidden.

## 8. Dependency pinning and secrets

**Decision**: Pin exact versions in `requirements.txt`. No trading secrets required; do not
commit `.env` or API keys. Public REST needs no key. Local config path may be gitignored.

**Rationale**: Constitution security constraints.

## 9. Testing strategy

**Decision**: TDD with pytest. Offline JSON/CSV candle fixtures under `tests/fixtures/candles/`
covering: normal box breakout, normal higher-high pullback, missing bar gap, close == box
high (no buy), close at projected * 0.99 and * 1.01 (buy), just outside band (no buy),
volume below multiple (no buy). Pattern/metrics/journal unit tests never call the network.
Market client tested with mocked HTTP responses. Dashboard bind contract test as above.

**Rationale**: Constitution offline-testable core logic + user testing brief.
