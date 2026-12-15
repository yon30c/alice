"""Shared local inference gate and per-generation context."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Literal
from uuid import UUID

from alice.config import INFERENCE_QUEUE_TIMEOUT_SECONDS

logger = logging.getLogger("alice.main")

_inference_priority: ContextVar[str | None] = ContextVar(
    "alice_inference_priority", default=None
)
_inference_queue_wait: ContextVar[float] = ContextVar(
    "alice_inference_queue_wait", default=0.0
)
_last_generation_queue_wait: ContextVar[float] = ContextVar(
    "alice_last_generation_queue_wait", default=0.0
)
_last_generation_agent: ContextVar[str] = ContextVar(
    "alice_last_generation_agent", default="unknown"
)
_last_generation_input_tokens: ContextVar[int] = ContextVar(
    "alice_last_generation_input_tokens", default=0
)


class InferenceBusyError(TimeoutError):
    """An interactive turn could not obtain inference capacity in time."""


class InferenceGate:
    """One local inference slot; interactive reservations take precedence over work."""

    def __init__(self) -> None:
        self._condition = asyncio.Condition()
        self._busy = False
        self._interactive_waiters = 0

    @asynccontextmanager
    async def acquire(
        self,
        priority: Literal["INTERACTIVE", "BACKGROUND"],
        *,
        request_id: UUID | None,
        phase_label: str,
    ) -> AsyncIterator[float]:
        # Router and answer generation share this context, so work cannot slip
        # between the two model calls of one interactive turn.
        if priority == "INTERACTIVE" and _inference_priority.get() == "INTERACTIVE":
            yield _inference_queue_wait.get()
            return

        started = time.monotonic()
        async with self._condition:
            if priority == "INTERACTIVE":
                self._interactive_waiters += 1
                try:
                    await asyncio.wait_for(
                        self._condition.wait_for(lambda: not self._busy),
                        timeout=INFERENCE_QUEUE_TIMEOUT_SECONDS,
                    )
                except TimeoutError as error:
                    waited = time.monotonic() - started
                    logger.warning(
                        "Alice inference queue timeout: request_id=%s priority=%s "
                        "phase_label=%s queue_wait_seconds=%.3f",
                        str(request_id) if request_id else "-",
                        priority,
                        phase_label,
                        waited,
                    )
                    raise InferenceBusyError(
                        "Alice está ocupada con otra generación. Tu turno no se ejecutó; "
                        "espera un momento y vuelve a enviarlo."
                    ) from error
                finally:
                    self._interactive_waiters -= 1
                    self._condition.notify_all()
            else:
                await self._condition.wait_for(
                    lambda: not self._busy and self._interactive_waiters == 0
                )
            self._busy = True

        waited = time.monotonic() - started
        priority_token = _inference_priority.set(priority)
        wait_token = _inference_queue_wait.set(waited)
        logger.info(
            "Alice inference acquired: request_id=%s priority=%s phase_label=%s "
            "queue_wait_seconds=%.3f",
            str(request_id) if request_id else "-",
            priority,
            phase_label,
            waited,
        )
        try:
            yield waited
        finally:
            _inference_queue_wait.reset(wait_token)
            _inference_priority.reset(priority_token)
            async with self._condition:
                self._busy = False
                self._condition.notify_all()


_inference_gate = InferenceGate()

