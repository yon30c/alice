-- Telegram long-polling state for Alice's existing conversation database.
-- Apply manually after migration 001; never run automatically at application startup.
BEGIN;

CREATE TABLE alice_chat.telegram_state (
    singleton SMALLINT PRIMARY KEY DEFAULT 1 CHECK (singleton = 1),
    next_update_offset BIGINT NOT NULL DEFAULT 0 CHECK (next_update_offset >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO alice_chat.telegram_state (singleton, next_update_offset)
VALUES (1, 0);

GRANT SELECT, INSERT, UPDATE
    ON alice_chat.telegram_state TO alice_chat_app;

COMMIT;
