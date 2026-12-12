-- Alice durable Telegram delivery for completed background work.
-- Run manually against alice_conversations after migrations 001, 002, and 003.
BEGIN;

CREATE TABLE alice_chat.telegram_work_outbox (
    id UUID PRIMARY KEY,
    conversation_id UUID NOT NULL,
    request_id UUID NOT NULL,
    chat_id BIGINT NOT NULL,
    content TEXT NOT NULL CHECK (length(content) > 0),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'delivering', 'delivered')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    delivered_at TIMESTAMPTZ,
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT telegram_work_outbox_request_fk
        FOREIGN KEY (conversation_id, request_id)
        REFERENCES alice_chat.conversation_work (conversation_id, request_id)
        ON DELETE RESTRICT,
    CONSTRAINT telegram_work_outbox_request_uq UNIQUE (conversation_id, request_id),
    CONSTRAINT telegram_work_outbox_lease_check CHECK (
        (status = 'delivering' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR
        (status <> 'delivering' AND lease_token IS NULL AND lease_expires_at IS NULL)
    ),
    CONSTRAINT telegram_work_outbox_delivered_check CHECK (
        (status = 'delivered' AND delivered_at IS NOT NULL)
        OR
        (status <> 'delivered' AND delivered_at IS NULL)
    )
);

CREATE INDEX telegram_work_outbox_pending_idx
    ON alice_chat.telegram_work_outbox (available_at, created_at)
    WHERE status = 'pending';

CREATE INDEX telegram_work_outbox_expired_lease_idx
    ON alice_chat.telegram_work_outbox (lease_expires_at)
    WHERE status = 'delivering';

GRANT SELECT, INSERT, UPDATE ON alice_chat.telegram_work_outbox TO alice_chat_app;

COMMIT;
