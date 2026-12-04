"""Scoped, read-only inspection of Cognee bootstrap identity and ACL records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.engine import Connection

from scripts.cognee_bootstrap_preflight_contracts import (
    CheckResult,
    EntityState,
    EntityStates,
    IdentitySelectors,
    PreflightCounts,
)


_EXPECTED_SERVICE_ACL = {"read": 1, "write": 1, "delete": 1}
_ALLOWED_SERVICE_PERMISSIONS = frozenset(_EXPECTED_SERVICE_ACL)


def classify_service_acl(
    service_acl: Mapping[str, int],
    *,
    unexpected_acl_principals: int = 0,
    duplicate_acl_tuples: int = 0,
) -> tuple[str, str]:
    """Classify only the exact read/write/delete service ACL; never normalize it."""
    if (
        unexpected_acl_principals < 0
        or duplicate_acl_tuples < 0
        or unexpected_acl_principals > 0
        or duplicate_acl_tuples > 0
        or any(permission not in _ALLOWED_SERVICE_PERMISSIONS for permission in service_acl)
        or any(row_count != 1 for row_count in service_acl.values())
    ):
        return "FAIL", "Dataset ACL contains duplicate, elevated, or unexpected principal grants."
    if dict(service_acl) == _EXPECTED_SERVICE_ACL:
        return "PASS", "Dataset ACL contains exactly one read, one write and one delete grant for the service identity, with no other principals."
    return "WARN", "Dataset ACL is incomplete and needs only the approved read/write/delete grants."


@dataclass(frozen=True)
class BootstrapRecordInspection:
    checks: tuple[CheckResult, ...]
    entities: EntityStates
    counts: PreflightCounts
    bootstrap_records_present: bool
    all_expected_invariants_pass: bool
    review_required: bool


_BOOTSTRAP_COUNT_KEYS = (
    "principals", "users", "tenants", "memberships", "roles",
    "capability_grants", "datasets", "dataset_database_rows", "acl_rows",
)


def has_bootstrap_records(counts: dict[str, int]) -> bool:
    """Treat identity/dataset/ACL rows as bootstrap state; permission names are catalog entries, not grants."""
    return any(int(counts.get(key, 0)) > 0 for key in _BOOTSTRAP_COUNT_KEYS)


def has_unattributed_bootstrap_records(
    counts: Mapping[str, int],
    *,
    selected_principals: int,
    selected_users: int,
    selected_tenants: int,
    selected_memberships: int,
    selected_datasets: int,
    selected_dataset_database_rows: int,
    selected_acl_rows: int,
) -> bool:
    """Detect global bootstrap rows that cannot belong to selected entities.

    Counts may exceed the selected inventory only when additional, unselected
    records exist. Lower counts remain valid for an interrupted/partial setup.
    Role and capability rows remain disallowed by the bootstrap planner.
    The global permission-name catalog is deliberately excluded.
    """
    selected = {
        "principals": selected_principals,
        "users": selected_users,
        "tenants": selected_tenants,
        "memberships": selected_memberships,
        "roles": 0,
        "capability_grants": 0,
        "datasets": selected_datasets,
        "dataset_database_rows": selected_dataset_database_rows,
        "acl_rows": selected_acl_rows,
    }
    return any(int(counts.get(key, 0)) > maximum for key, maximum in selected.items())


def _dataset_database_metadata_matches(
    dataset: Any,
    dataset_database: Any,
    *,
    expected_graph_provider: str,
    expected_graph_dataset_database_handler: str,
    expected_vector_provider: str,
    expected_vector_dataset_database_handler: str,
) -> bool:
    """Require owner/dataset identity and both graph/vector targets to match."""
    if dataset is None or dataset_database is None:
        return False
    return all((
        dataset_database.get("dataset_id") == dataset.get("id"),
        dataset_database.get("owner_id") == dataset.get("owner_id"),
        dataset_database.get("graph_database_provider") == expected_graph_provider,
        dataset_database.get("graph_dataset_database_handler") == expected_graph_dataset_database_handler,
        dataset_database.get("vector_database_provider") == expected_vector_provider,
        dataset_database.get("vector_dataset_database_handler") == expected_vector_dataset_database_handler,
    ))


def inspect_bootstrap_records(
    connection: Connection,
    selectors: IdentitySelectors,
    *,
    expected_graph_provider: str,
    expected_dataset_database_handler: str,
    expected_vector_provider: str,
    expected_vector_dataset_database_handler: str,
) -> BootstrapRecordInspection:
    """Inspect configured records without selecting PII or credential material."""
    counts_row = connection.execute(text("""
        SELECT
          (SELECT count(id) FROM principals)::integer AS principals,
          (SELECT count(id) FROM users)::integer AS users,
          (SELECT count(id) FROM tenants)::integer AS tenants,
          (SELECT count(user_id) FROM user_tenants)::integer AS memberships,
          (SELECT count(id) FROM roles)::integer AS roles,
          (SELECT count(principal_id) FROM principal_capabilities)::integer AS capability_grants,
          (SELECT count(id) FROM permissions)::integer AS permissions,
          (SELECT count(id) FROM datasets)::integer AS datasets,
          (SELECT count(dataset_id) FROM dataset_database)::integer AS dataset_database_rows,
          (SELECT count(id) FROM acls)::integer AS acl_rows
    """)).mappings().one()

    human = None
    if selectors.human_user_id is not None:
        human = connection.execute(text("""
            SELECT u.id::text AS id, lower(p.type) = 'user' AS is_user,
                   u.tenant_id::text AS tenant_id, u.is_active,
                   u.is_superuser, u.parent_user_id::text AS parent_user_id
            FROM users u
            JOIN principals p ON p.id = u.id
            WHERE u.id = :user_id
        """), {"user_id": str(selectors.human_user_id)}).mappings().one_or_none()

    tenant = None
    if selectors.tenant_id is not None:
        tenant = connection.execute(text("""
            SELECT t.id::text AS id, t.owner_id::text AS owner_id,
                   lower(p.type) = 'tenant' AS is_tenant
            FROM tenants t
            JOIN principals p ON p.id = t.id
            WHERE t.id = :tenant_id
        """), {"tenant_id": str(selectors.tenant_id)}).mappings().one_or_none()

    human_membership = False
    if human is not None and selectors.tenant_id is not None:
        human_membership = bool(connection.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM user_tenants
                WHERE user_id = :user_id AND tenant_id = :tenant_id
            )
        """), {
            "user_id": str(selectors.human_user_id),
            "tenant_id": str(selectors.tenant_id),
        }).scalar_one())

    service = None
    service_membership = False
    service_admin_role = False
    service_admin_capabilities = 0
    service_role_admin_capabilities = 0
    if selectors.service_user_id is not None:
        service = connection.execute(text("""
            SELECT u.id::text AS id, lower(p.type) = 'user' AS is_user,
                   u.tenant_id::text AS tenant_id,
                   u.is_active, u.is_superuser, u.parent_user_id::text AS parent_user_id
            FROM users u
            JOIN principals p ON p.id = u.id
            WHERE u.id = :user_id
        """), {"user_id": str(selectors.service_user_id)}).mappings().one_or_none()
        if service is not None:
            service_membership = bool(connection.execute(text("""
                SELECT EXISTS (
                    SELECT 1 FROM user_tenants
                    WHERE user_id = :user_id AND tenant_id = :tenant_id
                )
            """), {
                "user_id": str(selectors.service_user_id),
                "tenant_id": str(selectors.tenant_id),
            }).scalar_one())
            service_admin_role = bool(connection.execute(text("""
                SELECT EXISTS (
                    SELECT 1
                    FROM user_roles ur
                    JOIN roles r ON r.id = ur.role_id
                    WHERE ur.user_id = :user_id
                      AND r.tenant_id = :tenant_id
                      AND lower(r.name) = 'admin'
                )
            """), {
                "user_id": str(selectors.service_user_id),
                "tenant_id": str(selectors.tenant_id),
            }).scalar_one())
            service_admin_capabilities = int(connection.execute(text("""
                SELECT count(*)
                FROM principal_capabilities
                WHERE principal_id = :user_id
                  AND tenant_id = :tenant_id
                  AND capability IN ('manage_users', 'grant_capabilities', 'revoke_capabilities')
            """), {
                "user_id": str(selectors.service_user_id),
                "tenant_id": str(selectors.tenant_id),
            }).scalar_one())
            service_role_admin_capabilities = int(connection.execute(text("""
                SELECT count(*)
                FROM user_roles ur
                JOIN principal_capabilities pc ON pc.principal_id = ur.role_id
                WHERE ur.user_id = :user_id
                  AND pc.tenant_id = :tenant_id
                  AND pc.capability IN ('manage_users', 'grant_capabilities', 'revoke_capabilities')
            """), {
                "user_id": str(selectors.service_user_id),
                "tenant_id": str(selectors.tenant_id),
            }).scalar_one())

    dataset = None
    dataset_database = None
    acl_rows: list[Any] = []
    duplicate_acl_tuples = 0
    unexpected_acl_principals = 0
    if selectors.personal_dataset_id is not None:
        dataset = connection.execute(text("""
            SELECT id::text AS id, owner_id::text AS owner_id, tenant_id::text AS tenant_id
            FROM datasets
            WHERE id = :dataset_id
        """), {"dataset_id": str(selectors.personal_dataset_id)}).mappings().one_or_none()
        if dataset is not None:
            dataset_database = connection.execute(text("""
                SELECT dataset_id::text AS dataset_id,
                       owner_id::text AS owner_id,
                       graph_database_provider,
                       graph_dataset_database_handler,
                       vector_database_provider,
                       vector_dataset_database_handler
                FROM dataset_database
                WHERE dataset_id = :dataset_id
            """), {"dataset_id": str(selectors.personal_dataset_id)}).mappings().one_or_none()

            acl_rows = list(connection.execute(text("""
                SELECT a.principal_id::text AS principal_id, p.name AS permission_name,
                       count(*)::integer AS row_count
                FROM acls a
                JOIN permissions p ON p.id = a.permission_id
                WHERE a.dataset_id = :dataset_id
                GROUP BY a.principal_id, p.name
                ORDER BY a.principal_id, p.name
            """), {"dataset_id": str(selectors.personal_dataset_id)}).mappings().all())
            duplicate_acl_tuples = int(connection.execute(text("""
                SELECT count(*)::integer
                FROM (
                    SELECT principal_id, permission_id
                    FROM acls
                    WHERE dataset_id = :dataset_id
                    GROUP BY principal_id, permission_id
                    HAVING count(*) > 1
                ) duplicates
            """), {"dataset_id": str(selectors.personal_dataset_id)}).scalar_one())
            if selectors.service_user_id is not None:
                unexpected_acl_principals = int(connection.execute(text("""
                    SELECT count(DISTINCT principal_id)::integer
                    FROM acls
                    WHERE dataset_id = :dataset_id
                      AND principal_id <> :service_user_id
                """), {
                    "dataset_id": str(selectors.personal_dataset_id),
                    "service_user_id": str(selectors.service_user_id),
                }).scalar_one())

    human_exists = human is not None
    tenant_exists = tenant is not None
    service_exists = service is not None
    dataset_exists = dataset is not None

    entities = EntityStates(
        human=EntityState(
            exists=human_exists,
            matches_selector=human_exists,
            opaque_id=human["id"] if human else None,
        ),
        tenant=EntityState(
            exists=tenant_exists,
            matches_selector=tenant_exists,
            opaque_id=tenant["id"] if tenant else None,
        ),
        service_user=EntityState(
            exists=service_exists,
            matches_selector=service_exists,
            opaque_id=service["id"] if service else None,
        ),
        personal_dataset=EntityState(
            exists=dataset_exists,
            matches_selector=dataset_exists,
            opaque_id=dataset["id"] if dataset else None,
        ),
    )

    users_count = counts_row["users"]
    tenants_count = counts_row["tenants"]
    selected_principals = sum((human is not None, tenant is not None, service is not None))
    selected_users = sum((human is not None, service is not None))
    selected_memberships = sum((human_membership, service_membership))
    selected_acl_rows = sum(int(row["row_count"]) for row in acl_rows)
    unattributed_records = has_unattributed_bootstrap_records(
        counts_row,
        selected_principals=selected_principals,
        selected_users=selected_users,
        selected_tenants=int(tenant is not None),
        selected_memberships=selected_memberships,
        selected_datasets=int(dataset is not None),
        selected_dataset_database_rows=int(dataset_database is not None),
        selected_acl_rows=selected_acl_rows,
    )
    records_without_selectors = (
        selectors.human_user_id is None
        and selectors.tenant_id is None
        and selectors.service_user_id is None
        and selectors.personal_dataset_id is None
        and has_bootstrap_records(dict(counts_row))
    )
    selector_conflict = records_without_selectors or unattributed_records

    checks: list[CheckResult] = []
    checks.append(CheckResult(
        id="identity.selectors",
        status="FAIL" if selector_conflict else "PASS",
        evidence=(
            "Existing Cognee bootstrap records exceed the selected identity, membership, dataset, DatasetDatabase and ACL inventory, or selectors are missing."
            if selector_conflict else
            "Configured selectors are sufficient for the observed empty or selected bootstrap state."
        ),
        remediation=(
            "Supply exact operator-approved UUID selectors and resolve all unselected or additional bootstrap records before planning."
            if selector_conflict else None
        ),
    ))

    if selectors.human_user_id is None:
        human_status = "NOT_CHECKED"
        human_evidence = "No human selector was supplied; this is valid only for an empty identity store."
    elif human is None:
        human_status = "WARN" if users_count == 0 else "FAIL"
        human_evidence = "Configured human UUID is not present in the Cognee users table."
    elif human["is_user"] and human["is_active"] and not human["is_superuser"]:
        human_status = "PASS"
        human_evidence = "Configured human selector resolves to one active, non-superuser Cognee user."
    else:
        human_status = "FAIL"
        human_evidence = "Configured human is inactive, globally superuser, or has an unexpected principal type."
    checks.append(CheckResult(
        id="identity.human",
        status=human_status,
        evidence=human_evidence,
        remediation=None if human_status in {"PASS", "NOT_CHECKED"} else "Verify the operator-supplied human UUID and account state.",
    ))

    human_tenant_ok = bool(
        human and tenant and tenant["is_tenant"]
        and tenant["owner_id"] == str(selectors.human_user_id)
        and human_membership
        and human["tenant_id"] == str(selectors.tenant_id)
    )
    if selectors.tenant_id is None:
        tenant_status = "WARN" if human_exists else "NOT_CHECKED"
        tenant_evidence = (
            "Human identity exists but no tenant selector was supplied yet."
            if human_exists else "No tenant selector was supplied."
        )
    elif tenant is None:
        tenant_status = "WARN" if tenants_count == 0 else "FAIL"
        tenant_evidence = "Configured tenant UUID is not present in the Cognee tenants table."
    elif human_tenant_ok:
        tenant_status = "PASS"
        tenant_evidence = "Configured tenant is owned by the human and has explicit active-tenant membership."
    else:
        tenant_status = "FAIL"
        tenant_evidence = "Tenant owner, human membership, or active tenant selection does not match."
    checks.append(CheckResult(
        id="identity.tenant",
        status=tenant_status,
        evidence=tenant_evidence,
        remediation=None if tenant_status in {"PASS", "NOT_CHECKED"} else "Review tenant ownership, user_tenants membership, and users.tenant_id.",
    ))

    if selectors.service_user_id is None:
        service_ok = False
        service_status = "WARN" if tenant_exists else "NOT_CHECKED"
        service_evidence = (
            "Tenant exists but no Alice service-user selector was supplied yet."
            if tenant_exists else "No service-user selector was supplied."
        )
    elif service is None:
        service_ok = False
        service_status = "WARN"
        service_evidence = "Configured Alice service-user UUID is not present yet."
    else:
        service_ok = bool(
            service["is_user"] and service["is_active"]
            and not service["is_superuser"] and service["parent_user_id"] is None
            and service["tenant_id"] == str(selectors.tenant_id)
            and service_membership
            and tenant and tenant["owner_id"] != str(selectors.service_user_id)
            and not service_admin_role and service_admin_capabilities == 0
            and service_role_admin_capabilities == 0
        )
        service_status = "PASS" if service_ok else "FAIL"
        service_evidence = (
            "Alice service identity is active, non-superuser, non-parented, tenant-member and has no admin role/capabilities."
            if service_ok else
            "Alice service identity violates one or more least-privilege identity invariants."
        )
    checks.append(CheckResult(
        id="identity.capabilities",
        status=(
            "NOT_CHECKED" if service is None else
            "FAIL" if service_admin_capabilities + service_role_admin_capabilities > 0 else "PASS"
        ),
        evidence=(
            "Service identity does not resolve; effective administrative capabilities were not checked."
            if service is None else
            "Administrative capabilities are assigned directly or through one or more roles."
            if service_admin_capabilities + service_role_admin_capabilities > 0 else
            "No tenant-administration capabilities are assigned directly or through roles."
        ),
        remediation=None if service is None or service_admin_capabilities + service_role_admin_capabilities == 0 else "Remove administrative capability grants from the service user and its assigned roles under operator review.",
    ))
    checks.append(CheckResult(
        id="identity.service_user",
        status=service_status,
        evidence=service_evidence,
        remediation=None if service_status in {"PASS", "NOT_CHECKED"} else "Review or explicitly provision the dedicated non-superuser service identity.",
    ))

    dataset_ok = bool(
        dataset and service and dataset["owner_id"] == str(selectors.service_user_id)
        and dataset["tenant_id"] == str(selectors.tenant_id)
    )
    if selectors.personal_dataset_id is None:
        dataset_status = "WARN" if service_exists else "NOT_CHECKED"
        dataset_evidence = (
            "Service identity exists but no personal-dataset selector was supplied yet."
            if service_exists else "No personal-dataset selector was supplied."
        )
    elif dataset is None:
        dataset_status = "WARN"
        dataset_evidence = "Configured personal-dataset UUID is not present yet."
    elif dataset_ok:
        dataset_status = "PASS"
        dataset_evidence = "Configured dataset is owned by the Alice service identity in the selected tenant."
    else:
        dataset_status = "FAIL"
        dataset_evidence = "Personal dataset owner or tenant does not match the configured identity."
    checks.append(CheckResult(
        id="dataset.personal",
        status=dataset_status,
        evidence=dataset_evidence,
        remediation=None if dataset_status in {"PASS", "NOT_CHECKED"} else "Review the dataset owner and tenant; do not change them automatically.",
    ))

    metadata_ok = _dataset_database_metadata_matches(
        dataset,
        dataset_database,
        expected_graph_provider=expected_graph_provider,
        expected_graph_dataset_database_handler=expected_dataset_database_handler,
        expected_vector_provider=expected_vector_provider,
        expected_vector_dataset_database_handler=expected_vector_dataset_database_handler,
    )
    metadata_status = (
        "NOT_CHECKED" if not dataset_exists else
        "PASS" if metadata_ok else "WARN"
    )
    checks.append(CheckResult(
        id="dataset.database_metadata",
        status=metadata_status,
        evidence=(
            "Dataset database metadata owner, graph and vector providers, and both handlers match the approved target."
            if metadata_ok else
            "Dataset database metadata was not inspected because the dataset does not exist."
            if not dataset_exists else
            "Dataset database metadata is absent, incomplete, or does not prove the expected graph and vector provider/handler pairs."
        ),
        remediation=None if metadata_ok or not dataset_exists else "Review DatasetDatabase metadata; do not invoke a handler that provisions storage.",
    ))

    service_acl = {
        str(row["permission_name"]): int(row["row_count"])
        for row in acl_rows
        if selectors.service_user_id is not None
        and row["principal_id"] == str(selectors.service_user_id)
    }
    if not dataset_exists:
        acl_status = "NOT_CHECKED"
        acl_evidence = "ACL inspection is not applicable until the configured dataset exists."
    else:
        acl_status, acl_evidence = classify_service_acl(
            service_acl,
            unexpected_acl_principals=unexpected_acl_principals,
            duplicate_acl_tuples=duplicate_acl_tuples,
        )
    checks.append(CheckResult(
        id="acl.allowlist",
        status=acl_status,
        evidence=acl_evidence,
        remediation=None if acl_status in {"PASS", "NOT_CHECKED"} else "Review dataset ACL rows; do not grant or revoke permissions automatically.",
    ))
    checks.append(CheckResult(
        id="acl.duplicates",
        status=(
            "NOT_CHECKED" if not dataset_exists else
            "PASS" if duplicate_acl_tuples == 0 else "FAIL"
        ),
        evidence=(
            "ACL duplicate inspection was not applicable because the dataset does not exist."
            if not dataset_exists else
            "No duplicate ACL tuples exist for the configured dataset."
            if duplicate_acl_tuples == 0 else
            "Duplicate ACL tuples exist for the configured dataset."
        ),
        remediation=None if duplicate_acl_tuples == 0 or not dataset_exists else "Resolve duplicate ACL rows under a separately reviewed procedure.",
    ))

    counts = PreflightCounts(
        principals=counts_row["principals"],
        users=counts_row["users"],
        tenants=counts_row["tenants"],
        memberships=counts_row["memberships"],
        roles=counts_row["roles"],
        capability_grants=counts_row["capability_grants"],
        permissions=counts_row["permissions"],
        datasets=counts_row["datasets"],
        dataset_database_rows=counts_row["dataset_database_rows"],
        acl_rows=counts_row["acl_rows"],
        duplicate_acl_tuples=duplicate_acl_tuples,
    )

    bootstrap_records_present = has_bootstrap_records(dict(counts_row))
    hard_failures = any(check.status == "FAIL" for check in checks)
    review_required = not metadata_ok and dataset_exists
    acl_ok = acl_status == "PASS"
    all_expected = all((
        human_tenant_ok, service_ok, dataset_ok, metadata_ok, acl_ok,
        duplicate_acl_tuples == 0,
    ))
    return BootstrapRecordInspection(
        checks=tuple(sorted(checks, key=lambda item: item.id)),
        entities=entities,
        counts=counts,
        bootstrap_records_present=bootstrap_records_present,
        all_expected_invariants_pass=all_expected and not hard_failures,
        review_required=review_required,
    )
