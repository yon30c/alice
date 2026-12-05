"""Offline contract tests for Alice's non-replaying worker session."""
from __future__ import annotations

import unittest

from alice.cognee_workers.session import AliceWorkerSession


def _top_level_target(_request_queue, _response_queue) -> None:
    return None


class WorkerSessionContractTests(unittest.TestCase):
    def test_rejects_local_worker_targets(self) -> None:
        def local_target(_request_queue, _response_queue) -> None:
            return None

        with self.assertRaisesRegex(TypeError, "top-level"):
            AliceWorkerSession.start(local_target)

    def test_rejects_unbounded_or_invalid_timeouts(self) -> None:
        for value in (0, -1, float("inf"), float("nan"), True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    AliceWorkerSession.start(_top_level_target, call_timeout=value)

    def test_has_finite_lifecycle_defaults(self) -> None:
        self.assertEqual(AliceWorkerSession.DEFAULT_INIT_TIMEOUT, 30.0)
        self.assertEqual(AliceWorkerSession.DEFAULT_CALL_TIMEOUT, 120.0)
        self.assertEqual(AliceWorkerSession.DEFAULT_SHUTDOWN_TIMEOUT, 5.0)


if __name__ == "__main__":
    unittest.main()
