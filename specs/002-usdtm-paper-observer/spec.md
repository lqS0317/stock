# Feature Specification: Binance USDT-M Paper Observer

**Feature Branch**: `002-usdtm-paper-observer`  
**Created**: 2026-11-30  
**Status**: Draft  
**Input**: User description: "Local Binance USDT-margined perpetual observer that detects two closed 15-minute structures, records simulated buys, and shows post-entry price movement on a local web page."

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Record Box Breakout Simulated Buys (Priority: P1)

As a personal market observer, I want closed 15-minute box breakouts to create simulated buys automatically so I can later review how price moved after those entries without relying on gut feel.

**Why this priority**: Box breakout is the simpler immediate-entry structure and delivers the first end-to-end value: detect → persist → observe.

**Independent Test**: Feed a closed-candle sample with a narrow range (≥3 valid lows), a closing breakout above the box high, and expanded volume; verify one simulated buy is stored at that close with pattern tag `box_breakout` and the active rule version.

**Acceptance Scenarios**:

1. **Given** a symbol whose recent closed 15-minute candles form a narrow box (default lookback about 20 bars, amplitude ≤ 3%) with at least 3 valid lows, **When** the newest closed candle closes above the box high with volume ≥ 1.5× average volume, **Then** the system records a simulated buy at that candle’s close with pattern tag box breakout and the current rule version.
2. **Given** the same box conditions except the breakout candle has not closed yet, **When** the observer evaluates the market, **Then** no simulated buy is created for that unclosed candle.
3. **Given** a breakout close without expanded volume (below the configured multiple), **When** the observer evaluates the market, **Then** no simulated buy is created.

---

### User Story 2 - Record Higher-High Pullback Simulated Buys (Priority: P2)

As a personal market observer, I want higher-high / higher-low structures to wait for a projected pullback before simulating a buy so entries follow the planned pullback rule rather than the breakout moment.

**Why this priority**: Second structure; depends on swing extraction and projected entry, but still valuable alone once candle data and persistence exist.

**Independent Test**: Feed a closed-candle sample with ≥2 higher swing highs and ≥2 higher swing lows, confirm structure after a prior-high break, project the next pullback from average swing-low lift, then supply a later closed price inside projected price ±1% and verify one simulated buy is stored with pattern tag `higher_high` and the projected price.

**Acceptance Scenarios**:

1. **Given** a symbol with at least 2 higher swing highs and 2 higher swing lows on closed 15-minute candles, **When** a later closed candle breaks the prior high, **Then** the system confirms the rising structure and does **not** create a simulated buy at that breakout close.
2. **Given** a confirmed higher-high structure, **When** the system projects the next pullback from the average lift of recent swing lows and a subsequent closed price enters projected price ±1%, **Then** it records a simulated buy at that closed trigger price with pattern tag higher-high, the projected price, and the current rule version.
3. **Given** a confirmed structure whose later closed prices never enter projected price ±1%, **When** the observer keeps evaluating, **Then** no higher-high simulated buy is created.

---

### User Story 3 - Observe Post-Entry Floating Performance (Priority: P3)

As a personal market observer, I want a local web page that lists each simulated buy with live floating metrics so I can review post-entry behavior without opening a trading terminal.

**Why this priority**: Observation UI depends on persisted entries; valuable after at least one pattern can record buys.

**Independent Test**: With one or more stored simulated buys and later closed candles, open the local observation page and verify each row shows pattern tag, projected price (higher-high only), simulated buy price, floating change, max gain, max drawdown, and hold duration.

**Acceptance Scenarios**:

1. **Given** at least one persisted simulated buy, **When** I open the local observation page, **Then** each buy shows pattern tag, projected price when applicable, actual simulated buy price, current floating change vs buy price (latest closed close), maximum gain (period high), maximum drawdown (period low), and hold duration since entry time.
2. **Given** the observation page is running, **When** I check how it is reachable, **Then** it is available only on `127.0.0.1` and is not exposed on `0.0.0.0`, `::`, a LAN address, or through a tunnel.
3. **Given** historical simulated buys recorded under a prior rule version, **When** I change pattern parameters and rerun detection, **Then** those historical buys remain unchanged and still show their original rule version.

