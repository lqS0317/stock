<!--
Sync Impact Report
Version change: 1.0.0 -> 2.0.0
Modified principles:
- I. 本地辅助与非下单边界 -> I. Paper Trading Only (Non-Execution Boundary)
- II. 模块边界与可替换数据层 -> II. Public USDT-M Market Data Only
- III. 测试优先核心逻辑 -> III. Closed-Candle Signal Validity
- IV. 可复现数据与版本化规则 -> IV. Pattern Recognition Rules
- V. 数据诚实与保守统计 -> V. Simulated Entry Persistence and Observation Metrics
Added sections / principles:
- VI. Offline-Testable Core Logic
- Technical, Security, and Delivery Constraints (rewritten for Binance paper tool)
Removed sections / principles:
- A-share candidate/trade separation and T+N backfill honesty
- AKShare / broker-adjacent A-share module wording
- Stop-loss / candidate filtering / daily CSV Excel-review framing
Templates requiring updates:
- .specify/templates/plan-template.md ✅ updated
- .specify/templates/spec-template.md ✅ updated
- .specify/templates/tasks-template.md ✅ updated
- .specify/templates/checklist-template.md ✅ no constitution-specific changes required
- .specify/templates/constitution-template.md ✅ left as upstream template
Follow-up TODOs:
- None
-->

# Binance USDT-M Paper Observer Constitution

## Core Principles

### I. Paper Trading Only (Non-Execution Boundary)
This project MUST remain a personal local tool for observing Binance USDT-margined
perpetual futures: detect two 15-minute structures, record a simulated buy, and show
post-entry price movement on a local web page. It MUST be paper trading only. It MUST
NOT place, cancel, or modify real exchange orders, and MUST NOT present outputs as
investment advice. This boundary prevents accidental live trading and misuse as an
execution system.

### II. Public USDT-M Market Data Only
Market data MUST come from Binance public USDT-M perpetual market data endpoints or
equivalent public market feeds. The project MUST NOT introduce trading API keys, order
endpoints, signed private REST/WebSocket trading channels, or broker SDKs. Observation
code MUST NOT depend on credentials that could authorize order submission.

### III. Closed-Candle Signal Validity
A signal MUST be valid only after the relevant 15-minute candle has closed. The system
MUST NOT simulate a buy on an unclosed candle. Entry timing, pattern confirmation, and
persistence MUST use closed-bar OHLCV only.

### IV. Pattern Recognition Rules
The system MUST detect exactly these two 15-minute structures with the following
non-negotiable rules:

- **Box breakout**: a narrow range with at least 3 valid lows; the latest closed
  15-minute candle closes above the box high with expanded volume; simulate a buy at
  that close.
- **Higher-high structure**: at least 2 higher swing highs and 2 higher swing lows.
  A break of the prior high only confirms the structure and MUST NOT buy immediately.
  Project the next pullback from the average lift of recent swing lows, and simulate a
  buy only when price enters the projected price ±1%.

Pattern parameters MUST be configurable and versioned so a rerun does not silently
change historical records.

### V. Simulated Entry Persistence and Observation Metrics
Each simulated buy MUST be persisted with its pattern tag. The local web view MUST show
current floating change, maximum gain, maximum drawdown, and hold duration since entry.
v1 MUST record no sell, no take-profit, and no stop-loss. Historical simulated entries
MUST remain attributable to the rule/config version active when they were created.

### VI. Offline-Testable Core Logic
Pattern detection, swing extraction, projected entry, and P&L calculation MUST be
testable without a live exchange. Tests MUST cover normal samples, missing bars, and
boundary prices. Core logic MUST NOT be validated only through a live dashboard or live
API responses.

## Technical, Security, and Delivery Constraints

- Every local web service MUST bind to `127.0.0.1` only. It MUST NOT bind `0.0.0.0`,
  `::`, or a LAN address, and MUST NOT be exposed through a tunnel or other public
  relay.
- Secrets MUST NOT be hardcoded. `.env`, private keys, and credentials MUST NOT be
  committed. Logs MUST NOT print secrets.
- Database access MUST be parameterized. External input MUST NOT be interpolated into
  shell commands.
- Code comments MUST be written in Chinese.
- Commit messages MUST use Conventional Commits.

## Governance

This constitution supersedes ordinary implementation habits, temporary scripts, and
feature artifacts. Any spec, plan, task, or implementation that conflicts with this
constitution MUST be changed, or the constitution MUST be revised first.

Constitution amendments MUST document the reason, impact scope, version change, and
templates or docs that need synchronization. Versioning follows Semantic Versioning:
MAJOR for removals or redefinitions of core principles; MINOR for new principles,
sections, or materially expanded governance; PATCH for clarifications, wording, and
non-semantic refinements.

Every feature plan MUST pass a Constitution Check covering paper-trading/non-execution
boundary, public-data-only market access, closed-candle validity, pattern rules,
versioned simulated-entry persistence, offline-testable core logic, localhost binding,
and secure handling of secrets/SQL/shell input. Compliance review MUST occur at least
during `/speckit.plan` and `/speckit.tasks`; violating work MUST NOT proceed to
implementation unless the plan records a controlled exception, justification, and why a
simpler compliant alternative is infeasible.

**Version**: 2.0.0 | **Ratified**: 2026-11-30 | **Last Amended**: 2026-11-30
