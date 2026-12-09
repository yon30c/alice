"""Rebuild Mem0's lexical payload field without changing vectors or memory IDs."""

from __future__ import annotations

import argparse
import os

import psycopg

from alice.lexical import normalize_lexical_text


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Normalize existing public.alice_memories payload text_lemmatized "
            "fields for Alice's language-neutral PostgreSQL FTS search."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write the normalized fields. Without this flag, perform a read-only dry run.",
    )
    args = parser.parse_args()

    database_url = os.environ.get("MEM0_DATABASE_URL")
    if not database_url:
        parser.error("MEM0_DATABASE_URL must be supplied through the private service environment.")

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, payload->>'data', payload->>'text_lemmatized'
                FROM public.alice_memories
                WHERE payload->>'data' IS NOT NULL
                """
            )
            rows = cursor.fetchall()

            updates = [
                (memory_id, normalize_lexical_text(memory_text))
                for memory_id, memory_text, current_value in rows
                if normalize_lexical_text(memory_text) != (current_value or "")
            ]

            print(f"Memories scanned: {len(rows)}")
            print(f"Lexical fields requiring normalization: {len(updates)}")

            if not args.apply:
                print("Dry run only. Back up the Mem0 database before rerunning with --apply.")
                connection.rollback()
                return 0

            for memory_id, normalized_text in updates:
                cursor.execute(
                    """
                    UPDATE public.alice_memories
                    SET payload = jsonb_set(
                        payload,
                        '{text_lemmatized}',
                        to_jsonb(%s::text),
                        true
                    )
                    WHERE id = %s
                    """,
                    (normalized_text, memory_id),
                )

        connection.commit()

    print(f"Lexical fields updated: {len(updates)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
