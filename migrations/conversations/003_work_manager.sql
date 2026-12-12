-- Alice Work Manager, migration 003.
-- Applied automatically by Alice's startup migration runner after migrations 001 and 002.
-- This migration changes the canonical transcript/request schema; it is never
-- applied automatically by application startup.
BEGIN;

-- A request may wait for user clarification without retaining an active lease.
ALTER TABLE alice_chat.conversation_requests
    DROP CONSTRAINT IF EXISTS conversation_requests_status_check;

ALTER TABLE alice_chat.conversation_requests
    ADD CONSTRAINT conversation_requests_status_check
    CHECK (status IN ('processing', 'waiting', 'completed', 'failed'));

-- Link a clarification request to the original request whose work it resumes.
ALTER TABLE alice_chat.conversation_requests
    ADD COLUMN resumes_request_id UUID,
    ADD CONSTRAINT conversation_requests_not_self_resuming_check
        CHECK (resumes_request_id IS NULL OR resumes_request_id <> request_id),
    ADD CONSTRAINT conversation_requests_resumes_fk
        FOREIGN KEY (conversation_id, resumes_request_id)
        REFERENCES alice_chat.conversation_requests (conversation_id, request_id)
        ON DELETE RESTRICT;

-- Keep the standard OpenAI-compatible role and add a separate semantic type.
ALTER TABLE alice_chat.messages
    ADD COLUMN message_type TEXT;

UPDATE alice_chat.messages
SET message_type = CASE
    WHEN role = 'user' THEN 'user'
    WHEN role = 'assistant' THEN 'assistant_final'
END;

ALTER TABLE alice_chat.messages
    ALTER COLUMN message_type SET NOT NULL,
    ADD CONSTRAINT messages_role_type_check
        CHECK (
            (role = 'user' AND message_type = 'user')
            OR
            (role = 'assistant' AND message_type IN ('assistant_progress', 'assistant_final'))
        );

-- Replace the old one-assistant-message-per-request constraint:
-- user and final remain unique; progress messages may be multiple.
ALTER TABLE alice_chat.messages
    DROP CONSTRAINT messages_request_role_uq;

CREATE UNIQUE INDEX messages_request_user_uq
    ON alice_chat.messages (conversation_id, request_id)
    WHERE message_type = 'user';

CREATE UNIQUE INDEX messages_request_final_uq
    ON alice_chat.messages (conversation_id, request_id)
    WHERE message_type = 'assistant_final';

-- One compact work-state row per original request.
CREATE TABLE alice_chat.conversation_work (
    conversation_id UUID NOT NULL,
    request_id UUID NOT NULL,
    objective TEXT NOT NULL CHECK (length(objective) > 0),
    work_state JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(work_state) = 'object'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, request_id),
    CONSTRAINT conversation_work_request_fk
        FOREIGN KEY (conversation_id, request_id)
        REFERENCES alice_chat.conversation_requests (conversation_id, request_id)
        ON DELETE RESTRICT
);

GRANT SELECT, INSERT, UPDATE
    ON alice_chat.conversation_work TO alice_chat_app;

COMMIT;
