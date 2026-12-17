"""Ordered, advisory-locked migrations for Alice's conversation database."""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path

from psycopg import AsyncConnection
from psycopg.rows import dict_row

logger = logging.getLogger(__name__)

MIGRATION_FILES = (
    "001_initial_schema.sql",
    "002_telegram_state.sql",
    "003_work_manager.sql",
    "004_telegram_work_outbox.sql",
    "005_context_engine.sql",
    "006_remove_background_work.sql",
)
LOCK_KEY = 7_104_202_612


class MigrationError(RuntimeError):
    """Raised when the conversation schema cannot be migrated safely."""


def _migration_sql(path: Path) -> str:
    sql = path.read_text(encoding="utf-8").strip()
    sql = re.sub(r"^\s*BEGIN\s*;\s*$", "", sql, flags=re.IGNORECASE | re.MULTILINE)
    sql = re.sub(r"^\s*COMMIT\s*;\s*$", "", sql, flags=re.IGNORECASE | re.MULTILINE)
    if not sql:
        raise MigrationError(f"Migration is empty: {path.name}")
    return sql


async def _schema_state(connection: AsyncConnection) -> dict[str, bool]:
    cursor = await connection.execute(
        """
        SELECT
            to_regclass('alice_chat') IS NOT NULL AS schema_exists,
            EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'alice_context') AS context_schema,
            to_regclass('alice_context.checkpoints') IS NOT NULL AS context_checkpoints,
            to_regclass('alice_context.checkpoint_heads') IS NOT NULL AS context_checkpoint_heads,
            to_regclass('alice_chat.conversations') IS NOT NULL AS conversations,
            to_regclass('alice_chat.conversation_requests') IS NOT NULL AS requests,
            to_regclass('alice_chat.messages') IS NOT NULL AS messages,
            to_regclass('alice_chat.conversation_summaries') IS NOT NULL AS summaries,
            to_regclass('alice_chat.summary_jobs') IS NOT NULL AS summary_jobs,
            to_regclass('alice_chat.telegram_state') IS NOT NULL AS telegram_state,
            to_regclass('alice_chat.conversation_work') IS NOT NULL AS conversation_work,
            to_regclass('alice_chat.telegram_work_outbox') IS NOT NULL AS telegram_work_outbox,
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'alice_chat' AND table_name = 'messages'
                  AND column_name = 'message_type'
            ) AS message_type,
            EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'alice_chat' AND table_name = 'conversation_requests'
                  AND column_name = 'resumes_request_id'
            ) AS resumes_request_id
        """
    )
    row = await cursor.fetchone()
    return dict(row)


def _migration_present(version: str, state: dict[str, bool]) -> tuple[bool, bool]:
    if version == "006_remove_background_work.sql":
        retired = (
            "summaries",
            "summary_jobs",
            "conversation_work",
            "telegram_work_outbox",
            "resumes_request_id",
        )
        present = [state[key] for key in retired]
        if not any(present):
            return True, False
        if all(present):
            return False, False
        return False, True

    signatures = {
        "001_initial_schema.sql": (
            ("conversations", "requests", "messages", "summaries", "summary_jobs"),
        ),
        "002_telegram_state.sql": (("telegram_state",),),
        "003_work_manager.sql": (
            ("conversation_work", "message_type", "resumes_request_id"),
        ),
        "004_telegram_work_outbox.sql": (("telegram_work_outbox",),),
        "005_context_engine.sql": (("context_schema", "context_checkpoints", "context_checkpoint_heads"),),
    }
    groups = signatures[version]
    keys = groups[0]
    present = [state[key] for key in keys]
    partial = any(present)
    if version == "001_initial_schema.sql":
        partial = partial or state["schema_exists"]
    return all(present), partial


async def run_conversation_migrations(database_url: str) -> None:
    """Apply pending migrations, or safely baseline a previously migrated database."""
    if not database_url:
        raise MigrationError(
            "ALICE_CONVERSATIONS_MIGRATION_DATABASE_URL is required when automatic migrations are enabled."
        )

    migration_dir = Path(__file__).resolve().parent.parent / "migrations" / "conversations"
    async with await AsyncConnection.connect(
        database_url, autocommit=True, row_factory=dict_row
    ) as connection:
        await connection.execute("SELECT pg_advisory_lock(%s)", (LOCK_KEY,))
        try:
            await connection.execute(
                """
                CREATE TABLE IF NOT EXISTS public.alice_schema_migrations (
                    version TEXT PRIMARY KEY,
                    checksum CHAR(64) NOT NULL,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            state = await _schema_state(connection)
            for filename in MIGRATION_FILES:
                path = migration_dir / filename
                if not path.is_file():
                    raise MigrationError(f"Migration file is missing: {filename}")
                sql = _migration_sql(path)
                checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
                cursor = await connection.execute(
                    "SELECT checksum FROM public.alice_schema_migrations WHERE version = %s",
                    (filename,),
                )
                recorded = await cursor.fetchone()
                if recorded is not None:
                    if recorded["checksum"].strip() != checksum:
                        raise MigrationError(
                            f"Applied migration was modified: {filename}; refusing to continue."
                        )
                    continue

                present, partial = _migration_present(filename, state)
                if present:
                    async with connection.transaction():
                        await connection.execute(
                            """
                            INSERT INTO public.alice_schema_migrations (version, checksum)
                            VALUES (%s, %s)
                            ON CONFLICT (version) DO NOTHING
                            """,
                            (filename, checksum),
                        )
                    logger.info("Alice conversation migration baselined: %s", filename)
                    continue
                if partial:
                    raise MigrationError(
                        f"Conversation schema is partially migrated at {filename}; "
                        "automatic migration stopped without modifying it."
                    )

                async with connection.transaction():
                    await connection.execute(sql)
                    await connection.execute(
                        """
                        INSERT INTO public.alice_schema_migrations (version, checksum)
                        VALUES (%s, %s)
                        """,
                        (filename, checksum),
                    )
                state = await _schema_state(connection)
                logger.info("Alice conversation migration applied: %s", filename)
        finally:
            await connection.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
