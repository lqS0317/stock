# Binance USDT-M Paper Observer

Personal local paper-trading observer for Binance USDT-margined perpetual futures.
Detects two closed 15-minute structures, records simulated buys, and shows post-entry
metrics on a localhost page. No real orders.

## Quick start

See `specs/002-usdtm-paper-observer/quickstart.md`.

```bash
cp config/local.example.yaml config/local.yaml
make setup
make start
make status
```

Bind host must remain `127.0.0.1`.
