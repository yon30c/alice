from __future__ import annotations

import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from alice.memory_gateway import (
    MemoryDatasetNotFoundError,
    _authorized_datasets,
    _resolve_authorized_dataset,
)


class CogneeNativeDatasetAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    def _fake_cognee_methods(self, callback):
        names = (
            "cognee",
            "cognee.modules",
            "cognee.modules.data",
            "cognee.modules.data.methods",
        )
        modules = {name: ModuleType(name) for name in names}
        for name in names[:-1]:
            modules[name].__path__ = []
        modules["cognee.modules.data.methods"].get_authorized_existing_datasets = callback
        return modules

    async def test_dataset_permission_is_delegated_to_cognee(self):
        user_id = uuid4()
        user = SimpleNamespace(id=user_id)
        dataset_id = uuid4()
        dataset = SimpleNamespace(id=dataset_id, name="personal", owner_id=user_id)
        callback = AsyncMock(return_value=[dataset])
        modules = self._fake_cognee_methods(callback)

        with patch.dict("sys.modules", modules):
            resolved = await _resolve_authorized_dataset(user, "personal", "delete")

        self.assertEqual(resolved, (dataset_id, "personal"))
        callback.assert_awaited_once_with([], "delete", user)

    async def test_foreign_dataset_is_not_exposed_even_if_returned(self):
        user = SimpleNamespace(id=uuid4())
        foreign = SimpleNamespace(id=uuid4(), name="foreign", owner_id=uuid4())
        callback = AsyncMock(return_value=[foreign])
        modules = self._fake_cognee_methods(callback)

        with patch.dict("sys.modules", modules):
            datasets = await _authorized_datasets(user, "read")

        self.assertEqual(datasets, [])

    async def test_unavailable_dataset_is_not_resolved(self):
        user = SimpleNamespace(id=uuid4())
        callback = AsyncMock(return_value=[])
        modules = self._fake_cognee_methods(callback)

        with patch.dict("sys.modules", modules):
            with self.assertRaises(MemoryDatasetNotFoundError):
                await _resolve_authorized_dataset(user, "missing", "read")


if __name__ == "__main__":
    unittest.main()
