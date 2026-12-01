---
description: "Task list for Binance USDT-M Paper Observer"
---

# Tasks: Binance USDT-M Paper Observer

**Input**: Design documents from `/specs/002-usdtm-paper-observer/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/

**Tests**: Core logic tests are MANDATORY for pattern detection, swing extraction,
projected entry, and P&L/metrics. Tests MUST run without a live exchange and MUST cover
normal samples, missing bars, exact box-high boundary, and ±1% band edges. Write failing
tests first, verify they fail, then implement. Do not modify `specs/001-a-share-swing-assistant`.

**Organization**: Tasks are grouped by user story to enable independent implementation and testing of each story.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (e.g., US1, US2, US3)
- Include exact file paths in descriptions

## Path Conventions

- **Single project**: `src/paper_observer/`, `tests/` at repository root

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Project initialization and basic structure

- [x] T001 Create package directories from plan in `src/paper_observer/{config,market,patterns,journal,metrics,observation/templates,scheduler}/` and `tests/{fixtures/candles,unit/{patterns,metrics,market,journal},contract,integration}/`
- [x] T002 [P] Add `src/paper_observer/__init__.py` and empty `__init__.py` files under each package subpackage
- [x] T003 [P] Create `data/.gitkeep` and `tests/fixtures/README.md` describing offline candle fixture layout
- [x] T004 [P] Write pinned `requirements.txt` with Flask, Jinja2, PyYAML, requests, pytest
- [x] T005 [P] Add root `.gitignore` entries for `.venv/`, `config/local.yaml`, `data/*.db`, `__pycache__/`, `.env`
- [x] T006 [P] Add `pytest.ini` with `pythonpath = src` and test path `tests`
- [x] T007 [P] Write minimal root `README.md` pointing to `specs/002-usdtm-paper-observer/quickstart.md`

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core infrastructure that MUST be complete before ANY user story can be implemented

**⚠️ CRITICAL**: No user story work can begin until this phase is complete

- [x] T008 [P] Add versioned rules defaults in `config/rules/v1.yaml` (box, pivot, higher_high, `rule_version: v1`)
- [x] T009 [P] Add `config/local.example.yaml` with symbols, poll interval, `bind_host: 127.0.0.1`, port, db path, rules path
- [x] T010 Implement config + rules loader with validation in `src/paper_observer/config/loader.py`
- [x] T011 [P] Define `ClosedCandle` dataclass/model in `src/paper_observer/market/models.py`
- [x] T012 [P] Define `PatternSignal` / pattern tag types in `src/paper_observer/patterns/types.py`
- [x] T013 [P] Define `SimulatedBuy` model in `src/paper_observer/journal/models.py`
- [x] T014 Write SQLite schema for immutable simulated buys in `src/paper_observer/journal/schema.sql`
- [x] T015 Implement parameterized connect/init helpers in `src/paper_observer/journal/store.py` (no string-built SQL values)
- [x] T016 [P] Implement drop-forming-candle + missing-bar fail-closed helpers in `src/paper_observer/market/poller.py`
- [x] T017 [P] Implement public REST klines client (no API key) in `src/paper_observer/market/binance_um.py`
- [x] T018 [P] Add failing unit tests for forming-candle drop / missing bars in `tests/unit/market/test_poller.py`
- [x] T019 [P] Add mocked HTTP unit tests for klines client in `tests/unit/market/test_binance_um.py`
- [x] T020 Make T018–T019 pass by finishing `src/paper_observer/market/poller.py` and `src/paper_observer/market/binance_um.py`
- [x] T021 Add CLI skeleton with `serve`/`run-once`/`schedule` stubs in `src/paper_observer/cli.py`
- [x] T022 [P] Add logging setup without secrets in `src/paper_observer/config/loader.py` or `src/paper_observer/cli.py`

**Checkpoint**: Foundation ready — user story implementation can now begin

---

## Phase 3: User Story 1 - Record Box Breakout Simulated Buys (Priority: P1) 🎯 MVP

**Goal**: Detect closed 15m box breakouts and persist immutable `box_breakout` simulated buys

**Independent Test**: Offline fixture with ≥3 pivot lows, close above box high, volume ≥1.5× avg → one journal row with tag `box_breakout` and `rule_version`

### Tests for User Story 1 (MANDATORY) ⚠️

> **NOTE: Write these tests FIRST, ensure they FAIL before implementation**

- [x] T023 [P] [US1] Add normal box-breakout candle fixture in `tests/fixtures/candles/box_breakout_ok.json`
- [x] T024 [P] [US1] Add missing-bar fixture in `tests/fixtures/candles/box_missing_bars.json`
- [x] T025 [P] [US1] Add exact box-high boundary fixture (close == box high → no buy) in `tests/fixtures/candles/box_exact_high.json`
- [x] T026 [P] [US1] Add low-volume breakout fixture in `tests/fixtures/candles/box_low_volume.json`
- [x] T027 [P] [US1] Write failing pivot-low unit tests in `tests/unit/patterns/test_pivots.py`
- [x] T028 [P] [US1] Write failing box-breakout unit tests (ok / missing / exact-high / low-volume) in `tests/unit/patterns/test_box_breakout.py`
- [x] T029 [P] [US1] Write failing journal insert + one-open-per-symbol tests in `tests/unit/journal/test_store.py`

### Implementation for User Story 1

- [x] T030 [US1] Implement fractal pivot extraction in `src/paper_observer/patterns/pivots.py` until T027 passes
- [x] T031 [US1] Implement box breakout pure function in `src/paper_observer/patterns/box_breakout.py` until T028 passes
- [x] T032 [US1] Implement insert-only journal APIs (skip if open exists; never rewrite) in `src/paper_observer/journal/store.py` until T029 passes
- [x] T033 [US1] Wire offline fixture → detect box → insert in `src/paper_observer/scheduler/runner.py`
- [x] T034 [US1] Implement `run-once --fixtures-dir` path in `src/paper_observer/cli.py`
- [x] T035 [US1] Add offline integration test for box buy persistence in `tests/integration/test_pipeline_offline.py`

**Checkpoint**: US1 independently delivers detect → persist for box breakouts

---

## Phase 4: User Story 2 - Record Higher-High Pullback Simulated Buys (Priority: P2)

**Goal**: Confirm rising structure without buying on break; buy only inside projected ±1%

**Independent Test**: Offline fixture confirms no buy on prior-high break; later close inside projected ±1% inserts one `higher_high` buy with projected price

### Tests for User Story 2 (MANDATORY) ⚠️

- [x] T036 [P] [US2] Add higher-high confirm-only fixture (no buy) in `tests/fixtures/candles/hh_confirm_only.json`
- [x] T037 [P] [US2] Add pullback buy fixture at projected mid in `tests/fixtures/candles/hh_pullback_mid.json`
- [x] T038 [P] [US2] Add inclusive lower-band edge fixture (`0.99×`) in `tests/fixtures/candles/hh_band_low.json`
- [x] T039 [P] [US2] Add inclusive upper-band edge fixture (`1.01×`) in `tests/fixtures/candles/hh_band_high.json`
- [x] T040 [P] [US2] Add outside-band no-buy fixture in `tests/fixtures/candles/hh_outside_band.json`
- [x] T041 [P] [US2] Write failing higher-high unit tests (confirm/project/trigger/edges) in `tests/unit/patterns/test_higher_high.py`

### Implementation for User Story 2

- [x] T042 [US2] Implement higher-high confirm + projected pullback + trigger in `src/paper_observer/patterns/higher_high.py` until T041 passes
- [x] T043 [US2] Extend detection orchestration to evaluate higher-high after box in `src/paper_observer/scheduler/runner.py`
- [x] T044 [US2] Extend offline integration coverage for higher-high insert + projected price in `tests/integration/test_pipeline_offline.py`
- [x] T045 [US2] Assert open-symbol skip still blocks second pattern insert in `tests/unit/journal/test_store.py`

**Checkpoint**: US1 and US2 both persist pattern-tagged simulated buys from offline fixtures

---

## Phase 5: User Story 3 - Observe Post-Entry Floating Performance (Priority: P3)

**Goal**: Local read-only page shows floating metrics; bind only `127.0.0.1`

**Independent Test**: With stored buys + later closed candles, `GET /` shows required columns; non-localhost bind rejected

### Tests for User Story 3 (MANDATORY) ⚠️

- [x] T046 [P] [US3] Write failing metrics unit tests (float/max gain/max DD/hold; ignore forming bar) in `tests/unit/metrics/test_performance.py`
- [x] T047 [P] [US3] Write failing dashboard bind rejection tests for `0.0.0.0`/`::`/LAN in `tests/contract/test_dashboard_bind.py`
- [x] T048 [P] [US3] Write failing HTML column contract test for `GET /` in `tests/contract/test_dashboard_routes.py`

### Implementation for User Story 3

- [x] T049 [US3] Implement metrics pure functions in `src/paper_observer/metrics/performance.py` until T046 passes
- [x] T050 [US3] Implement Flask app factory with hard `127.0.0.1` host check in `src/paper_observer/observation/app.py` until T047 passes
- [x] T051 [US3] Implement read-only list view in `src/paper_observer/observation/views.py`
- [x] T052 [US3] Create Jinja table template in `src/paper_observer/observation/templates/entries.html`
- [x] T053 [US3] Implement `GET /health` JSON in `src/paper_observer/observation/views.py` or `app.py`
- [x] T054 [US3] Wire `serve` command to validated host/port in `src/paper_observer/cli.py`
- [x] T055 [US3] Make T048 pass by ensuring template columns match `contracts/dashboard-routes.md`

**Checkpoint**: Observation page is usable locally and rejects unsafe binds

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Scheduler, docs, safety sweeps

- [x] T056 Implement poll loop using config interval in `src/paper_observer/scheduler/runner.py`
- [x] T057 Wire `schedule` command in `src/paper_observer/cli.py` to the poll loop
- [x] T058 [P] Align operator steps in root `README.md` with `specs/002-usdtm-paper-observer/quickstart.md`
- [x] T059 [P] Add Chinese comments on business-rule functions in `src/paper_observer/patterns/*.py` and `src/paper_observer/metrics/performance.py`
- [x] T060 Verify no trading key/order/WebSocket code paths under `src/paper_observer/`
- [x] T061 Verify `specs/001-a-share-swing-assistant/` was not modified during this feature
- [x] T062 Run full offline suite `pytest -q` and fix any remaining failures without live exchange

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies — start immediately
- **Foundational (Phase 2)**: Depends on Setup — BLOCKS all user stories
- **User Story 1 (Phase 3)**: Depends on Foundational — MVP
- **User Story 2 (Phase 4)**: Depends on Foundational; reuses pivots/journal from US1 if present, but pattern module is independently testable
- **User Story 3 (Phase 5)**: Depends on Foundational + at least one persisted buy path (US1 or US2)
- **Polish (Phase 6)**: Depends on desired stories being complete

### User Story Dependencies

- **US1 (P1)**: Can start after Foundational — no dependency on US2/US3
- **US2 (P2)**: Can start after Foundational; shares `pivots.py` / journal with US1
- **US3 (P3)**: Needs journal rows (from US1 or US2) plus metrics/observation modules

### Within Each User Story

- Tests MUST be written and FAIL before implementation
- Pure pattern/metrics functions before orchestration
- Journal insert before CLI/integration wiring
- Story complete before moving to next priority when staffing is sequential

### Parallel Opportunities

- Phase 1: T002–T007 can run in parallel
- Phase 2: T008–T009, T011–T013, T016–T019 can run in parallel after T010/T014 sequencing as noted
- US1 fixtures/tests T023–T029 in parallel; then implement T030–T032 sequentially as needed
- US2 fixtures/tests T036–T041 in parallel
- US3 tests T046–T048 in parallel

---

## Parallel Example: User Story 1

```bash
# Launch fixture + failing tests together:
Task: "Add normal box-breakout candle fixture in tests/fixtures/candles/box_breakout_ok.json"
Task: "Add missing-bar fixture in tests/fixtures/candles/box_missing_bars.json"
Task: "Write failing box-breakout unit tests in tests/unit/patterns/test_box_breakout.py"
Task: "Write failing journal insert tests in tests/unit/journal/test_store.py"
```

---

## Parallel Example: User Story 2

```bash
Task: "Add hh band edge fixtures in tests/fixtures/candles/hh_band_low.json and hh_band_high.json"
Task: "Write failing higher-high unit tests in tests/unit/patterns/test_higher_high.py"
```

---

## Implementation Strategy

### MVP First (User Story 1 Only)

1. Complete Phase 1: Setup
2. Complete Phase 2: Foundational
3. Complete Phase 3: US1 (box breakout → journal)
4. **STOP and VALIDATE** with offline fixtures / `run-once --fixtures-dir`
5. Demo via SQLite rows (page can wait for US3)

### Incremental Delivery

1. Setup + Foundational → foundation ready
2. US1 → offline box buys persisted (MVP)
3. US2 → higher-high pullback buys
4. US3 → localhost observation page + metrics
5. Polish → scheduler + docs + safety verify

### Parallel Team Strategy

1. Team completes Setup + Foundational together
2. After Foundational:
   - Dev A: US1 patterns + journal wiring
   - Dev B: US2 higher-high (after pivots exist or in parallel on `higher_high.py` with shared pivot API)
   - Dev C: US3 metrics + Flask bind/page (can stub journal reads)
3. Integrate through `scheduler/runner.py` and CLI

---

## Notes

- [P] = different files, no dependencies on incomplete sibling tasks
- [USn] maps to spec user stories for traceability
- Each task targets ~2–5 minutes of focused work
- Commit with Conventional Commits after each logical group
- Fail closed on missing bars; never rewrite historical buys
- Do not touch `specs/001-a-share-swing-assistant`
