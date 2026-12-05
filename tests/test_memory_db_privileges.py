"""Least-privilege checks for the read-only MemoryGateway PostgreSQL role."""

from __future__ import annotations

import unittest

from alice.memory_db import MemoryDatabaseError, _validate_read_only_role


class _Result:
    def __init__(self, *, mapping=None, scalar=None):
        self._mapping = mapping
        self._scalar = scalar

    def mappings(self):
        return self

    def one_or_none(self):
        return self._mapping

    def scalar_one(self):
        return self._scalar


class _Connection:
    def __init__(self, role):
        self._role = role
        self._calls = 0

    def execute(self, *_args, **_kwargs):
        self._calls += 1
        if self._calls == 1:
            return _Result(mapping=self._role)
        return _Result(scalar=True)


def _safe_role():
    return {
        "rolsuper": False,
        "rolcreatedb": False,
        "rolcreaterole": False,
        "rolreplication": False,
        "rolbypassrls": False,
        "has_role_memberships": False,
        "can_create_schema": False,
        "can_create_temp_objects": False,
        "can_use_schema": True,
        "can_create_objects_any_schema": False,
        "can_write_existing_objects_any_schema": False,
        "can_write_column_privileges_any_schema": False,
        "can_advance_sequences_any_schema": False,
        "can_execute_security_definer": False,
    }


class ReadOnlyMemoryRolePrivilegeTests(unittest.TestCase):
    def test_accepts_role_without_cross_schema_write_paths(self):
        _validate_read_only_role(_Connection(_safe_role()), "cognee")

    def test_rejects_cross_schema_privileges(self):
        forbidden = (
            "can_create_temp_objects",
            "can_create_objects_any_schema",
            "can_write_existing_objects_any_schema",
            "can_write_column_privileges_any_schema",
            "can_advance_sequences_any_schema",
            "can_execute_security_definer",
        )
        for privilege in forbidden:
            with self.subTest(privilege=privilege):
                role = _safe_role()
                role[privilege] = True
                with self.assertRaises(MemoryDatabaseError):
                    _validate_read_only_role(_Connection(role), "cognee")

    def test_rejects_role_membership_and_database_create(self):
        for privilege in ("has_role_memberships", "can_create_schema"):
            with self.subTest(privilege=privilege):
                role = _safe_role()
                role[privilege] = True
                with self.assertRaises(MemoryDatabaseError):
                    _validate_read_only_role(_Connection(role), "cognee")

    def test_rejects_missing_schema_usage(self):
        role = _safe_role()
        role["can_use_schema"] = False
        with self.assertRaises(MemoryDatabaseError):
            _validate_read_only_role(_Connection(role), "cognee")


if __name__ == "__main__":
    unittest.main()
