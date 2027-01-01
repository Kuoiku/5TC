CREATE TABLE IF NOT EXISTS collector_lease (
  id INTEGER PRIMARY KEY,
  owner TEXT NOT NULL,
  heartbeat_at DOUBLE PRECISION NOT NULL
);
INSERT INTO collector_lease(id, owner, heartbeat_at) VALUES (1, '', 0)
ON CONFLICT (id) DO NOTHING;
