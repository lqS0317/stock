# Contract: CLI

**Feature**: `002-usdtm-paper-observer`  
**Date**: 2026-12-01

## Entrypoint

```text
python -m paper_observer.cli <command> [options]
```

Package install / `PYTHONPATH=src` as documented in quickstart.

## Commands

### `serve`

Start the read-only observation page.

| Option | Required | Default | Rules |
|--------|----------|---------|-------|
| `--config` | no | `config/local.yaml` | Path to local config |
| `--host` | no | from config / `127.0.0.1` | MUST equal `127.0.0.1`; any other value → non-zero exit |
| `--port` | no | from config | Positive int |

**Behavior**: Binds Flask only to `127.0.0.1`. Rejects `0.0.0.0`, `::`, and LAN addresses
before listen.

### `run-once`

Fetch closed klines for the configured universe (or use `--fixtures-dir` in tests), run
pattern detection, insert eligible simulated buys, exit.

| Option | Required | Default | Rules |
|--------|----------|---------|-------|
| `--config` | no | `config/local.yaml` | |
| `--fixtures-dir` | no | unset | If set, load offline candles instead of live REST |

**Behavior**: Fail closed per symbol on missing bars / request errors. Never rewrite
existing journal rows. Skip symbol if an open buy already exists.

### `schedule`

Loop: sleep `poll_interval_seconds`, then same work as `run-once` against live public REST.

| Option | Required | Default | Rules |
|--------|----------|---------|-------|
| `--config` | no | `config/local.yaml` | |

**Behavior**: No trading credentials. Logs must not print secrets (none expected).

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 2 | Invalid config / forbidden bind host |
| 3 | Database error |
| 4 | Market-data hard failure when no fixtures and required path fails entirely |

## Non-goals

- No commands that place, cancel, or modify exchange orders.
- No commands that mark sells / close positions in v1.
