"""Read-only reconciliation of one Alice-owned Cognee graph/vector dataset.

This audit compares graph provenance with the exact LanceDB point IDs Cognee's
pinned provenance planner expects. It never deletes, rewrites, compacts, or
re-embeds data. Unknown collections and unsupported metadata remain explicitly
unclassified instead of being treated as safe to prune.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID



_COLLECTION_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}\Z")
_SAMPLE_LIMIT = 25


@asynccontextmanager
async def _operation_guard(already_held: bool):
    """Allow recovery to audit while holding the gateway's operation lock."""
    if already_held:
        yield
    else:
        from .memory_gateway import _memory_operation_guard

        async with _memory_operation_guard():
            yield


def _sample(values: set[str]) -> list[str]:
    return sorted(values)[:_SAMPLE_LIMIT]


def _source_ref_findings(
    refs_by_artifact: dict[Any, list[str]],
    *,
    dataset_id: UUID,
    source_ids: set[str],
    parse_source_ref_key: Any,
) -> tuple[dict[str, int], list[str]]:
    represented: dict[str, int] = {}
    invalid: list[str] = []
    for refs in refs_by_artifact.values():
        if not isinstance(refs, list):
            invalid.append("non_list_source_refs")
            continue
        for source_ref in refs:
            try:
                parsed = parse_source_ref_key(source_ref)
            except Exception:
                invalid.append("malformed_source_ref")
                continue
            data_id = str(parsed.data_id)
            if parsed.dataset_id != dataset_id or data_id not in source_ids:
                invalid.append("source_ref_outside_authoritative_inventory")
                continue
            represented[data_id] = represented.get(data_id, 0) + 1
    return represented, invalid


