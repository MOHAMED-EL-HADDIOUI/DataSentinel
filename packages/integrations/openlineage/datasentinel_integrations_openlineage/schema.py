from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

EventType = Literal["START", "RUNNING", "COMPLETE", "ABORT", "FAIL", "OTHER"]


class OpenLineageDataset(BaseModel):
    model_config = ConfigDict(extra="allow")

    namespace: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=512)


class OpenLineageJob(BaseModel):
    model_config = ConfigDict(extra="allow")

    namespace: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=512)


class OpenLineageRun(BaseModel):
    model_config = ConfigDict(extra="allow")

    runId: str = Field(min_length=1, max_length=128)


class OpenLineageEvent(BaseModel):
    """Structural subset of the OpenLineage RunEvent used for ingestion."""

    model_config = ConfigDict(extra="allow")

    eventType: EventType
    eventTime: str
    run: OpenLineageRun
    job: OpenLineageJob
    inputs: list[OpenLineageDataset] = Field(default_factory=list, max_length=500)
    outputs: list[OpenLineageDataset] = Field(default_factory=list, max_length=500)
    producer: str | None = Field(default=None, max_length=512)
    schemaURL: str | None = Field(default=None, max_length=512)

    @field_validator("eventTime")
    @classmethod
    def _valid_time(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("eventTime must be an ISO-8601 timestamp") from exc
        if parsed.tzinfo is None:
            raise ValueError("eventTime must include a timezone (e.g. trailing Z)")
        return value


@dataclass(frozen=True)
class NormalizedDataset:
    namespace: str
    name: str


@dataclass(frozen=True)
class NormalizedJob:
    namespace: str
    name: str


@dataclass(frozen=True)
class NormalizedLineageEvent:
    event_type: EventType
    event_time: datetime
    run_id: str
    job: NormalizedJob
    inputs: tuple[NormalizedDataset, ...]
    outputs: tuple[NormalizedDataset, ...]


class OpenLineageValidationError(ValueError):
    def __init__(self, errors: list[dict[str, Any]]) -> None:
        self.errors = errors
        super().__init__("Invalid OpenLineage event payload")


def parse_openlineage_event(payload: dict[str, Any]) -> NormalizedLineageEvent:
    try:
        event = OpenLineageEvent.model_validate(payload)
    except ValidationError as exc:
        errors = [
            {
                "path": ".".join(str(p) for p in err.get("loc", ())),
                "message": err.get("msg", "Invalid value"),
            }
            for err in exc.errors()
        ]
        raise OpenLineageValidationError(errors) from exc
    parsed_time = datetime.fromisoformat(event.eventTime.replace("Z", "+00:00"))
    if parsed_time.tzinfo is None:
        parsed_time = parsed_time.replace(tzinfo=UTC)
    return NormalizedLineageEvent(
        event_type=event.eventType,
        event_time=parsed_time,
        run_id=event.run.runId,
        job=NormalizedJob(namespace=event.job.namespace, name=event.job.name),
        inputs=tuple(NormalizedDataset(namespace=d.namespace, name=d.name) for d in event.inputs),
        outputs=tuple(NormalizedDataset(namespace=d.namespace, name=d.name) for d in event.outputs),
    )
