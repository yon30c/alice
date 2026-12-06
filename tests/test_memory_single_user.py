from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from alice.memory_single_user import (
    AliceMemoryIdentityError,
    load_alice_cognee_user,
    resolve_alice_memory_identity,
)


class SingleUserIdentityResolutionTests(unittest.TestCase):
    def test_resolves_one_trusted_cognee_user_and_local_roots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system = root / "system"
            data = root / "data"
            system.mkdir()
            data.mkdir()
            user_id = uuid4()
            with patch.dict(
                os.environ,
                {
                    "ALICE_MEMORY_USER_ID": str(user_id),
                    "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                    "SYSTEM_ROOT_DIRECTORY": str(system),
                    "DATA_ROOT_DIRECTORY": str(data),
                },
                clear=True,
            ):
                identity = resolve_alice_memory_identity()

        self.assertEqual(identity.user_id, user_id)
        self.assertEqual(identity.storage.graph_provider, "ladybug")
        self.assertEqual(identity.storage.vector_provider, "lancedb")
        self.assertEqual(identity.storage.system_root_directory, str(system))
        self.assertEqual(identity.storage.data_root_directory, str(data))

    def test_rejects_missing_or_invalid_single_user_id(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system, data = root / "system", root / "data"
            system.mkdir()
            data.mkdir()
            for value in ("", "not-a-uuid"):
                with self.subTest(value=value), patch.dict(
                    os.environ,
                    {
                        "ALICE_MEMORY_USER_ID": value,
                        "SYSTEM_ROOT_DIRECTORY": str(system),
                        "DATA_ROOT_DIRECTORY": str(data),
                    },
                    clear=True,
                ):
                    with self.assertRaises(AliceMemoryIdentityError):
                        resolve_alice_memory_identity()

    def test_rejects_symlinked_storage_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            real = root / "real"
            real.mkdir()
            linked = root / "linked"
            linked.symlink_to(real, target_is_directory=True)
            data = root / "data"
            data.mkdir()
            with patch.dict(
                os.environ,
                {
                    "ALICE_MEMORY_USER_ID": str(uuid4()),
                    "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                    "SYSTEM_ROOT_DIRECTORY": str(linked),
                    "DATA_ROOT_DIRECTORY": str(data),
                },
                clear=True,
            ):
                with self.assertRaises(AliceMemoryIdentityError):
                    resolve_alice_memory_identity()

    def test_rejects_nested_storage_roots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system = root / "system"
            data = system / "data"
            data.mkdir(parents=True)
            with patch.dict(
                os.environ,
                {
                    "ALICE_MEMORY_USER_ID": str(uuid4()),
                    "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                    "SYSTEM_ROOT_DIRECTORY": str(system),
                    "DATA_ROOT_DIRECTORY": str(data),
                },
                clear=True,
            ):
                with self.assertRaises(AliceMemoryIdentityError):
                    resolve_alice_memory_identity()


class SingleUserCogneeLoaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_loads_exact_user_id_without_default_user_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system, data = root / "system", root / "data"
            system.mkdir()
            data.mkdir()
            user_id = uuid4()
            with patch.dict(
                os.environ,
                {
                    "ALICE_MEMORY_USER_ID": str(user_id),
                    "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                    "SYSTEM_ROOT_DIRECTORY": str(system),
                    "DATA_ROOT_DIRECTORY": str(data),
                },
                clear=True,
            ):
                identity = resolve_alice_memory_identity()

        user = SimpleNamespace(
            id=user_id, email="alice-memory@example.invalid",
            is_active=True, is_verified=True, is_superuser=False,
        )
        get_user = AsyncMock(return_value=user)
        module_names = (
            "cognee",
            "cognee.modules",
            "cognee.modules.users",
            "cognee.modules.users.methods",
            "cognee.modules.users.methods.get_user",
        )
        modules = {name: ModuleType(name) for name in module_names}
        for name in module_names[:-1]:
            modules[name].__path__ = []
        modules["cognee.modules.users.methods.get_user"].get_user = get_user

        with (
            patch("alice.cognee_native.configure_native_cognee") as configure,
            patch.dict("sys.modules", modules),
            patch.dict(
                os.environ,
                {"ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid"},
            ),
        ):
            loaded = await load_alice_cognee_user(identity)

        self.assertIs(loaded, user)
        configure.assert_called_once_with(identity.storage)
        get_user.assert_awaited_once_with(user_id)

    async def test_rejects_parented_or_admin_role_cognee_user(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system, data = root / "system", root / "data"
            system.mkdir()
            data.mkdir()
            user_id = uuid4()
            with patch.dict(
                os.environ,
                {
                    "ALICE_MEMORY_USER_ID": str(user_id),
                    "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                    "SYSTEM_ROOT_DIRECTORY": str(system),
                    "DATA_ROOT_DIRECTORY": str(data),
                },
                clear=True,
            ):
                identity = resolve_alice_memory_identity()

        for user in (
            SimpleNamespace(
                id=user_id, email="alice-memory@example.invalid",
                is_active=True, is_verified=True, is_superuser=False, parent_user_id=uuid4(), roles=[],
            ),
            SimpleNamespace(
                id=user_id, email="alice-memory@example.invalid",
                is_active=True, is_verified=True, is_superuser=False, parent_user_id=None,
                roles=[SimpleNamespace(name="admin")],
            ),
            SimpleNamespace(
                id=user_id, email="someone-else@example.invalid",
                is_active=True, is_verified=True, is_superuser=False, parent_user_id=None, roles=[],
            ),
        ):
            module_names = (
                "cognee",
                "cognee.modules",
                "cognee.modules.users",
                "cognee.modules.users.methods",
                "cognee.modules.users.methods.get_user",
            )
            modules = {name: ModuleType(name) for name in module_names}
            for name in module_names[:-1]:
                modules[name].__path__ = []
            modules["cognee.modules.users.methods.get_user"].get_user = AsyncMock(
                return_value=user
            )
            with (
                patch("alice.cognee_native.configure_native_cognee"),
                patch.dict("sys.modules", modules),
                patch.dict(
                    os.environ,
                    {"ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid"},
                ),
            ):
                with self.assertRaises(AliceMemoryIdentityError):
                    await load_alice_cognee_user(identity)

    async def test_rejects_unverified_cognee_user(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system, data = root / "system", root / "data"
            system.mkdir()
            data.mkdir()
            user_id = uuid4()
            with patch.dict(os.environ, {
                "ALICE_MEMORY_USER_ID": str(user_id),
                "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                "SYSTEM_ROOT_DIRECTORY": str(system),
                "DATA_ROOT_DIRECTORY": str(data),
            }, clear=True):
                identity = resolve_alice_memory_identity()

        user = SimpleNamespace(
            id=user_id, email="alice-memory@example.invalid",
            is_active=True, is_verified=False, is_superuser=False,
            parent_user_id=None, roles=[],
        )
        module_names = (
            "cognee", "cognee.modules", "cognee.modules.users",
            "cognee.modules.users.methods", "cognee.modules.users.methods.get_user",
        )
        modules = {name: ModuleType(name) for name in module_names}
        for name in module_names[:-1]:
            modules[name].__path__ = []
        modules["cognee.modules.users.methods.get_user"].get_user = AsyncMock(return_value=user)
        with (
            patch("alice.cognee_native.configure_native_cognee"),
            patch.dict("sys.modules", modules),
            patch.dict(os.environ, {"ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid"}),
        ):
            with self.assertRaises(AliceMemoryIdentityError):
                await load_alice_cognee_user(identity)

    async def test_rejects_privileged_cognee_user(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system, data = root / "system", root / "data"
            system.mkdir()
            data.mkdir()
            user_id = uuid4()
            with patch.dict(
                os.environ,
                {
                    "ALICE_MEMORY_USER_ID": str(user_id),
                    "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                    "SYSTEM_ROOT_DIRECTORY": str(system),
                    "DATA_ROOT_DIRECTORY": str(data),
                },
                clear=True,
            ):
                identity = resolve_alice_memory_identity()

        user = SimpleNamespace(
            id=user_id, email="alice-memory@example.invalid",
            is_active=True, is_verified=True, is_superuser=True,
        )
        module_names = (
            "cognee",
            "cognee.modules",
            "cognee.modules.users",
            "cognee.modules.users.methods",
            "cognee.modules.users.methods.get_user",
        )
        modules = {name: ModuleType(name) for name in module_names}
        for name in module_names[:-1]:
            modules[name].__path__ = []
        modules["cognee.modules.users.methods.get_user"].get_user = AsyncMock(
            return_value=user
        )
        with (
            patch("alice.cognee_native.configure_native_cognee"),
            patch.dict("sys.modules", modules),
            patch.dict(
                os.environ,
                {"ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid"},
            ),
        ):
            with self.assertRaises(AliceMemoryIdentityError):
                await load_alice_cognee_user(identity)


if __name__ == "__main__":
    unittest.main()
