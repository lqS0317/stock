# Quickstart: Binance USDT-M Paper Observer

**Feature**: `002-usdtm-paper-observer`  
**Date**: 2026-12-01

## Prerequisites

- Python 3.11+
- Docker Desktop
- Network access to Binance public USDT-M REST (for live poll only; tests need none)
- No trading API key

## Setup

```bash
cd /path/to/stock
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/init_postgres_env.py
docker compose up -d postgres
cp config/local.example.yaml config/local.yaml
# symbols 留空则扫描全部正在交易的 U 本位永续；填写后只扫列表内交易对
# 按需编辑 config/local.yaml 中的端口和 scheduler_lock_path
# 确认 bind_host 为 127.0.0.1
```

## Offline tests (no live exchange)

```bash
PYTHONPATH=src pytest -q
```

Expected: pattern, swing, projected-entry, metrics, journal, and dashboard-bind tests pass
using fixtures under `tests/fixtures/candles/`.

## One-shot detection (fixtures)

```bash
PYTHONPATH=src python -m paper_observer.cli run-once \
  --config config/local.yaml \
  --fixtures-dir tests/fixtures/candles
```

## One-shot detection (live public klines)

```bash
PYTHONPATH=src python -m paper_observer.cli run-once --config config/local.yaml
```

## Scheduler

```bash
PYTHONPATH=src python -m paper_observer.cli schedule --config config/local.yaml
```

Polls on the configured cadence, drops forming candles, inserts new simulated buys only.

## Observation page

```bash
PYTHONPATH=src python -m paper_observer.cli serve --config config/local.yaml
```

Open `http://127.0.0.1:<port>/` in a local browser.

Forbidden (must fail):

```bash
PYTHONPATH=src python -m paper_observer.cli serve --host 0.0.0.0
```

## Safety checklist

- No trading keys in config or environment required
- PostgreSQL 仅绑定 `127.0.0.1`；不要提交 `.env.postgres`
- Page is read-only observation; v1 has no sell/close actions
- Do not expose the port via tunnel or LAN bind
