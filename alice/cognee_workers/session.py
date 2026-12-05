"""Alice-owned lifecycle for the pinned Cognee worker transport.

The upstream harness supplies request correlation, bounded queue waits and
process reaping. Alice deliberately disables automatic respawn/replay: a
transport failure invalidates native handles, and retrying a possibly
non-idempotent write would be unsafe.
"""
from __future__ import annotations

import multiprocessing
from typing import Any, Callable

from cognee_db_workers.harness import Request, Response, SubprocessSession, SubprocessTransportError


class AliceWorkerSession(SubprocessSession):
    """Own one spawned Alice worker; never transparently respawn or replay."""

    DEFAULT_INIT_TIMEOUT = 30.0
    DEFAULT_CALL_TIMEOUT = 120.0
    DEFAULT_SHUTDOWN_TIMEOUT = 5.0

    @classmethod
    def start(
        cls,
        worker_target: Callable[..., None],
        *,
        init_timeout: float = DEFAULT_INIT_TIMEOUT,
        call_timeout: float = DEFAULT_CALL_TIMEOUT,
        shutdown_timeout: float = DEFAULT_SHUTDOWN_TIMEOUT,
    ) -> "AliceWorkerSession":
        if (
            not callable(worker_target)
            or not getattr(worker_target, "__module__", None)
            or not getattr(worker_target, "__qualname__", None)
            or "<locals>" in worker_target.__qualname__
        ):
            raise TypeError("The worker target must be an importable top-level callable.")
        for name, value in (
            ("init_timeout", init_timeout),
            ("call_timeout", call_timeout),
            ("shutdown_timeout", shutdown_timeout),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a positive finite timeout.")
            if value <= 0 or value == float("inf") or value != value:
                raise ValueError(f"{name} must be a positive finite timeout.")

        context = multiprocessing.get_context("spawn")
        request_queue = context.Queue()
        response_queue = context.Queue()
        process = context.Process(
            target=worker_target,
            args=(request_queue, response_queue),
            daemon=True,
        )
        try:
            process.start()
            session = cls(
                process,
                request_queue,
                response_queue,
                init_timeout=float(init_timeout),
                call_timeout=float(call_timeout),
                shutdown_timeout=float(shutdown_timeout),
                respawn_factory=None,
                max_retries=0,
            )
            try:
                session.wait_for_ready()
            except BaseException:
                session.close()
                raise
            return session
        except BaseException:
            if process.pid is not None:
                try:
                    process.join(timeout=float(shutdown_timeout))
                    if process.is_alive():
                        process.terminate()
                        process.join(timeout=float(shutdown_timeout))
                    if process.is_alive():
                        process.kill()
                        process.join(timeout=float(shutdown_timeout))
                except Exception:
                    pass
            cls._close_queue(request_queue)
            cls._close_queue(response_queue)
            raise

    @staticmethod
    def _close_queue(queue: Any) -> None:
        # Avoid blocking finalization if a failed worker left feeder state.
        try:
            queue.cancel_join_thread()
        except (AttributeError, OSError, ValueError):
            pass
        try:
            queue.close()
        except (AttributeError, OSError, ValueError):
            pass

    def call(self, request: Request, timeout: float | None = None) -> Response:
        if timeout is None:
            timeout = self._call_timeout
        try:
            return super().call(request, timeout=timeout)
        except (TimeoutError, SubprocessTransportError):
            self.close()
            raise

    async def call_async(
        self, request: Request, timeout: float | None = None
    ) -> Response:
        if timeout is None:
            timeout = self._call_timeout
        try:
            return await super().call_async(request, timeout=timeout)
        except (TimeoutError, SubprocessTransportError):
            self.close()
            raise

    def close(self) -> None:
        """Close permanently; no future request may reuse or respawn a worker."""
        try:
            super().shutdown(timeout=self._shutdown_timeout)
        finally:
            self._close_queue(self._req_q)
            self._close_queue(self._resp_q)

    def __enter__(self) -> "AliceWorkerSession":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


__all__ = [
    "AliceWorkerSession",
    "Request",
    "Response",
    "SubprocessTransportError",
]
