"""Trusted, immutable identity context for Alice's memory boundary.

This module contains contracts only. It performs no I/O, imports no Cognee
runtime, and does not authorize a memory operation by itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class MemoryIdentityContext:
    """Server-created selectors for one personal-memory request.

    Instances must be constructed by trusted Alice authentication/session code.
    Never deserialize this object directly from an HTTP body, model arguments,
    retrieved memory, or user-editable metadata.
    """

    human_user_id: UUID
    tenant_id: UUID
    service_user_id: UUID
    dataset_id: UUID
    request_id: UUID

    def __post_init__(self) -> None:
        for field_name in (
            "human_user_id",
            "tenant_id",
            "service_user_id",
            "dataset_id",
            "request_id",
        ):
            if not isinstance(getattr(self, field_name), UUID):
                raise TypeError(f"{field_name} must be a UUID")

        if self.human_user_id == self.service_user_id:
            raise ValueError("human and service identities must be distinct")
