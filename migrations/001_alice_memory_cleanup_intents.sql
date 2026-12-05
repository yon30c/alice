-- Alice-owned durable cleanup intent journal.
-- Operator-controlled migration only. Never run from Alice's runtime.
-- Execute in the same PostgreSQL schema configured for Cognee (normally public).
-- The runtime role must be granted DML separately after reviewing its exact role name.
-- No FK is intentional: intents must survive deletion of Cognee datasets/data.

CREATE TABLE public.alice_memory_cleanup_intents (
    operation_id UUID PRIMARY KEY,
    owner_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    dataset_id UUID NOT NULL,
    operation_kind TEXT NOT NULL
        CHECK (operation_kind IN ('forget_item', 'replace_merge', 'delete_dataset')),
    phase TEXT NOT NULL
        CHECK (phase IN (
            'prepared',
            'source_deletion_started',
            'source_deleted',
            'evidence_reconciled',
            'routing_removed',
            'auxiliary_removed',
            'cognee_delete_returned',
            'files_verified',
            'completed'
        )),
    status TEXT NOT NULL
        CHECK (status IN ('pending', 'completed', 'blocked')),
    source_snapshot JSONB NOT NULL
        CHECK (jsonb_typeof(source_snapshot) = 'object'),
    storage_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(storage_snapshot) = 'object'),
    revision BIGINT NOT NULL DEFAULT 0 CHECK (revision >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_error TEXT,
    CONSTRAINT alice_memory_cleanup_intents_completed_consistent
        CHECK ((status = 'completed') = (phase = 'completed'))
);

CREATE UNIQUE INDEX alice_memory_cleanup_intents_one_pending_per_dataset
    ON public.alice_memory_cleanup_intents (owner_id, tenant_id, dataset_id)
    WHERE status = 'pending';

CREATE INDEX alice_memory_cleanup_intents_pending_lookup
    ON public.alice_memory_cleanup_intents (owner_id, tenant_id, status, created_at);

REVOKE ALL ON TABLE public.alice_memory_cleanup_intents FROM PUBLIC;