---

### Edge Cases

- Missing or gapped 15-minute bars in the lookback window: detection MUST fail closed for that evaluation rather than invent prices; no simulated buy from incomplete required structure inputs.
- Boundary prices exactly at box high, exactly at projected price, or exactly at ±1% tolerance: box breakout requires close **above** box high; higher-high trigger includes the ±1% band endpoints.
- Symbol already has an open (never-exited) simulated buy: no additional simulated buy is added for that symbol while v1 has no sell/exit.
- Public market data temporarily unavailable for a poll cycle: existing records remain readable; no partial/corrupt buy is written for that cycle.
- Volume average or swing series too short to satisfy minimum lows/highs: no signal.
- Metrics MUST ignore the currently forming (unclosed) candle’s intra-bar high/low/last.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST observe only Binance USDT-margined USDT perpetual markets (no spot, no coin-margined contracts).
- **FR-002**: System MUST read public market data only and MUST NOT store trading API keys or call place/cancel/modify order interfaces.
- **FR-003**: System MUST evaluate signals only after the relevant 15-minute candle has closed.
- **FR-004**: System MUST detect box breakout on closed 15-minute candles using configurable defaults: lookback about 20 bars, box amplitude ≤ 3%, breakout volume ≥ 1.5× average volume, and at least 3 valid lows; on success, record a simulated buy at the breakout candle close.
- **FR-005**: System MUST detect higher-high structure with at least 2 higher swing highs and 2 higher swing lows; a close beyond the prior high only confirms structure and MUST NOT buy immediately.
- **FR-006**: For a confirmed higher-high structure, System MUST project the next pullback from the average lift of recent swing lows and MUST record a simulated buy only when a later closed price enters projected price ±1%.
- **FR-007**: System MUST persist each simulated buy with at least: symbol, pattern tag, simulated buy price, projected price when applicable, entry time, and rule/config version used at creation.
- **FR-008**: System MUST NOT silently rewrite historical simulated buys when parameters change or detection is rerun.
- **FR-009**: While a symbol already has an open simulated buy (v1 has no exit), System MUST NOT create another simulated buy for that same symbol.
- **FR-010**: System MUST compute observation metrics from closed 15-minute candles after entry only: floating change from latest closed close vs buy price; maximum gain from period high; maximum drawdown from period low; hold duration from simulated buy time.
- **FR-011**: Local web observation page MUST list each simulated buy with pattern tag, projected price (higher-high only), actual simulated buy price, floating change, max gain, max drawdown, and hold duration.
- **FR-012**: Local web service MUST bind only to `127.0.0.1` and MUST NOT be exposed via `0.0.0.0`, `::`, LAN bind, or tunnel.
- **FR-013**: Pattern detection, swing extraction, projected entry, and P&L/metrics calculation MUST be verifiable with offline candle samples covering normal cases, missing bars, and boundary prices.
- **FR-014**: System MUST NOT record sells, take-profit, stop-loss, or manual close actions in v1.
- **FR-015**: System MUST NOT emit alerts based on unclosed-candle breakouts.
- **FR-016**: Pattern parameters for both structures MUST be configurable and versioned so each simulated buy remains attributable to the rules active when it was created.
- **FR-017**: Symbol universe MUST be configurable; default v1 universe is a configurable liquid subset rather than every listed USDT-M perpetual, subject to public rate-limit constraints finalized in planning.

### Key Entities

