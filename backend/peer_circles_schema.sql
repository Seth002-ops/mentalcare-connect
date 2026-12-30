-- Peer Support Circles: moderated groups by university.
-- Idempotent: safe to run multiple times in the Supabase SQL Editor.
-- The backend also creates these tables from the SQLAlchemy models on startup.

CREATE TABLE IF NOT EXISTS peer_circles (
    id SERIAL PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities(id) ON DELETE CASCADE,
    name VARCHAR(120) NOT NULL,
    description TEXT,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Listening Training gate: one row per user. passed must be TRUE to join a circle.
CREATE TABLE IF NOT EXISTS peer_circle_training (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    passed BOOLEAN NOT NULL DEFAULT FALSE,
    score INTEGER NOT NULL DEFAULT 0,
    total_questions INTEGER NOT NULL DEFAULT 5,
    attempts INTEGER NOT NULL DEFAULT 0,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS peer_circle_members (
    id SERIAL PRIMARY KEY,
    circle_id INTEGER NOT NULL REFERENCES peer_circles(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role VARCHAR(20) NOT NULL DEFAULT 'member',   -- member, moderator
    muted_until TIMESTAMPTZ,                      -- set by auto-mute on toxic language
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_peer_circle_member UNIQUE (circle_id, user_id)
);

-- Group messages only. There are no private DMs.
-- content is stored encrypted (Fernet); content_hash is a SHA-256 of plain text.
CREATE TABLE IF NOT EXISTS peer_circle_messages (
    id SERIAL PRIMARY KEY,
    circle_id INTEGER NOT NULL REFERENCES peer_circles(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    is_encrypted BOOLEAN NOT NULL DEFAULT TRUE,
    content_hash VARCHAR(64) NOT NULL,
    flagged BOOLEAN NOT NULL DEFAULT FALSE,       -- TRUE when a crisis alert was created
    alert_id INTEGER,                             -- alerts.id, when flagged
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_peer_circles_university
    ON peer_circles (university_id, is_active);

CREATE INDEX IF NOT EXISTS idx_peer_circle_members_circle
    ON peer_circle_members (circle_id);

CREATE INDEX IF NOT EXISTS idx_peer_circle_members_user
    ON peer_circle_members (user_id);

CREATE INDEX IF NOT EXISTS idx_peer_circle_messages_circle
    ON peer_circle_messages (circle_id, id);

CREATE INDEX IF NOT EXISTS idx_peer_circle_messages_alert
    ON peer_circle_messages (alert_id);
