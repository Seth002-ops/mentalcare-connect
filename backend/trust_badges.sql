-- Trust Badges & Therapist Profile Columns
-- Run this in the Supabase SQL Editor (idempotent).

ALTER TABLE users
    ADD COLUMN IF NOT EXISTS bio TEXT,
    ADD COLUMN IF NOT EXISTS license_body TEXT,
    ADD COLUMN IF NOT EXISTS is_verified BOOLEAN DEFAULT FALSE;

-- Backfill defaults for existing rows
UPDATE users SET is_verified = FALSE WHERE is_verified IS NULL;
UPDATE users SET bio = NULL WHERE bio IS NULL;
UPDATE users SET license_body = NULL WHERE license_body IS NULL;
