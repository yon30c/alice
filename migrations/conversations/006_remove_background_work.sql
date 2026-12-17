-- Remove the retired incremental-summary and background-work subsystems.
-- Canonical conversations, requests, messages, search indexes, and Telegram offsets remain.
BEGIN;

-- Leave interrupted background requests in a terminal state before removing their state.
UPDATE alice_chat.conversation_requests AS request
SET status = 'failed',
    lease_token = NULL,
    lease_expires_at = NULL,
    error_code = 'background_work_removed',
    updated_at = now()
WHERE request.status = 'processing'
  AND EXISTS (
      SELECT 1
      FROM alice_chat.conversation_work AS work
      WHERE work.conversation_id = request.conversation_id
        AND work.request_id = request.request_id
  );

UPDATE alice_chat.conversation_requests
SET status = 'failed',
    error_code = 'background_work_removed',
    updated_at = now()
WHERE status = 'waiting';

DROP TABLE IF EXISTS alice_chat.telegram_work_outbox;
DROP TABLE IF EXISTS alice_chat.conversation_work;
DROP TABLE IF EXISTS alice_chat.summary_jobs;
DROP TABLE IF EXISTS alice_chat.conversation_summaries;

ALTER TABLE alice_chat.conversation_requests
    DROP CONSTRAINT IF EXISTS conversation_requests_resumes_fk,
    DROP CONSTRAINT IF EXISTS conversation_requests_not_self_resuming_check,
    DROP COLUMN IF EXISTS resumes_request_id,
    DROP CONSTRAINT IF EXISTS conversation_requests_status_check;

ALTER TABLE alice_chat.conversation_requests
    ADD CONSTRAINT conversation_requests_status_check
    CHECK (status IN ('processing', 'completed', 'failed'));

COMMIT;
