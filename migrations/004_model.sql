CREATE TABLE IF NOT EXISTS model_state (
  id INTEGER PRIMARY KEY,
  weights TEXT NOT NULL,
  windows_learned INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS model_forecast (
  window_start BIGINT PRIMARY KEY,
  predicted_at TEXT NOT NULL,
  p_learned DOUBLE PRECISION NOT NULL,
  p_market DOUBLE PRECISION,
  features TEXT NOT NULL,
  ask_up DOUBLE PRECISION,
  ask_down DOUBLE PRECISION,
  outcome TEXT,
  learned_at TEXT
);
