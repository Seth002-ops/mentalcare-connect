-- Crisis Detection Agent: alerts table for high-risk chat messages.
-- Idempotent: safe to run multiple times in the Supabase SQL Editor.
-- The backend also creates this table from the SQLAlchemy model on startup.

CREATE TABLE IF NOT EXISTS alerts (
    id SERIAL PRIMARY KEY,
    message_id INTEGER,                            -- messages.id (one alert per message)
    room_id INTEGER,                               -- chat room / session booking id
    booking_id INTEGER REFERENCES session_bookings(id) ON DELETE SET NULL,
    client_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    therapist_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    sender_type VARCHAR(20),                       -- 'client' or 'therapist'
    risk_level VARCHAR(20) NOT NULL DEFAULT 'high',
    categories VARCHAR(255) NOT NULL DEFAULT '',   -- matched groups, e.g. 'abuse, suicide'
    content_hash VARCHAR(64) NOT NULL,             -- SHA-256 of the message text
    masked_excerpt VARCHAR(255),                   -- text with flagged words replaced
    status VARCHAR(20) NOT NULL DEFAULT 'open',    -- open, reviewed, escalated, resolved
    notified BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    escalated_at TIMESTAMPTZ,                       -- set when an open alert passes 3 hours
    assigned_to INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolution_notes TEXT,
    is_false_positive BOOLEAN NOT NULL DEFAULT FALSE,
    resolved_at TIMESTAMPTZ
);

-- Migration for tables created before escalation and triage support existed.
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS escalated_at TIMESTAMPTZ;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS assigned_to INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS resolution_notes TEXT;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS is_false_positive BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_alerts_escalation
    ON alerts (status, risk_level, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS uq_alerts_message_id
    ON alerts (message_id)
    WHERE message_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_alerts_status
    ON alerts (status);

CREATE INDEX IF NOT EXISTS idx_alerts_room
    ON alerts (room_id);

CREATE INDEX IF NOT EXISTS idx_alerts_created_at
    ON alerts (created_at);
