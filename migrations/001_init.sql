CREATE TABLE IF NOT EXISTS page_views (
  id BIGSERIAL PRIMARY KEY,
  day TEXT NOT NULL,
  visitor_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_page_views_day ON page_views(day);

CREATE TABLE IF NOT EXISTS unique_visitors (
  day TEXT NOT NULL,
  visitor_hash TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  PRIMARY KEY (day, visitor_hash)
);

CREATE TABLE IF NOT EXISTS comments (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '',
  message TEXT NOT NULL,
  created_at TEXT NOT NULL,
  email_sent INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS window_log (
  window_start BIGINT PRIMARY KEY,
  recorded_at TEXT NOT NULL,
  strike DOUBLE PRECISION,
  strike_source TEXT NOT NULL,
  spot DOUBLE PRECISION,
  p_up DOUBLE PRECISION,
  ask_up DOUBLE PRECISION,
  ask_down DOUBLE PRECISION,
  bid_up DOUBLE PRECISION,
  bid_down DOUBLE PRECISION,
  spread_up DOUBLE PRECISION,
  candidate TEXT,
  decision TEXT NOT NULL,
  outcome TEXT,
  resolved_at TEXT,
  resolution_source TEXT,
  price_to_beat DOUBLE PRECISION,
  final_price DOUBLE PRECISION
);
