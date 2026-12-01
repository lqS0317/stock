CREATE TABLE IF NOT EXISTS simulated_buys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  pattern_tag TEXT NOT NULL CHECK (pattern_tag IN ('box_breakout', 'higher_high')),
  buy_price TEXT NOT NULL,
  projected_price TEXT,
  entry_time TEXT NOT NULL,
  rule_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  protective_price TEXT,
  sell_price TEXT,
  sell_time TEXT,
  quote_usdt TEXT,
  created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_simulated_buys_open_symbol
  ON simulated_buys(symbol)
  WHERE status = 'open';

-- 派生观察指标，可随每轮扫描更新；不改写 simulated_buys。
CREATE TABLE IF NOT EXISTS buy_metrics (
  buy_id INTEGER PRIMARY KEY,
  floating_change_pct TEXT NOT NULL,
  max_gain_pct TEXT NOT NULL,
  max_drawdown_pct TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (buy_id) REFERENCES simulated_buys(id)
);
