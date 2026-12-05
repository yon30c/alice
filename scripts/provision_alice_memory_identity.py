#!/usr/bin/env python3
"""Explicitly provision or verify Alice's one non-login Cognee identity.

This command never runs migrations, creates datasets, changes ACLs, or modifies
host storage. --check is read-only; --create creates only the missing Cognee
User row through Cognee's public create_user() API.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class ProvisioningError(RuntimeError):
    """A safe, operator-actionable provisioning failure."""


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value or value != value.strip():
        raise ProvisioningError(f"Required setting {name} is missing or invalid.")
    return value


def _load_and_validate_environment():
    env_file_value = os.environ.get("COGNEE_ENV_FILE", "")
    if not env_file_value or env_file_value != env_file_value.strip():
        raise ProvisioningError("Set COGNEE_ENV_FILE to Alice's private Cognee environment file.")
    env_file = Path(env_file_value).expanduser()
    if not env_file.is_absolute() or not env_file.is_file():
        raise ProvisioningError("COGNEE_ENV_FILE must name an existing absolute file.")

    # Cognee loads this exact file at import time, with file values taking precedence.
    import cognee  # noqa: F401
    from cognee.shared.env_file import resolve_env_file

    resolved_env_file = resolve_env_file()
    if resolved_env_file is None or Path(resolved_env_file) != env_file.resolve():
        raise ProvisioningError("Cognee did not load the explicitly selected environment file.")

    if os.environ.get("DB_PROVIDER", "").lower() != "postgres":
        raise ProvisioningError("Alice's Cognee relational provider must be PostgreSQL.")
    if os.environ.get("ENABLE_BACKEND_ACCESS_CONTROL", "").lower() not in {"true", "1", "yes"}:
        raise ProvisioningError("ENABLE_BACKEND_ACCESS_CONTROL must be explicitly enabled.")
    if os.environ.get("ENABLE_AUTO_MIGRATIONS", "").lower() not in {"false", "0", "no"}:
        raise ProvisioningError(
            "Set ENABLE_AUTO_MIGRATIONS=false; this command never runs migrations."
        )

    # Pin provisioning to the approved production PostgreSQL target. This allowlist
    # prevents accidental creation in the disposable :55432 smoke database.
    production_db = {
        "DB_HOST": {"127.0.0.1", "localhost"},
        "DB_PORT": {"5432"},
        "DB_NAME": {"alice"},
        "DB_USERNAME": {"alice_app"},
    }
    for setting, allowed in production_db.items():
        if os.environ.get(setting, "") not in allowed:
            raise ProvisioningError(
                f"{setting} does not identify the approved production database."
            )

    if (
        os.environ.get("LLM_PROVIDER", "").lower() != "ollama"
        or os.environ.get("EMBEDDING_PROVIDER", "").lower() != "ollama"
    ):
        raise ProvisioningError("Alice's Cognee LLM and embedding providers must both be Ollama.")

    for setting in ("LLM_ENDPOINT", "EMBEDDING_ENDPOINT"):
        endpoint = urlsplit(_required(setting))
        if (
            endpoint.scheme != "http"
            or endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}
            or endpoint.port != 11434
        ):
            raise ProvisioningError(f"{setting} must point to the local Ollama service.")

    from alice.cognee_native import configure_native_cognee
    from alice.memory_storage import MemoryStorageTarget

    system_root = _required("SYSTEM_ROOT_DIRECTORY")
    data_root = _required("DATA_ROOT_DIRECTORY")
    production_root = Path("/srv/alice/cognee").resolve()
    for setting, value in (
        ("SYSTEM_ROOT_DIRECTORY", system_root),
        ("DATA_ROOT_DIRECTORY", data_root),
    ):
        try:
            Path(value).resolve(strict=True).relative_to(production_root)
        except (OSError, ValueError):
            raise ProvisioningError(
                f"{setting} must be an existing directory inside /srv/alice/cognee."
            ) from None
    storage = MemoryStorageTarget(
        graph_provider="ladybug",
        graph_handler="ladybug",
        vector_provider="lancedb",
        vector_handler="lancedb",
        system_root_directory=system_root,
        data_root_directory=data_root,
    )
    configure_native_cognee(storage)

    email = _required("ALICE_COGNEE_USER_EMAIL").lower()
    if "@" not in email or not email.endswith(".invalid"):
        raise ProvisioningError(
            "ALICE_COGNEE_USER_EMAIL must be a reserved, non-deliverable .invalid address."
        )
    return email


def _validate_user(user, email: str) -> UUID:
    user_id = getattr(user, "id", None)
    try:
        user_id = UUID(str(user_id))
    except (TypeError, ValueError):
        raise ProvisioningError("Cognee returned an invalid Alice user identifier.") from None

    if (
        getattr(user, "email", None) != email
        or getattr(user, "is_active", None) is not True
        or getattr(user, "is_verified", None) is not True
        or getattr(user, "is_superuser", None) is not False
        or getattr(user, "parent_user_id", None) is not None
    ):
        raise ProvisioningError(
            "The reserved Alice Cognee identity exists but violates its single-user policy."
        )

    roles = getattr(user, "roles", ()) or ()
    if any(str(getattr(role, "name", "")).lower() == "admin" for role in roles):
        raise ProvisioningError("The reserved Alice Cognee identity has an admin role.")
    return user_id


async def provision_or_check(*, create: bool) -> UUID:
    email = _load_and_validate_environment()
    configured_id = os.environ.get("ALICE_MEMORY_USER_ID", "").strip()
    if configured_id:
        try:
            configured_uuid = UUID(configured_id)
        except ValueError:
            raise ProvisioningError("ALICE_MEMORY_USER_ID is not a valid UUID.") from None
    else:
        configured_uuid = None

    from cognee.modules.users.methods.create_user import create_user
    from cognee.modules.users.methods.get_user import get_user
    from cognee.modules.users.methods.get_user_by_email import get_user_by_email

    user = await get_user_by_email(email)
    if user is None:
        if not create:
            raise ProvisioningError(
                "Alice's Cognee identity does not exist. Review the environment, "
                "then rerun with --create."
            )
        if configured_uuid is not None:
            raise ProvisioningError(
                "ALICE_MEMORY_USER_ID is set, but its reserved email has no matching Cognee user."
            )
        # Cognee stores its non-login sentinel for password=None; no password or API key is created.
        await create_user(
            email=email,
            password=None,
            is_superuser=False,
            is_active=True,
            is_verified=True,
            auto_login=False,
            parent_user_id=None,
        )
        user = await get_user_by_email(email)
        if user is None:
            raise ProvisioningError("Cognee did not persist the newly created Alice identity.")

    user_id = _validate_user(user, email)
    if configured_uuid is not None and configured_uuid != user_id:
        raise ProvisioningError(
            "ALICE_MEMORY_USER_ID does not match the Cognee user at the reserved Alice email."
        )
    if not create and configured_uuid is None:
        raise ProvisioningError(
            "ALICE_MEMORY_USER_ID is not configured; use --create first, "
            "then set the returned UUID."
        )

    # Re-read by UUID so the output is based on Cognee's canonical identity lookup.
    verified = await get_user(user_id)
    if _validate_user(verified, email) != user_id:
        raise ProvisioningError("Cognee's UUID and email lookups returned different identities.")
    return user_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check", action="store_true", help="verify the configured identity; no writes"
    )
    mode.add_argument(
        "--create", action="store_true", help="create the missing identity if necessary"
    )
    args = parser.parse_args()

    try:
        user_id = asyncio.run(provision_or_check(create=args.create))
    except ProvisioningError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        # Do not print exception text: database errors can contain connection details.
        print(f"FAIL: Cognee identity operation raised {type(error).__name__}.", file=sys.stderr)
        print(
            "Check the database/schema and Cognee logs locally; no migration was attempted.",
            file=sys.stderr,
        )
        return 1

    print("PASS: Alice's non-superuser Cognee identity is valid.")
    print(f"Cognee user UUID: {user_id}")
    if args.create and not os.environ.get("ALICE_MEMORY_USER_ID", "").strip():
        print(
            "Add this line to the private Cognee environment file: "
            f"ALICE_MEMORY_USER_ID={user_id}"
        )
    print("No dataset, ACL, migration, server, or host-storage operation was performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
