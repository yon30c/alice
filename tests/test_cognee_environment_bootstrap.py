from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from alice import cognee_native
from alice.cognee_native import (
    CogneeNativeConfigurationError,
    bootstrap_cognee_environment,
)
from alice.memory_single_user import resolve_alice_memory_identity


class CogneeEnvironmentBootstrapTests(unittest.TestCase):
    def test_imports_cognee_before_identity_settings_are_read(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env_file = root / "alice.env"
            env_file.touch()
            system_root = root / "system"
            data_root = root / "data"
            system_root.mkdir()
            data_root.mkdir()
            user_id = uuid4()
            fake_cognee = ModuleType("cognee")
            fake_env_file = SimpleNamespace(resolve_env_file=lambda: str(env_file))
            loaded_environment = False

            def fake_import(module_name: str):
                nonlocal loaded_environment
                if module_name == "cognee":
                    # Cognee's first import loads the explicitly selected dotenv file.
                    if not loaded_environment:
                        os.environ.update(
                            {
                                "ALICE_MEMORY_USER_ID": str(user_id),
                                "SYSTEM_ROOT_DIRECTORY": str(system_root),
                                "DATA_ROOT_DIRECTORY": str(data_root),
                                "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                            }
                        )
                        loaded_environment = True
                    return fake_cognee
                if module_name == "cognee.shared.env_file":
                    return fake_env_file
                raise AssertionError(f"Unexpected import: {module_name}")

            with (
                patch.dict(os.environ, {"COGNEE_ENV_FILE": str(env_file)}, clear=True),
                patch(
                    "alice.cognee_native.importlib.import_module",
                    side_effect=fake_import,
                ),
            ):
                bootstrap_cognee_environment()
                identity = resolve_alice_memory_identity()

            self.assertEqual(identity.user_id, user_id)
            self.assertEqual(identity.storage.system_root_directory, str(system_root))
            self.assertEqual(identity.storage.data_root_directory, str(data_root))

    def test_rejects_missing_environment_file_before_import(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("alice.cognee_native.importlib.import_module") as import_module,
        ):
            with self.assertRaises(CogneeNativeConfigurationError):
                bootstrap_cognee_environment()
        import_module.assert_not_called()

    def test_rejects_environment_mutation_after_successful_bootstrap(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            env_file = root / "alice.env"
            env_file.touch()
            user_id = str(uuid4())
            fake_cognee = ModuleType("cognee")
            fake_env_file = SimpleNamespace(resolve_env_file=lambda: str(env_file))
            loaded_environment = False

            def fake_import(module_name: str):
                nonlocal loaded_environment
                if module_name == "cognee":
                    if not loaded_environment:
                        os.environ.update(
                            {
                                "ALICE_MEMORY_USER_ID": user_id,
                                "ALICE_COGNEE_USER_EMAIL": "alice-memory@example.invalid",
                                "SYSTEM_ROOT_DIRECTORY": str(root / "system"),
                                "DATA_ROOT_DIRECTORY": str(root / "data"),
                            }
                        )
                        loaded_environment = True
                    return fake_cognee
                if module_name == "cognee.shared.env_file":
                    return fake_env_file
                raise AssertionError(f"Unexpected import: {module_name}")

            with (
                patch.object(cognee_native, "_BOOTSTRAPPED_ENV_FILE", None),
                patch.object(cognee_native, "_BOOTSTRAPPED_SETTINGS", None),
                patch.dict(os.environ, {"COGNEE_ENV_FILE": str(env_file)}, clear=True),
                patch(
                    "alice.cognee_native.importlib.import_module",
                    side_effect=fake_import,
                ),
            ):
                bootstrap_cognee_environment()
                os.environ["ALICE_MEMORY_USER_ID"] = str(uuid4())
                with self.assertRaises(CogneeNativeConfigurationError):
                    bootstrap_cognee_environment()

    def test_rejects_when_cognee_resolves_a_different_environment_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            selected = root / "alice.env"
            other = root / "other.env"
            selected.touch()
            other.touch()
            fake_cognee = ModuleType("cognee")
            fake_env_file = SimpleNamespace(resolve_env_file=lambda: str(other))

            def fake_import(module_name: str):
                if module_name == "cognee":
                    return fake_cognee
                if module_name == "cognee.shared.env_file":
                    return fake_env_file
                raise AssertionError(f"Unexpected import: {module_name}")

            with (
                patch.dict(
                    os.environ, {"COGNEE_ENV_FILE": str(selected)}, clear=True
                ),
                patch(
                    "alice.cognee_native.importlib.import_module",
                    side_effect=fake_import,
                ),
            ):
                with self.assertRaises(CogneeNativeConfigurationError):
                    bootstrap_cognee_environment()


class CogneeBootstrapOrderingTests(unittest.IsolatedAsyncioTestCase):
    async def test_gateway_bootstraps_before_resolving_identity(self):
        from alice import memory_gateway

        identity = SimpleNamespace(user_id=uuid4())
        user = SimpleNamespace(id=identity.user_id)

        def bootstrap():
            os.environ["ALICE_MEMORY_USER_ID"] = str(identity.user_id)

        def resolve():
            self.assertEqual(
                os.environ.get("ALICE_MEMORY_USER_ID"), str(identity.user_id)
            )
            return identity

        with (
            patch(
                "alice.memory_gateway.bootstrap_cognee_environment",
                side_effect=bootstrap,
            ) as load_env,
            patch("alice.memory_gateway.resolve_alice_memory_identity", side_effect=resolve),
            patch(
                "alice.memory_gateway.load_alice_cognee_user",
                new=AsyncMock(return_value=user),
            ),
        ):
            resolved_identity, resolved_user = await memory_gateway._authorize_owner()

        load_env.assert_called_once_with()
        self.assertIs(resolved_identity, identity)
        self.assertIs(resolved_user, user)

    async def test_fastapi_lifespan_bootstraps_before_resolving_identity(self):
        from alice import main

        identity = SimpleNamespace(user_id=uuid4())
        application = SimpleNamespace(state=SimpleNamespace())

        def bootstrap():
            os.environ["ALICE_MEMORY_USER_ID"] = str(identity.user_id)

        def resolve():
            self.assertEqual(
                os.environ.get("ALICE_MEMORY_USER_ID"), str(identity.user_id)
            )
            return identity

        with (
            patch(
                "alice.main.bootstrap_cognee_environment", side_effect=bootstrap
            ) as load_env,
            patch("alice.main.resolve_alice_memory_identity", side_effect=resolve),
            patch("alice.main.load_alice_cognee_user", new=AsyncMock()),
        ):
            async with main.lifespan(application):
                self.assertTrue(application.state.memory_identity_ready)

        load_env.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
