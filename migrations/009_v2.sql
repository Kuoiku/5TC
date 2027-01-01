CREATE TABLE IF NOT EXISTS book_snap (
  window_start BIGINT NOT NULL,
  elapsed DOUBLE PRECISION NOT NULL,
  captured_at TEXT NOT NULL,
  up_bids TEXT,
  up_asks TEXT,
  down_bids TEXT,
  down_asks TEXT,
  PRIMARY KEY (window_start, elapsed)
);

CREATE TABLE IF NOT EXISTS shadow_log (
  window_start BIGINT PRIMARY KEY,
  captured_at TEXT NOT NULL,
  p_twap DOUBLE PRECISION,
  twap_side TEXT,
  cross_note TEXT,
  cross_side TEXT,
  latency_ask_up DOUBLE PRECISION,
  latency_ask_down DOUBLE PRECISION,
  outcome TEXT
);
