CREATE TABLE IF NOT EXISTS paper_milestones (
  milestone INTEGER PRIMARY KEY,
  sent_at TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT,
  sending_at TEXT,
  last_error TEXT
);
