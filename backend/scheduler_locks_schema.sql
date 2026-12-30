-- Scheduler leases shared by all backend instances (for example Render instances).
-- Idempotent: safe to run multiple times in the Supabase SQL Editor.
-- The backend also creates this table from the SQLAlchemy model on startup.

CREATE TABLE IF NOT EXISTS scheduler_locks (
    name VARCHAR(100) PRIMARY KEY,          -- e.g. mafo_payment_scan, mafo_crisis_scan
    owner_id VARCHAR(100) NOT NULL,         -- host:pid:random id of the holder
    acquired_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL         -- another instance may take over after this time
);

CREATE INDEX IF NOT EXISTS idx_scheduler_locks_expires_at
    ON scheduler_locks (expires_at);
