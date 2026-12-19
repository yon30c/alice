from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from alice.work.manager import is_langgraph_work


class WorkOrchestratorSelectionTests(unittest.TestCase):
    def test_new_work_defaults_to_langgraph(self) -> None:
        config_path = Path(__file__).parents[1] / "alice" / "config.py"
        spec = importlib.util.spec_from_file_location("alice_test_config", config_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        config = importlib.util.module_from_spec(spec)

        with patch.dict(os.environ, {}, clear=True):
            spec.loader.exec_module(config)

        self.assertEqual(config.WORK_ORCHESTRATOR, "langgraph")

    def test_legacy_environment_override_cannot_select_a_new_work_orchestrator(self) -> None:
        config_path = Path(__file__).parents[1] / "alice" / "config.py"
        spec = importlib.util.spec_from_file_location("alice_test_config_legacy_override", config_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        config = importlib.util.module_from_spec(spec)

        with patch.dict(os.environ, {"ALICE_WORK_ORCHESTRATOR": "legacy"}, clear=True):
            spec.loader.exec_module(config)

        self.assertEqual(config.WORK_ORCHESTRATOR, "langgraph")

    def test_resume_uses_the_persisted_orchestrator_marker(self) -> None:
        self.assertTrue(is_langgraph_work({"orchestrator": "langgraph"}))
        self.assertFalse(is_langgraph_work({"orchestrator": "legacy"}))
        self.assertFalse(is_langgraph_work({"phase_plan_version": 2}))
        self.assertFalse(is_langgraph_work({}))
        self.assertFalse(is_langgraph_work(None))


if __name__ == "__main__":
    unittest.main()
