"""Pydantic request models for Alice's chat API."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, PrivateAttr, model_validator

from alice.config import APP_MODEL_ID

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatCompletionRequest(BaseModel):
    _telegram_chat_id: int | None = PrivateAttr(default=None)

    model: str = APP_MODEL_ID
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    stream: bool = False
    conversation_id: UUID | None = None
    conversation_action: Literal["create", "continue"] | None = None
    request_id: UUID | None = None

    @model_validator(mode="after")
    def validate_persistent_contract(self) -> ChatCompletionRequest:
        persistent_fields = {
            "conversation_id",
            "conversation_action",
            "request_id",
        }
        provided = persistent_fields.intersection(self.model_fields_set)
        values = (self.conversation_id, self.conversation_action, self.request_id)
        if provided and (
            len(provided) != len(persistent_fields)
            or any(value is None for value in values)
        ):
            raise ValueError(
                "conversation_id, conversation_action, and request_id must be provided together."
            )
        if self.conversation_id is not None:
            if len(self.messages) != 1 or self.messages[0].role != "user":
                raise ValueError(
                    "Persistent requests must contain exactly one new user message."
                )
        return self

    @property
    def is_persistent(self) -> bool:
        return self.conversation_id is not None

