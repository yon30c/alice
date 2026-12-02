"""Scoped, read-only inspection of Cognee bootstrap identity and ACL records."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from cognee_bootstrap_preflight_contracts import (
    CheckResult,
    EntityState,
    EntityStates,
    IdentitySelectors,
    PreflightCounts,
)


@dataclass(frozen=True)
class BootstrapRecordInspection:
    checks: tuple[CheckResult, ...]
    entities: EntityStates
    counts: PreflightCounts
    bootstrap_records_present: bool
    all_expected_invariants_pass: bool
    review_required: bool


def _check(
    check_id: str,
    passed: bool,
    evidence_pass: str,
    evidence_fail: str,
    remediation: str,
    *,
    missing_is_partial: bool = False,
    exists: bool = True,
) -> CheckResult:
    status = "PASS" if passed else ("WARN" if missing_is_partial and not exists else "FAIL")
    return CheckResult(
        id=check_id,
        status=status,
        evidence=evidence_pass if passed else evidence_fail,
        remediation=None if passed else remediation,
    )


def inspect_bootstrap_records(
    connection: Connection,
    selectors: IdentitySelectors,
    *,
    expected_graph_provider: str,
    expected_dataset_database_handler: str,
) -> BootstrapRecordInspection:
    """Inspect only the configured human, tenant, service user, dataset and ACL.

    The function never selects email, password hashes, API keys, dataset names,
    document content, or graph connection metadata.
    """
    human = connection.execute(text("""
        SELECT u.id::text AS id, lower(p.type) = 'user' AS is_user,
               u.tenant_id::text AS tenant_id,
               u.is_active, u.is_superuser, u.parent_user_id::text AS parent_user_id
        FROM users u
        JOIN principals p ON p.id = u.id
        WHERE u.id = :user_id
    """), {"user_id": str(selectors.human_user_id)}).mappings().one_or_none()

    tenant = connection.execute(text("""
        SELECT t.id::text AS id, t.owner_id::text AS owner_id,
               lower(p.type) = 'tenant' AS is_tenant
        FROM tenants t
        JOIN principals p ON p.id = t.id
        WHERE t.id = :tenant_id
    """), {"tenant_id": str(selectors.tenant_id)}).mappings().one_or_none()

    human_membership = False
    if human is not None:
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
            metadata_columns = set(connection.execute(text("""
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'dataset_database'
                  AND column_name IN ('graph_database_provider', 'graph_database_handler')
            """)).scalars().all())
            selected_metadata = ["dataset_id::text AS dataset_id", "owner_id::text AS owner_id"]
            if "graph_database_provider" in metadata_columns:
                selected_metadata.append("graph_database_provider")
            if "graph_database_handler" in metadata_columns:
                selected_metadata.append("graph_database_handler")
            dataset_database = connection.execute(text(
                "SELECT " + ", ".join(selected_metadata) +
                " FROM dataset_database WHERE dataset_id = :dataset_id"
            ), {"dataset_id": str(selectors.personal_dataset_id)}).mappings().one_or_none()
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
        human=EntityState(exists=human_exists, matches_selector=human_exists, opaque_id=human["id"] if human else None),
        tenant=EntityState(exists=tenant_exists, matches_selector=tenant_exists, opaque_id=tenant["id"] if tenant else None),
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

    checks: list[CheckResult] = []
    checks.append(_check(
        "identity.human",
        bool(human and human["is_user"] and human["is_active"]),
        "Configured human selector resolves to one active Cognee user.",
        "Configured human is absent, inactive, or has an unexpected principal type.",
        "Verify the operator-supplied human UUID and account state.",
        missing_is_partial=True,
        exists=human_exists,
    ))
    human_tenant_ok = bool(
        human and tenant and tenant["is_tenant"]
        and tenant["owner_id"] == str(selectors.human_user_id)
        and human_membership
        and human["tenant_id"] == str(selectors.tenant_id)
    )
    checks.append(_check(
        "identity.tenant",
        human_tenant_ok,
        "Configured tenant is owned by the human and has explicit, active-tenant membership.",
        "Tenant owner, human membership, or active tenant selection does not match.",
        "Review tenant ownership, user_tenants membership, and users.tenant_id.",
        missing_is_partial=True,
        exists=tenant_exists and human_exists,
    ))

    if selectors.service_user_id is None:
        service_ok = False
        service_evidence = "No service-user selector was supplied; service identity inspection is not configured."
        service_status = "WARN"
    else:
        service_ok = bool(
            service and service["is_user"] and service["is_active"]
            and not service["is_superuser"] and service["parent_user_id"] is None
            and service["tenant_id"] == str(selectors.tenant_id)
            and service_membership
            and tenant and tenant["owner_id"] != str(selectors.service_user_id)
            and not service_admin_role and service_admin_capabilities == 0
        )
        service_evidence = (
            "Alice service identity is active, non-superuser, non-parented, tenant-member and has no admin role/capabilities."
            if service_ok else
            "Alice service identity is absent or violates one or more least-privilege identity invariants."
        )
        service_status = "PASS" if service_ok else ("WARN" if service is None else "FAIL")
    checks.append(CheckResult(
        id="identity.service_user",
        status=service_status,
        evidence=service_evidence,
        remediation=None if service_ok else "Review or explicitly provision the dedicated non-superuser service identity.",
    ))

    dataset_ok = bool(
        dataset and service and dataset["owner_id"] == str(selectors.service_user_id)
        and dataset["tenant_id"] == str(selectors.tenant_id)
    )
    checks.append(_check(
        "dataset.personal",
        dataset_ok,
        "Configured dataset is owned by the Alice service identity in the selected tenant.",
        "Personal dataset is absent or its owner/tenant does not match the configured identity.",
        "Review the dataset owner and tenant; do not change them automatically.",
        missing_is_partial=True,
        exists=dataset_exists,
    ))

    metadata_ok = bool(
        dataset_database and dataset
        and dataset_database["dataset_id"] == dataset["id"]
        and dataset_database["owner_id"] == dataset["owner_id"]
        and dataset_database.get("graph_database_provider") == expected_graph_provider
        and dataset_database.get("graph_database_handler") == expected_dataset_database_handler
    )
    checks.append(CheckResult(
        id="dataset.database_metadata",
        status="PASS" if metadata_ok else ("WARN" if dataset_exists else "NOT_CHECKED"),
        evidence=(
            "Dataset database metadata owner, graph provider and handler match the approved target."
            if metadata_ok else
            "Dataset database metadata is absent, incomplete, or does not prove the expected graph provider and handler."
        ),
        remediation=None if metadata_ok else "Review DatasetDatabase metadata; do not invoke a handler that provisions storage.",
    ))

    service_acl = {
        str(row["permission_name"]): int(row["row_count"])
        for row in acl_rows
        if selectors.service_user_id is not None
        and row["principal_id"] == str(selectors.service_user_id)
    }
    service_acl_ok = service_acl == {"read": 1, "write": 1}
    unsafe_acl = bool(
        any(permission not in {"read", "write"} or row_count > 1 for permission, row_count in service_acl.items())
        or unexpected_acl_principals > 0
        or duplicate_acl_tuples > 0
    )
    acl_ok = bool(dataset and service and service_acl_ok and not unsafe_acl)
    acl_incomplete = bool(
        dataset and service and not unsafe_acl
        and set(service_acl).issubset({"read", "write"})
        and not service_acl_ok
    )
    checks.append(CheckResult(
        id="acl.allowlist",
        status="PASS" if acl_ok else ("WARN" if acl_incomplete or (dataset_exists and not acl_rows) else "FAIL"),
        evidence=(
            "Dataset ACL contains exactly one read and one write grant for the service identity, with no other principals."
            if acl_ok else
            "Dataset ACL is incomplete and needs the remaining approved read/write grants."
            if acl_incomplete else
            "Dataset ACL contains duplicate, elevated, or unexpected principal grants."
        ),
        remediation=None if acl_ok else "Review dataset ACL rows; do not grant or revoke permissions automatically.",
    ))
    checks.append(CheckResult(
        id="acl.duplicates",
        status="PASS" if duplicate_acl_tuples == 0 else "FAIL",
        evidence=(
            "No duplicate ACL tuples exist for the configured dataset."
            if duplicate_acl_tuples == 0 else
            "Duplicate ACL tuples exist for the configured dataset."
        ),
        remediation=None if duplicate_acl_tuples == 0 else "Resolve duplicate ACL rows under a separately reviewed procedure.",
    ))

    counts_row = connection.execute(text("""
        SELECT
          (SELECT count(*) FROM principals)::integer AS principals,
          (SELECT count(*) FROM users)::integer AS users,
          (SELECT count(*) FROM tenants)::integer AS tenants,
          (SELECT count(*) FROM user_tenants)::integer AS memberships,
          (SELECT count(*) FROM roles)::integer AS roles,
          (SELECT count(*) FROM principal_capabilities)::integer AS capability_grants,
          (SELECT count(*) FROM datasets)::integer AS datasets,
          (SELECT count(*) FROM dataset_database)::integer AS dataset_database_rows,
          (SELECT count(*) FROM acls)::integer AS acl_rows
    """)).mappings().one()
    counts = PreflightCounts(
        principals=counts_row["principals"],
        users=counts_row["users"],
        tenants=counts_row["tenants"],
        memberships=counts_row["memberships"],
        roles=counts_row["roles"],
        capability_grants=counts_row["capability_grants"],
        datasets=counts_row["datasets"],
        dataset_database_rows=counts_row["dataset_database_rows"],
        acl_rows=counts_row["acl_rows"],
        duplicate_acl_tuples=duplicate_acl_tuples,
    )

    bootstrap_records_present = any((
        human_exists, tenant_exists, service_exists, dataset_exists,
    ))
    hard_failures = any(check.status == "FAIL" for check in checks)
    review_required = not metadata_ok and dataset_exists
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
