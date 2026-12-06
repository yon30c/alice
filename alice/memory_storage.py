"""Trusted local storage target for Cognee's native graph and vector adapters."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MemoryStorageTarget:
    graph_provider: str
    graph_handler: str
    vector_provider: str
    vector_handler: str
    system_root_directory: str
    data_root_directory: str
