# Offline candle fixtures

JSON arrays of 15-minute OHLCV bars used by unit/integration tests.
No live exchange access is required.

Each object fields: `symbol`, `open_time`, `close_time`, `open`, `high`, `low`, `close`, `volume`
(ISO-8601 UTC timestamps).