- **Closed 15m Candle**: Symbol, open time, open/high/low/close/volume for a fully closed 15-minute bar.
- **Pattern Rule Version**: Named/versioned parameter set for box breakout and higher-high detection (lookback, amplitude, volume multiple, swing minima, pullback tolerance, etc.).
- **Simulated Buy**: Immutable observation entry with symbol, pattern tag (`box_breakout` or `higher_high`), buy price, optional projected price, entry time, rule version, and open status (always open in v1).
- **Post-Entry Metrics**: Derived floating change, max gain, max drawdown, and hold duration for one simulated buy from later closed candles.
- **Watch Universe**: Configurable set of USDT-M perpetual symbols the observer evaluates.

## Constitution Alignment *(mandatory)*

### Scope Boundaries

- **Paper trading only**: Personal local Binance USDT-M observer with simulated buys only; no real order place/cancel/modify; not investment advice.
- **Public market data only**: Binance public USDT-M perpetual data only; no trading API keys, order endpoints, or broker SDKs.
- **Localhost web binding**: Observation page binds to `127.0.0.1` only; no tunnel/LAN exposure.

### Patterns, Entries, and Metrics

- **Closed-candle validity**: All signals and simulated buys use closed 15-minute candles only.
- **Pattern coverage**: Both box breakout (buy at breakout close with expanded volume) and higher-high (confirm on prior-high break; buy only on projected pullback ±1%).
- **Simulated entry persistence**: Each buy stores pattern tag and rule version; web shows floating change, max gain, max drawdown, hold duration (and projected price for higher-high).
- **v1 no-exit scope**: No sell / take-profit / stop-loss / manual close.
- **Rule/config versioning**: Box and higher-high parameters are configurable and versioned; reruns do not rewrite historical buys.

### Test-First Expectations

- **Core logic tests**: Failing-first unit tests for box detection, swing extraction, projected pullback entry, and post-entry metrics without a live exchange.
- **Edge coverage**: Tests cover normal samples, missing bars, and boundary prices (including exact box high and ±1% band edges).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Given offline fixtures for a valid box breakout, the observer produces exactly one matching simulated buy at the breakout close with the correct pattern tag in under 1 second of local evaluation time for that fixture.
- **SC-002**: Given offline fixtures for a confirmed higher-high structure, a prior-high break alone creates zero buys, and a later closed price inside projected ±1% creates exactly one higher-high simulated buy.
- **SC-003**: For every persisted simulated buy, the observation page displays pattern tag, buy price, floating change, max gain, max drawdown, and hold duration; higher-high rows also show projected price.
- **SC-004**: Changing pattern parameters and re-running detection leaves previously stored buys’ prices, tags, timestamps, and rule versions unchanged in 100% of sampled historical rows.
- **SC-005**: With the observation page running, a reachability check from non-localhost interfaces fails; only `127.0.0.1` access succeeds.
- **SC-006**: Core detection and metrics tests for normal, missing-bar, and boundary fixtures all pass without any live exchange connection.

## Assumptions

- Actor is a single personal operator on a local machine; no multi-user auth in v1.
- Default box parameters: lookback ≈ 20 closed 15-minute bars, amplitude ≤ 3%, volume ≥ 1.5× average, ≥ 3 valid lows; all tunable via versioned config.
- Higher-high requires ≥ 2 higher swing highs and ≥ 2 higher swing lows; pullback tolerance is projected price ±1% inclusive at the band edges.
- Exact swing / “valid low” algorithm is deferred to `/speckit.plan` but MUST satisfy the minimum point counts above.
- Default symbol universe is a configurable liquid subset (not the entire exchange listing); exact membership and rate-limit pacing are plan decisions.
- If a symbol already has an open simulated buy, no new buy is added for that symbol in v1 because there is no exit.
- Observation metrics use only closed candles after entry; the forming candle is excluded.
- “Average volume” for breakout confirmation uses the same configurable lookback window as the box unless a more specific definition is set in planning.
- Historical feature directory `specs/001-a-share-swing-assistant` is unrelated legacy content and is out of scope for this feature.
- Refresh cadence only needs to catch newly closed 15-minute bars; continuous tick streaming is out of scope for v1.
