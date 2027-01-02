CREATE TABLE IF NOT EXISTS learn_cycle (
  id BIGSERIAL PRIMARY KEY,
  created_at TEXT NOT NULL,
  windows_analyzed INTEGER NOT NULL,
  accepted INTEGER NOT NULL,
  reason TEXT NOT NULL,
  payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_version (
  id BIGSERIAL PRIMARY KEY,
  created_at TEXT NOT NULL,
  weights TEXT NOT NULL,
  windows_learned INTEGER NOT NULL,
  accepted INTEGER NOT NULL,
  cycle_id BIGINT
);

CREATE TABLE IF NOT EXISTS learn_state (
  id INTEGER PRIMARY KEY,
  analyzed_through BIGINT,
  first_cycle_done INTEGER NOT NULL DEFAULT 0,
  active_version BIGINT
);
