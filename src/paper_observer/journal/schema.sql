CREATE TABLE IF NOT EXISTS simulated_buys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  pattern_tag TEXT NOT NULL CHECK (pattern_tag IN ('box_breakout', 'box_breakdown', 'higher_high', 'lower_low')),
  side TEXT NOT NULL DEFAULT 'long' CHECK (side IN ('long', 'short')),
  buy_price TEXT NOT NULL,
  projected_price TEXT,
  entry_time TEXT NOT NULL,
  rule_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  protective_price TEXT,
  sell_price TEXT,
  sell_time TEXT,
  quote_usdt TEXT,
  entry_order_id TEXT,
  stop_order_id TEXT,
  position_qty TEXT,
  created_at TEXT NOT NULL
);

-- open 唯一索引由 init_db 迁移创建，避免旧表尚无 side 列时建索引失败。

-- 派生观察指标，可随每轮扫描更新；不改写 simulated_buys。
CREATE TABLE IF NOT EXISTS buy_metrics (
  buy_id INTEGER PRIMARY KEY,
  floating_change_pct TEXT NOT NULL,
  max_gain_pct TEXT NOT NULL,
  max_drawdown_pct TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (buy_id) REFERENCES simulated_buys(id)
);

-- 当前扫描宇宙快照（调度写入，观察页只读）。单行表。
CREATE TABLE IF NOT EXISTS scan_universe (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  manual_symbols TEXT NOT NULL,
  hot_symbols TEXT NOT NULL,
  scan_symbols TEXT NOT NULL,
  refreshed_at TEXT NOT NULL
);