async def inspect_dataset_derived_consistency(
    dataset_ref: str | UUID,
    *,
    _operation_lock_held: bool = False,
) -> dict[str, Any]:
    """Compare PostgreSQL source IDs, graph provenance, and LanceDB point IDs."""
    from .memory_gateway import (
        MemoryGatewayError,
        _authorize_dataset,
        _authorize_owner,
    )
    from .memory_recovery import _inspect_dataset_recovery_sync

    async with _operation_guard(_operation_lock_held):
        initial = await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_ref)
        if initial.get("recovery") != "rebuild_available":
            return {
                "status": "blocked",
                **initial,
                "reconciliation": "scope_or_source_preflight_failed",
                "message": (
                    "La auditoría no abrió los almacenes porque la verificación "
                    "de identidad, permisos, rutas o fuentes no permite continuar."
                ),
            }

        dataset_id = UUID(initial["dataset_id"])
        _owner_authorized, user = await _authorize_owner()
        dataset_authorized = await _authorize_dataset(dataset_id)
        if (
            dataset_authorized.context.dataset_id != dataset_id
            or dataset_authorized.authorization.dataset_id != dataset_id
        ):
            raise MemoryGatewayError("The dataset authorization scope changed.")

        try:
            # Cognee imports are deferred until the guard and exact scopes pass.
            from cognee.infrastructure.databases.provenance.source_refs import (
                parse_source_ref_key,
            )
            from cognee.context_global_variables import set_database_global_context_variables
            from cognee.infrastructure.databases.cache.config import get_cache_config
            from cognee.infrastructure.databases.provenance.markers import (
                stores_provenance_in_graph,
            )
            from cognee.infrastructure.databases.unified import get_unified_engine
            from cognee.infrastructure.locks import dataset_lock
            from cognee.modules.engine.utils import generate_node_id

            async with dataset_lock(dataset_id):
                locked = await asyncio.to_thread(
                    _inspect_dataset_recovery_sync, dataset_id
                )
                if locked.get("recovery") != "rebuild_available":
                    return {
                        "status": "blocked",
                        **locked,
                        "reconciliation": "scope_or_source_preflight_changed",
                        "message": (
                            "La auditoría no comenzó porque la verificación del "
                            "dataset cambió antes de adquirir su bloqueo."
                        ),
                    }

                locked_owner_authorized, locked_user = await _authorize_owner()
                locked_dataset_authorized = await _authorize_dataset(dataset_id)
                if (
                    locked_user.id != user.id
                    or locked_owner_authorized.context.tenant_id
                    != _owner_authorized.context.tenant_id
                    or locked_dataset_authorized.context.dataset_id != dataset_id
                    or locked_dataset_authorized.authorization.dataset_id != dataset_id
                    or locked_dataset_authorized.context.service_user_id != user.id
                    or locked_dataset_authorized.context.tenant_id
                    != _owner_authorized.context.tenant_id
                ):
                    return {
                        "status": "blocked",
                        **locked,
                        "reconciliation": "authorization_changed_under_dataset_lock",
                        "message": (
                            "La auditoría se detuvo porque la identidad o el alcance "
                            "del dataset cambió mientras esperaba su bloqueo."
                        ),
                    }

                components = locked.get("components", {})
                if (
                    components.get("ladybug_store") != "present"
                    or components.get("lancedb_store") != "present"
                ):
                    return {
                        "status": "incomplete",
                        **locked,
                        "reconciliation": "derived_store_missing",
                        "message": (
                            "Falta al menos uno de los almacenes derivados. "
                            "No se abrieron ni se modificaron."
                        ),
                    }

                if get_cache_config().shared_ladybug_lock:
                    raise MemoryGatewayError(
                        "Ladybug subprocess/shared-lock mode is disabled."
                    )

                async with set_database_global_context_variables(dataset_id, user.id):
                    unified = await get_unified_engine()
                    if not unified.supports_graph_provenance_delete():
                        raise MemoryGatewayError(
                            "The active graph/vector engine lacks scoped provenance support."
                        )

                    graph_handle = unified.graph
                    vector_handle = unified.vector
                    graph_resolver = getattr(graph_handle, "_engine", None)
                    vector_resolver = getattr(vector_handle, "_engine", None)
                    if not callable(graph_resolver) or not callable(vector_resolver):
                        raise MemoryGatewayError(
                            "Cognee did not expose the reviewed embedded engine handles."
                        )
                    graph = graph_resolver()
                    vector = vector_resolver()

                    if (
                        type(graph).__name__ != "LadybugAdapter"
                        or type(graph).__module__
                        != "cognee.infrastructure.databases.graph.ladybug.adapter"
                        or type(vector).__name__ != "LanceDBAdapter"
                        or type(vector).__module__
                        != "cognee.infrastructure.databases.vector.lancedb.LanceDBAdapter"
                    ):
                        raise MemoryGatewayError(
                            "The active graph/vector adapters differ from the reviewed backends."
                        )

                    if not await stores_provenance_in_graph(graph):
                        raise MemoryGatewayError(
                            "The graph provenance marker/version is missing or invalid."
                        )

                    graph_methods = (
                        "find_node_source_refs_by_dataset",
                        "find_edge_source_refs_by_dataset",
                        "get_node_delete_data",
                        "get_edge_delete_data",
                    )
                    vector_methods = ("get_collection_names", "get_data_point_ids")
                    if any(not callable(getattr(graph, name, None)) for name in graph_methods):
                        raise MemoryGatewayError(
                            "The graph adapter lacks the reviewed provenance inspection methods."
                        )
                    if any(not callable(getattr(vector, name, None)) for name in vector_methods):
                        raise MemoryGatewayError(
                            "The vector adapter lacks the reviewed read-only inventory methods."
                        )

                    source_ids = set(
                        locked.get("source_reconciliation", {}).get("source_item_ids", [])
                    )
                    node_refs = await graph.find_node_source_refs_by_dataset(str(dataset_id))
                    edge_refs = await graph.find_edge_source_refs_by_dataset(str(dataset_id))
                    node_data = await graph.get_node_delete_data(list(node_refs))
                    edge_data = await graph.get_edge_delete_data(list(edge_refs))

                    node_snapshot_missing = set(node_refs) - set(node_data)
                    edge_snapshot_missing = set(edge_refs) - set(edge_data)
                    node_snapshot_extra = set(node_data) - set(node_refs)
                    edge_snapshot_extra = set(edge_data) - set(edge_refs)

                    represented_nodes, invalid_node_refs = _source_ref_findings(
                        node_refs,
                        dataset_id=dataset_id,
                        source_ids=source_ids,
                        parse_source_ref_key=parse_source_ref_key,
                    )
                    represented_edges, invalid_edge_refs = _source_ref_findings(
                        edge_refs,
                        dataset_id=dataset_id,
                        source_ids=source_ids,
                        parse_source_ref_key=parse_source_ref_key,
                    )

                    snapshot_mismatches: list[str] = []
                    expected_vectors: dict[str, set[str]] = {}
                    invalid_index_metadata: list[str] = []

                    for node_id, node in node_data.items():
                        graph_refs = set(node_refs.get(node_id, []))
                        snapshot_refs = set(getattr(node, "source_ref_keys", []) or [])
                        if not graph_refs.issubset(snapshot_refs):
                            snapshot_mismatches.append("node_source_ref_snapshot_mismatch")

                        node_type = getattr(node, "node_type", None)
                        fields = getattr(node, "indexed_fields", None)
                        if not isinstance(node_type, str) or not node_type:
                            invalid_index_metadata.append("node_type_missing")
                            continue
                        if not isinstance(fields, list):
                            invalid_index_metadata.append("indexed_fields_not_a_list")
                            continue
                        seen_fields: set[str] = set()
                        for field in fields:
                            if not isinstance(field, str) or not field:
                                invalid_index_metadata.append("indexed_field_invalid")
                                continue
                            if field in seen_fields:
                                continue
                            seen_fields.add(field)
                            collection = f"{node_type}_{field}"
                            if not _COLLECTION_NAME.fullmatch(collection):
                                invalid_index_metadata.append("vector_collection_name_invalid")
                                continue
                            expected_vectors.setdefault(collection, set()).add(str(node_id))

                    for edge, edge_item in edge_data.items():
                        graph_refs = set(edge_refs.get(edge, []))
                        snapshot_refs = set(getattr(edge_item, "source_ref_keys", []) or [])
                        if not graph_refs.issubset(snapshot_refs):
                            snapshot_mismatches.append("edge_source_ref_snapshot_mismatch")

                    actual_collection_names = await vector.get_collection_names()
                    actual_collections = set(actual_collection_names)
                    expected_triplets = {
                        str(
                            generate_node_id(
                                edge.source_id + edge.relationship_name + edge.target_id
                            )
                        )
                        for edge in edge_data
                    }

                    collection_reports: dict[str, dict[str, Any]] = {}
                    missing_vectors: dict[str, set[str]] = {}
                    orphan_vectors: dict[str, set[str]] = {}
                    duplicate_vector_ids: dict[str, int] = {}
                    unclassified_collections: list[str] = []

                    collections_to_check = set(expected_vectors)
                    if "Triplet_text" in actual_collections:
                        collections_to_check.add("Triplet_text")

                    for collection in sorted(collections_to_check):
                        expected_ids = (
                            expected_triplets
                            if collection == "Triplet_text"
                            else expected_vectors.get(collection, set())
                        )
                        actual_list = await vector.get_data_point_ids(collection)
                        actual_ids = set(str(point_id) for point_id in actual_list)
                        duplicate_count = len(actual_list) - len(actual_ids)
                        if duplicate_count:
                            duplicate_vector_ids[collection] = duplicate_count

                        if collection == "Triplet_text":
                            # Cognee 1.6.11 no longer writes triplet vectors on
                            # the normal path. Existing rows are legacy and can
                            # only be classified as orphaned when no matching
                            # graph edge exists; their absence is not a failure.
                            missing = set()
                        else:
                            missing = expected_ids - actual_ids
                        orphaned = actual_ids - expected_ids
                        if missing:
                            missing_vectors[collection] = missing
                        if orphaned:
                            orphan_vectors[collection] = orphaned
                        collection_reports[collection] = {
                            "expected_graph_point_count": len(expected_ids),
                            "actual_vector_point_count": len(actual_ids),
                            "missing_vector_point_count": len(missing),
                            "orphan_vector_point_count": len(orphaned),
                            "duplicate_vector_point_count": duplicate_count,
                        }

                    for collection in sorted(actual_collections - collections_to_check):
                        # Unknown collections are never scanned or pruned on a
                        # guess. They may be introduced by a future Cognee
                        # pipeline or a separately reviewed index.
                        unclassified_collections.append(collection)

                    represented_sources = set(represented_nodes) | set(represented_edges)
                    source_without_graph = source_ids - represented_sources
                    invalid_refs = invalid_node_refs + invalid_edge_refs
                    concrete_findings = bool(
                        node_snapshot_missing
                        or edge_snapshot_missing
                        or node_snapshot_extra
                        or edge_snapshot_extra
                        or snapshot_mismatches
                        or invalid_refs
                        or invalid_index_metadata
                        or missing_vectors
                        or orphan_vectors
                        or duplicate_vector_ids
                    )
                    if concrete_findings:
                        status = "inconsistent"
                    elif unclassified_collections or source_without_graph:
                        status = "incomplete"
                    else:
                        status = "consistent"

                    return {
                        "status": status,
                        "dataset_id": str(dataset_id),
                        "dataset_name": locked.get("dataset_name"),
                        "reconciliation": "completed_read_only_inventory",
                        "source_inventory": {
                            "authority": "postgresql_data_records",
                            "source_record_count": len(source_ids),
                            "source_items_with_graph_artifacts": len(represented_sources),
                            "source_items_without_graph_artifacts": len(source_without_graph),
                            "source_item_ids_without_graph_artifacts": _sample(source_without_graph),
                        },
                        "graph": {
                            "node_count": len(node_refs),
                            "edge_count": len(edge_refs),
                            "node_source_ref_count": sum(len(refs) for refs in node_refs.values()),
                            "edge_source_ref_count": sum(len(refs) for refs in edge_refs.values()),
                            "node_snapshot_missing_count": len(node_snapshot_missing),
                            "edge_snapshot_missing_count": len(edge_snapshot_missing),
                            "snapshot_extra_count": len(node_snapshot_extra) + len(edge_snapshot_extra),
                            "snapshot_mismatch_count": len(snapshot_mismatches),
                            "invalid_source_ref_count": len(invalid_refs),
                            "invalid_source_ref_reasons": sorted(set(invalid_refs)),
                        },
                        "vectors": {
                            "collection_count": len(actual_collections),
                            "checked_collection_count": len(collection_reports),
                            "unclassified_collections": unclassified_collections,
                            "collections": collection_reports,
                            "missing_vector_point_count": sum(map(len, missing_vectors.values())),
                            "orphan_vector_point_count": sum(map(len, orphan_vectors.values())),
                            "duplicate_vector_point_count": sum(duplicate_vector_ids.values()),
                            "missing_vector_point_ids": {
                                name: _sample(ids) for name, ids in missing_vectors.items()
                            },
                            "orphan_vector_point_ids": {
                                name: _sample(ids) for name, ids in orphan_vectors.items()
                            },
                        },
                        "findings": {
                            "snapshot_mismatches": snapshot_mismatches,
                            "invalid_index_metadata": invalid_index_metadata,
                            "duplicate_vector_ids_by_collection": duplicate_vector_ids,
                        },
                        "automatic_repair_performed": False,
                        "store_open_effects": (
                            "No explicit graph/vector writes were issued. Cognee's native "
                            "adapter initialization may still perform its documented local "
                            "open/recovery behavior."
                        ),
                        "message": (
                            "La auditoría terminó. No se eliminaron ni modificaron nodos, "
                            "relaciones, vectores ni recuerdos originales."
                        ),
                    }
        except Exception:
            return {
                "status": "unavailable",
                "dataset_id": str(dataset_id),
                "reconciliation": "inspection_failed",
                "reason": (
                    "No se pudo completar la inspección de procedencia y vectores. "
                    "No se ejecutó ninguna reparación ni limpieza automática."
                ),
                "automatic_repair_performed": False,
            }
