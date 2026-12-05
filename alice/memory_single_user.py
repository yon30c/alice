"""Single-user Cognee identity for Alice's personal memory.

The Cognee user ID is trusted process configuration, never model or HTTP input.
Alice's API authentication is handled independently by the HTTP application.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from .memory_paths import validate_memory_root
from .memory_storage import MemoryStorageTarget


class AliceMemoryIdentityError(RuntimeError):
    """Alice's configured Cognee identity or storage roots are invalid."""


@dataclass(frozen=True, slots=True)
class AliceMemoryIdentity:
    user_id: UUID
    storage: MemoryStorageTarget


def _read_uuid(name: str) -> UUID:
    value = os.environ.get(name, "")
    if not value or value != value.strip():
        raise AliceMemoryIdentityError(f"Required setting {name} is missing or invalid.")
    try:
        return UUID(value)
    except ValueError:
        raise AliceMemoryIdentityError(f"Required setting {name} is missing or invalid.") from None


def _read_reserved_email() -> str:
    value = os.environ.get("ALICE_COGNEE_USER_EMAIL", "")
    email = value.lower()
    if (
        not value
        or value != value.strip()
        or "@" not in email
        or not email.endswith(".invalid")
    ):
        raise AliceMemoryIdentityError(
            "ALICE_COGNEE_USER_EMAIL must be a reserved non-deliverable address."
        )
    return email


def _read_root(name: str) -> str:
    value = os.environ.get(name, "")
    if not value or value != value.strip():
        raise AliceMemoryIdentityError(f"Required setting {name} is missing or invalid.")
    path = Path(value)
    if not path.is_absolute():
        raise AliceMemoryIdentityError(f"Required setting {name} must be absolute.")
    try:
        return str(validate_memory_root(path))
    except (OSError, RuntimeError, ValueError):
        raise AliceMemoryIdentityError(
            f"Required setting {name} is not a safe directory."
        ) from None


def resolve_alice_memory_identity() -> AliceMemoryIdentity:
    """Resolve Alice's one Cognee user and fixed local storage target."""
    user_id = _read_uuid("ALICE_MEMORY_USER_ID")
    system_root = Path(_read_root("SYSTEM_ROOT_DIRECTORY"))
    data_root = Path(_read_root("DATA_ROOT_DIRECTORY"))
    if (
        system_root == data_root
        or system_root in data_root.parents
        or data_root in system_root.parents
    ):
        raise AliceMemoryIdentityError("Cognee data and system roots must be separate.")

    return AliceMemoryIdentity(
        user_id=user_id,
        storage=MemoryStorageTarget(
            graph_provider="ladybug",
            graph_handler="ladybug",
            vector_provider="lancedb",
            vector_handler="lancedb",
            system_root_directory=str(system_root),
            data_root_directory=str(data_root),
        ),
    )


async def load_alice_cognee_user(identity: AliceMemoryIdentity) -> Any:
    """Load the exact configured Cognee user; never use its default-user fallback."""
    if not isinstance(identity, AliceMemoryIdentity):
        raise TypeError("A resolved Alice memory identity is required.")

    expected_email = _read_reserved_email()

    try:
        from .cognee_native import configure_native_cognee

        configure_native_cognee(identity.storage)
        from cognee.modules.users.methods.get_user import get_user

        user = await get_user(identity.user_id)
    except Exception:
        raise AliceMemoryIdentityError(
            "Alice's configured Cognee user could not be loaded."
        ) from None

    actual_email = getattr(user, "email", None)
    roles = getattr(user, "roles", ()) or ()
    has_admin_role = any(
        str(getattr(role, "name", "")).lower() == "admin"
        for role in roles
    )
    if (
        getattr(user, "id", None) != identity.user_id
        or not isinstance(actual_email, str)
        or actual_email.lower() != expected_email
        or getattr(user, "is_active", None) is not True
        or getattr(user, "is_verified", None) is not True
        or getattr(user, "is_superuser", None) is not False
        or getattr(user, "parent_user_id", None) is not None
        or has_admin_role
    ):
        raise AliceMemoryIdentityError(
            "Alice's Cognee user is inactive, privileged, parented, or its "
            "UUID/email does not match the reserved configuration."
        )
    return user
