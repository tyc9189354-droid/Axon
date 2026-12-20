"""Typed wire contracts from docs/spec.md §3–4; no WebSocket handlers yet."""

from datetime import datetime
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    StrictStr,
    TypeAdapter,
    field_validator,
)


class ArtifactReference(TypedDict):
    type: str
    rel_path: str
    description: str


RunMode = Literal["hybrid", "gemini_only", "local_only"]
EventType = Literal[
    "node_start",
    "token_stream",
    "model_switched",
    "usage_update",
    "artifact_created",
    "hitl_required",
    "error",
    "cancelled",
    "done",
]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunRequest(WireModel):
    action: Literal["run"]
    thread_id: UUID
    prompt: StrictStr
    mode: RunMode
    active_skills: list[StrictStr]
    attachments: list[StrictStr]


class HitlResponse(WireModel):
    action: Literal["hitl_response"]
    thread_id: UUID
    decision: Literal["approve", "reject"]
    feedback: StrictStr | None = None


class CancelRequest(WireModel):
    action: Literal["cancel"]
    thread_id: UUID


ClientMessage = Annotated[
    RunRequest | HitlResponse | CancelRequest, Field(discriminator="action")
]
CLIENT_MESSAGE_ADAPTER = TypeAdapter(ClientMessage)


class ServerEvent(WireModel):
    thread_id: UUID
    seq_id: Annotated[StrictInt, Field(ge=1)]
    event_type: EventType
    timestamp: AwareDatetime
    payload: dict[str, JsonValue]

    @field_validator("timestamp", mode="before")
    @classmethod
    def timestamp_is_iso_datetime(cls, value: object) -> object:
        # Pydantic also accepts numeric Unix timestamps by default. The wire
        # contract specifically requires an ISO8601 date/time value.
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError as error:
                raise ValueError("timestamp must be an ISO8601 date/time") from error
        if not isinstance(value, datetime):
            raise ValueError("timestamp must be an ISO8601 date/time")
        return value
