-- Alice conversation persistence, migration 001.
-- Run only after provisioning the separate alice_conversations database and
-- the least-privilege alice_chat_app role. Execute as a migration owner with
-- CREATE privileges in this database; do not run automatically at app startup.
BEGIN;

CREATE SCHEMA alice_chat;
REVOKE ALL ON SCHEMA alice_chat FROM PUBLIC;
GRANT USAGE ON SCHEMA alice_chat TO alice_chat_app;

CREATE TABLE alice_chat.conversations (
    id UUID PRIMARY KEY,
    source TEXT NOT NULL CHECK (length(source) BETWEEN 1 AND 64),
    title TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'archived')),
    last_sequence BIGINT NOT NULL DEFAULT 0 CHECK (last_sequence >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per client turn. request_id is an idempotency key scoped to a
-- conversation. A processing lease prevents concurrent duplicate inference.
CREATE TABLE alice_chat.conversation_requests (
    conversation_id UUID NOT NULL
        REFERENCES alice_chat.conversations(id) ON DELETE RESTRICT,
    request_id UUID NOT NULL,
    payload_sha256 CHAR(64) NOT NULL
        CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    status TEXT NOT NULL DEFAULT 'processing'
        CHECK (status IN ('processing', 'completed', 'failed')),
    attempt_count INTEGER NOT NULL DEFAULT 1 CHECK (attempt_count > 0),
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (conversation_id, request_id),
    CHECK (
        (status = 'processing' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR
        (status <> 'processing' AND lease_token IS NULL AND lease_expires_at IS NULL)
    ),
    CHECK (
        (status = 'completed' AND completed_at IS NOT NULL AND error_code IS NULL)
        OR
        (status <> 'completed' AND completed_at IS NULL)
    )
);

CREATE TABLE alice_chat.messages (
    id UUID PRIMARY KEY,
    conversation_id UUID NOT NULL,
    request_id UUID NOT NULL,
    sequence BIGINT NOT NULL CHECK (sequence > 0),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL CHECK (length(content) > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    search_vector TSVECTOR GENERATED ALWAYS AS (
        to_tsvector('simple'::regconfig, content)
    ) STORED,
    CONSTRAINT messages_conversation_request_fk
        FOREIGN KEY (conversation_id, request_id)
        REFERENCES alice_chat.conversation_requests(conversation_id, request_id)
        ON DELETE RESTRICT,
    CONSTRAINT messages_conversation_sequence_uq
        UNIQUE (conversation_id, sequence),
    CONSTRAINT messages_request_role_uq
        UNIQUE (conversation_id, request_id, role)
);

CREATE TABLE alice_chat.conversation_summaries (
    conversation_id UUID NOT NULL
        REFERENCES alice_chat.conversations(id) ON DELETE RESTRICT,
    version INTEGER NOT NULL CHECK (version > 0),
    covers_through_sequence BIGINT NOT NULL CHECK (covers_through_sequence > 0),
    previous_version INTEGER,
    content TEXT NOT NULL CHECK (length(content) > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, version),
    CONSTRAINT summaries_covered_message_fk
        FOREIGN KEY (conversation_id, covers_through_sequence)
        REFERENCES alice_chat.messages(conversation_id, sequence)
        ON DELETE RESTRICT,
    CONSTRAINT summaries_previous_version_fk
        FOREIGN KEY (conversation_id, previous_version)
        REFERENCES alice_chat.conversation_summaries(conversation_id, version)
        ON DELETE RESTRICT,
    CHECK (
        (version = 1 AND previous_version IS NULL)
        OR
        (version > 1 AND previous_version = version - 1)
    )
);

-- Durable work queue for progressive summaries. Failed jobs remain inspectable
-- and retryable; they never replace or invalidate the latest valid summary.
CREATE TABLE alice_chat.summary_jobs (
    id UUID PRIMARY KEY,
    conversation_id UUID NOT NULL
        REFERENCES alice_chat.conversations(id) ON DELETE RESTRICT,
    base_summary_version INTEGER,
    from_sequence BIGINT NOT NULL CHECK (from_sequence > 0),
    through_sequence BIGINT NOT NULL CHECK (through_sequence >= from_sequence),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'failed', 'completed')),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    lease_token UUID,
    lease_expires_at TIMESTAMPTZ,
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    CONSTRAINT summary_jobs_base_version_fk
        FOREIGN KEY (conversation_id, base_summary_version)
        REFERENCES alice_chat.conversation_summaries(conversation_id, version)
        ON DELETE RESTRICT,
    CONSTRAINT summary_jobs_from_message_fk
        FOREIGN KEY (conversation_id, from_sequence)
        REFERENCES alice_chat.messages(conversation_id, sequence)
        ON DELETE RESTRICT,
    CONSTRAINT summary_jobs_through_message_fk
        FOREIGN KEY (conversation_id, through_sequence)
        REFERENCES alice_chat.messages(conversation_id, sequence)
        ON DELETE RESTRICT,
    CONSTRAINT summary_jobs_range_uq
        UNIQUE (conversation_id, from_sequence, through_sequence),
    CHECK (
        (status = 'running' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR
        (status <> 'running' AND lease_token IS NULL AND lease_expires_at IS NULL)
    ),
    CHECK (
        (status = 'completed' AND completed_at IS NOT NULL AND error_code IS NULL)
        OR
        (status <> 'completed' AND completed_at IS NULL)
    )
);

CREATE INDEX messages_conversation_sequence_idx
    ON alice_chat.messages (conversation_id, sequence DESC);
CREATE INDEX messages_search_vector_idx
    ON alice_chat.messages USING GIN (search_vector);
CREATE INDEX conversation_requests_status_lease_idx
    ON alice_chat.conversation_requests (status, lease_expires_at)
    WHERE status IN ('processing', 'failed');
CREATE INDEX conversation_summaries_latest_idx
    ON alice_chat.conversation_summaries (conversation_id, version DESC);
CREATE INDEX summary_jobs_pending_idx
    ON alice_chat.summary_jobs (created_at)
    WHERE status IN ('pending', 'failed');
CREATE INDEX summary_jobs_running_lease_idx
    ON alice_chat.summary_jobs (lease_expires_at)
    WHERE status = 'running';
CREATE UNIQUE INDEX summary_jobs_one_active_per_conversation_idx
    ON alice_chat.summary_jobs (conversation_id)
    WHERE status IN ('pending', 'running');

GRANT SELECT, INSERT, UPDATE
    ON alice_chat.conversations, alice_chat.conversation_requests,
       alice_chat.summary_jobs TO alice_chat_app;
-- Transcript messages and summary versions are append-only for the app role.
GRANT SELECT, INSERT
    ON alice_chat.messages, alice_chat.conversation_summaries TO alice_chat_app;

COMMIT;
