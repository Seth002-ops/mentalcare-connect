-- MAFO Foundation: Payment tables for MECAC Agentic Financial Operations
-- Idempotent: safe to run multiple times in Supabase SQL Editor.

-- Core payment transaction ledger. idempotency_key prevents double-charging.
CREATE TABLE IF NOT EXISTS payment_transactions (
    id SERIAL PRIMARY KEY,
    idempotency_key VARCHAR(255) NOT NULL UNIQUE,
    provider VARCHAR(50) NOT NULL,                 -- 'paystack', 'daraja', 'stripe'
    provider_reference VARCHAR(255),                -- provider's transaction/checkout id
    amount NUMERIC(12, 2) NOT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'KES',
    status VARCHAR(50) NOT NULL DEFAULT 'pending', -- pending, processing, success, failed, cancelled, expired
    booking_id INTEGER REFERENCES session_bookings(id) ON DELETE SET NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    phone_number VARCHAR(32),
    metadata JSONB,
    check_attempts INTEGER NOT NULL DEFAULT 0,     -- monitor checks with no final status
    failure_alert_sent_at TIMESTAMPTZ,              -- when admins were told about a stuck payment
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Migration for payment tables created before failure alerting existed.
ALTER TABLE payment_transactions ADD COLUMN IF NOT EXISTS check_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE payment_transactions ADD COLUMN IF NOT EXISTS failure_alert_sent_at TIMESTAMPTZ;

-- Prevent duplicate provider references for the same provider.
CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_transactions_provider_ref
    ON payment_transactions (provider, provider_reference)
    WHERE provider_reference IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_payment_transactions_booking
    ON payment_transactions (booking_id);

CREATE INDEX IF NOT EXISTS idx_payment_transactions_status
    ON payment_transactions (status);

CREATE INDEX IF NOT EXISTS idx_payment_transactions_user
    ON payment_transactions (user_id);

-- Webhook event audit log with replay protection via (provider, event_id).
CREATE TABLE IF NOT EXISTS payment_webhook_events (
    id SERIAL PRIMARY KEY,
    provider VARCHAR(50) NOT NULL,
    event_type VARCHAR(100),
    event_id VARCHAR(255),                        -- provider event id for replay protection
    payload JSONB NOT NULL,
    signature VARCHAR(512),
    verified BOOLEAN NOT NULL DEFAULT FALSE,
    processed BOOLEAN NOT NULL DEFAULT FALSE,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ,
    error TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_payment_webhook_events_provider_event
    ON payment_webhook_events (provider, event_id)
    WHERE event_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_payment_webhook_events_processed
    ON payment_webhook_events (processed);

-- Keep updated_at fresh on payment_transactions.
CREATE OR REPLACE FUNCTION mafo_set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_payment_transactions_updated_at ON payment_transactions;
CREATE TRIGGER trg_payment_transactions_updated_at
    BEFORE UPDATE ON payment_transactions
    FOR EACH ROW
    EXECUTE FUNCTION mafo_set_updated_at();
