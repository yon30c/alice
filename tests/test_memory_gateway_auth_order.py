"""Single-user memory identity must be resolved before Cognee is imported."""

from __future__ import annotations

import builtins
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alice.memory_gateway import MemoryGatewayError, _authorize_owner


class MemoryGatewayIdentityOrderTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_single_user_identity_fails_before_cognee_import(self):
        original_import = builtins.__import__

        def reject_cognee_import(name, *args, **kwargs):
            if name.startswith("cognee"):
                raise AssertionError(
                    "Cognee must not be imported when Alice's configured identity is absent."
                )
            return original_import(name, *args, **kwargs)

        with (
            patch.dict(os.environ, {}, clear=True),
            patch("builtins.__import__", side_effect=reject_cognee_import),
        ):
            with self.assertRaises(MemoryGatewayError):
                await _authorize_owner()


if __name__ == "__main__":
    unittest.main()
