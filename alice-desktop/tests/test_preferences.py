import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alice_desktop import preferences


@unittest.skipUnless(os.name == "nt", "DPAPI is available only on Windows")
class ProtectedApiKeyTests(unittest.TestCase):
    def test_api_key_is_persisted_as_ciphertext_and_can_be_loaded(self):
        api_key = "alice-test-key-" + "x" * 40
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gateway-api-key.dpapi"
            with patch.object(preferences, "API_KEY_PATH", path):
                preferences.save_api_key(api_key)

                self.assertNotIn(api_key.encode("utf-8"), path.read_bytes())
                self.assertEqual(preferences.load_api_key(), api_key)


if __name__ == "__main__":
    unittest.main()
