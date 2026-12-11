# Implementation Plan: Binance USDT-M Paper Observer

**Branch**: `002-usdtm-paper-observer` | **Date**: 2026-12-01 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `/specs/002-usdtm-paper-observer/spec.md`

**Note**: Do not modify `specs/001-a-share-swing-assistant`.

## Summary

Build a personal local observer that polls Binance public USDT-M perpetual 15-minute
klines, drops the forming candle, detects box-breakout and higher-high pullback
structures with pure functions, persists immutable simulated buys in PostgreSQL, computes
post-entry floating metrics from closed candles only, and serves a read-only Flask +
Jinja page bound to `127.0.0.1`. No trading keys, order endpoints, sells, or WebSocket
in v1. Pattern parameters are versioned; historical buys are never rewritten.

## Technical Context

**Language/Version**: Python 3.11+  
**Primary Dependencies**: Flask, Jinja2, requests (or urllib), PyYAML; pinned in `requirements.txt`  
**Storage**: Local PostgreSQL 17 in Docker, with isolated paper/live/test databases
**Testing**: pytest + offline candle fixtures under `tests/fixtures/`  
**Target Platform**: Local macOS/Linux developer machine  
**Project Type**: Single-project local service (scheduler + read-only web page)  
**Performance Goals**: Evaluate a configurable liquid universe each poll cycle; offline fixture evaluation for one symbol under 1s  
**Constraints**: Public REST klines only; closed 15m bars only; bind `127.0.0.1` only; parameterized SQL; no secrets in repo; no shell interpolation of external input; Chinese business-rule comments; Conventional Commits  
**Scale/Scope**: Single operator; configurable symbol subset (not full exchange listing by default); two patterns; open buys never exit in v1  

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **Paper-trading boundary**: PASS — simulated buys only; no place/cancel/modify; page is observation, not a trading terminal; not investment advice.
- **Public market data only**: PASS — Binance USDT-M public REST klines only; no trading API key, order endpoint, broker SDK, or WebSocket.
- **Closed-candle validity**: PASS — market layer drops the forming candle; patterns and metrics use closed bars only.
- **Pattern rules**: PASS — both box breakout (buy at breakout close with volume expansion) and higher-high (confirm on prior swing-high break; buy only inside projected ±1%).
- **Simulated entry persistence**: PASS — PostgreSQL journal stores symbol, pattern tag, buy price, optional projected price, entry time, rule version; web shows floating change, max gain, max drawdown, hold duration.
- **v1 no-exit scope**: PASS — no sell / TP / SL / manual close tables or flows.
- **Config and rule versioning**: PASS — YAML (or equivalent) versioned rule set; each buy stores `rule_version` at creation; inserts only, no historical rewrite.
- **Offline-testable core logic**: PASS — TDD for pattern detection, swing extraction, projected entry, metrics; fixtures cover normal, missing bars, exact box-high boundary, ±1% band edges; no live exchange required.
- **Security and delivery constraints**: PASS — Flask binds `127.0.0.1` only (dashboard test rejects other binds); no secrets; parameterized SQL; no shell interpolation; Chinese comments; Conventional Commits.

Post-design re-check: still PASS (see Complexity Tracking — empty).

## Project Structure

### Documentation (this feature)

```text
specs/002-usdtm-paper-observer/
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── cli.md
│   └── dashboard-routes.md
├── checklists/
│   └── requirements.md
└── tasks.md             # created later by /speckit-tasks
```

### Source Code (repository root)

```text
config/
├── local.example.yaml          # 示例：宇宙、规则版本、轮询间隔、绑定地址
└── rules/
    └── v1.yaml                 # 形态参数与 rule_version

src/paper_observer/
├── __init__.py
├── config/
│   ├── __init__.py
│   └── loader.py               # 加载并校验配置/规则版本
├── market/
│   ├── __init__.py
│   ├── models.py               # ClosedCandle 等纯数据模型
│   ├── binance_um.py           # 公开 REST klines 客户端
│   └── poller.py               # 轮询、丢弃未收盘 K 线、缺棒失败关闭
├── patterns/
│   ├── __init__.py
│   ├── pivots.py               # 分形摆动高低点（纯函数）
│   ├── box_breakout.py         # 箱体突破（纯函数）
│   ├── higher_high.py          # 结构确认 + 预测回踩 + 触发（纯函数）
│   └── types.py                # Signal / PatternResult 等
├── journal/
│   ├── __init__.py
│   ├── models.py
│   ├── store.py                # psycopg 参数化写入；每符号每方向一笔 open
│   └── schema.sql
├── metrics/
│   ├── __init__.py
│   └── performance.py          # 浮动涨跌幅/最高涨幅/最大回撤/持有时长
├── observation/
│   ├── __init__.py
│   ├── app.py                  # Flask 应用工厂；强制 host=127.0.0.1
│   ├── views.py
│   └── templates/
│       └── entries.html
├── scheduler/
│   ├── __init__.py
│   └── runner.py               # 按节奏拉取并跑检测→入账
└── cli.py                      # 本地启动入口：scheduler / serve

tests/
├── fixtures/
│   ├── candles/                # 离线 15m OHLCV 样本（含缺棒/边界）
│   └── README.md
├── unit/
│   ├── patterns/
│   ├── metrics/
│   ├── market/
│   └── journal/
├── contract/
│   └── test_dashboard_bind.py  # 拒绝非 127.0.0.1 绑定
└── integration/
    └── test_pipeline_offline.py

docker/postgres/init/
└── 01-create-databases.sql     # 初始化隔离的实盘与测试数据库

requirements.txt
README.md
```

**Structure Decision**: Single Python package `src/paper_observer` with layered modules
matching the requested layering (market → patterns → journal → metrics → observation →
scheduler). Tests and offline fixtures live under `tests/`. Legacy
`specs/001-a-share-swing-assistant` is untouched and unused by this feature.

## Complexity Tracking

> No constitution violations requiring justification.

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| — | — | — |
