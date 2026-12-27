from __future__ import annotations

import re
import zoneinfo
from enum import Enum
from typing import Any, Literal

from croniter import croniter
from datasentinel_domain.enums import Severity
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RuleType(str, Enum):
    NOT_NULL = "not_null"
    NULL_PERCENTAGE = "null_percentage"
    UNIQUE = "unique"
    DUPLICATE_ROWS = "duplicate_rows"
    MIN_VALUE = "min_value"
    MAX_VALUE = "max_value"
    RANGE = "range"
    ACCEPTED_VALUES = "accepted_values"
    REGEX = "regex"
    STRING_LENGTH = "string_length"
    ROW_COUNT = "row_count"
    FRESHNESS = "freshness"
    COLUMN_EXISTS = "column_exists"
    COLUMN_TYPE = "column_type"
    COLUMN_SET = "column_set"
    COLUMN_NULLABILITY = "column_nullability"
    ROW_COUNT_ANOMALY = "row_count_anomaly"
    NULL_RATE_ANOMALY = "null_rate_anomaly"
    SQL_PREDICATE = "sql_predicate"
    DATE_PARSEABLE = "date_parseable"
    DISTRIBUTION_DRIFT = "distribution_drift"
    REFERENTIAL_INTEGRITY = "referential_integrity"


class ScheduleMode(str, Enum):
    ORCHESTRATOR = "orchestrator"
    DATASENTINEL = "datasentinel"


CHECK_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
DURATION_PATTERN = re.compile(r"^(\d+)(s|m|h|d|w)$")
_TYPE_CATEGORIES = Literal[
    "string", "integer", "float", "decimal", "boolean", "date", "timestamp", "json", "other"
]

# Common fields allowed on every check.
COMMON_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "type",
        "name",
        "description",
        "severity",
        "enabled",
        "owner",
        "remediation",
        "timeout_seconds",
    }
)

# Rule-specific fields allowed per rule type. Anything else is rejected.
RULE_FIELDS: dict[RuleType, frozenset[str]] = {
    RuleType.NOT_NULL: frozenset({"column"}),
    RuleType.NULL_PERCENTAGE: frozenset({"column", "max_percentage"}),
    RuleType.UNIQUE: frozenset({"columns"}),
    RuleType.DUPLICATE_ROWS: frozenset({"columns", "max_count", "max_percentage"}),
    RuleType.MIN_VALUE: frozenset({"column", "min"}),
    RuleType.MAX_VALUE: frozenset({"column", "max"}),
    RuleType.RANGE: frozenset({"column", "min", "max", "min_inclusive", "max_inclusive"}),
    RuleType.ACCEPTED_VALUES: frozenset({"column", "values", "allow_null"}),
    RuleType.REGEX: frozenset({"column", "pattern", "allow_null"}),
    RuleType.STRING_LENGTH: frozenset({"column", "min_length", "max_length", "allow_null"}),
    RuleType.ROW_COUNT: frozenset({"min_rows", "max_rows"}),
    RuleType.FRESHNESS: frozenset({"column", "max_delay", "allow_future"}),
    RuleType.COLUMN_EXISTS: frozenset({"column"}),
    RuleType.COLUMN_TYPE: frozenset({"column", "types"}),
    RuleType.COLUMN_SET: frozenset({"mode", "columns"}),
    RuleType.COLUMN_NULLABILITY: frozenset({"column", "nullable"}),
    RuleType.ROW_COUNT_ANOMALY: frozenset({"baseline"}),
    RuleType.NULL_RATE_ANOMALY: frozenset({"column", "baseline"}),
    RuleType.SQL_PREDICATE: frozenset({"predicate"}),
    RuleType.DATE_PARSEABLE: frozenset({"column", "target", "allow_null"}),
    RuleType.DISTRIBUTION_DRIFT: frozenset({"column", "method", "threshold", "bins", "min", "max"}),
    RuleType.REFERENTIAL_INTEGRITY: frozenset(
        {"column", "references_asset", "references_column", "allow_null"}
    ),
}

REQUIRED_FIELDS: dict[RuleType, tuple[str, ...]] = {
    RuleType.NOT_NULL: ("column",),
    RuleType.NULL_PERCENTAGE: ("column", "max_percentage"),
    RuleType.UNIQUE: ("columns",),
    RuleType.DUPLICATE_ROWS: ("columns",),
    RuleType.MIN_VALUE: ("column", "min"),
    RuleType.MAX_VALUE: ("column", "max"),
    RuleType.RANGE: ("column",),
    RuleType.ACCEPTED_VALUES: ("column", "values"),
    RuleType.REGEX: ("column", "pattern"),
    RuleType.STRING_LENGTH: ("column",),
    RuleType.ROW_COUNT: (),
    RuleType.FRESHNESS: ("column", "max_delay"),
    RuleType.COLUMN_EXISTS: ("column",),
    RuleType.COLUMN_TYPE: ("column", "types"),
    RuleType.COLUMN_SET: ("mode", "columns"),
    RuleType.COLUMN_NULLABILITY: ("column", "nullable"),
    RuleType.ROW_COUNT_ANOMALY: ("baseline",),
    RuleType.NULL_RATE_ANOMALY: ("column", "baseline"),
    RuleType.SQL_PREDICATE: ("predicate",),
    RuleType.DATE_PARSEABLE: ("column",),
    RuleType.DISTRIBUTION_DRIFT: ("column",),
    RuleType.REFERENTIAL_INTEGRITY: ("column", "references_asset", "references_column"),
}


def parse_duration_seconds(value: str) -> int:
    """Parse a positive duration such as ``30m``, ``2h``, ``1d`` or ``1w``."""
    match = DURATION_PATTERN.match(value.strip())
    if not match:
        raise ValueError(
            f"Invalid duration {value!r}: expected a positive integer followed by s, m, h, d or w"
        )
    amount = int(match.group(1))
    if amount <= 0:
        raise ValueError(f"Duration {value!r} must be greater than zero")
    multiplier = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[match.group(2)]
    return amount * multiplier


def _validate_column(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 128 or any(ord(c) < 32 for c in value):
        raise ValueError("column must be a non-empty string of at most 128 printable characters")
    return value


class BaselineSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: Literal["rolling_median_mad", "iqr"] = "rolling_median_mad"
    lookback_runs: int = Field(default=28, ge=2, le=365)
    min_history: int = Field(default=12, ge=2, le=365)
    sensitivity: float = Field(default=3.5, gt=0, le=50)
    seasonality: Literal["none", "hour_of_day", "day_of_week", "hour_of_week"] = "none"
    absolute_min: float | None = None
    absolute_max: float | None = None

    @model_validator(mode="after")
    def _check_bounds(self) -> BaselineSpec:
        if (
            self.absolute_min is not None
            and self.absolute_max is not None
            and self.absolute_min > self.absolute_max
        ):
            raise ValueError("baseline.absolute_min must be <= baseline.absolute_max")
        return self


class ContractAsset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=512)
    owner: str | None = Field(default=None, max_length=128)
    tags: list[str] = Field(default_factory=list, max_length=32)
    description: str | None = Field(default=None, max_length=2000)


class ContractSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: ScheduleMode = ScheduleMode.ORCHESTRATOR
    cron: str | None = None
    timezone: str = "UTC"

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, value: str) -> str:
        try:
            zoneinfo.ZoneInfo(value)
        except Exception as exc:
            raise ValueError(f"Unknown timezone {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _validate_schedule(self) -> ContractSchedule:
        if self.cron is not None and not croniter.is_valid(self.cron):
            raise ValueError(f"Invalid cron expression {self.cron!r} (5-field cron expected)")
        if self.mode == ScheduleMode.DATASENTINEL and not self.cron:
            raise ValueError("schedule.cron is required when schedule.mode is 'datasentinel'")
        return self


class CheckSpec(BaseModel):
    """A single contract check. Allowed fields depend on ``type``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    type: RuleType
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    severity: Severity = Severity.ERROR
    enabled: bool = True
    owner: str | None = Field(default=None, max_length=128)
    remediation: str | None = Field(default=None, max_length=2000)
    timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    # Rule-specific fields (validated by type below).
    column: str | None = None
    columns: list[str] | None = None
    values: list[Any] | None = None
    allow_null: bool = False
    min: float | None = None
    max: float | None = None
    min_inclusive: bool = True
    max_inclusive: bool = True
    min_length: int | None = Field(default=None, ge=0, le=1_000_000)
    max_length: int | None = Field(default=None, ge=0, le=1_000_000)
    pattern: str | None = Field(default=None, max_length=512)
    max_delay: str | None = None
    allow_future: bool = True
    min_rows: int | None = Field(default=None, ge=0)
    max_rows: int | None = Field(default=None, ge=0)
    max_percentage: float | None = Field(default=None, ge=0, le=100)
    max_count: int | None = Field(default=None, ge=0)
    types: list[_TYPE_CATEGORIES] | None = None
    mode: Literal["allowlist", "denylist"] | None = None
    nullable: bool | None = None
    baseline: BaselineSpec | None = None
    predicate: str | None = Field(default=None, max_length=2000)
    target: Literal["date", "timestamp"] = "timestamp"
    method: Literal["psi", "js"] = "psi"
    threshold: float | None = Field(default=None, gt=0, le=10)
    bins: int = Field(default=10, ge=2, le=50)
    references_asset: str | None = Field(default=None, max_length=512)
    references_column: str | None = Field(default=None, max_length=128)

    @field_validator("id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        if not CHECK_ID_PATTERN.match(value):
            raise ValueError(
                "check id must match ^[a-z0-9][a-z0-9_-]{1,63}$ "
                "(lowercase letters, digits, '-' and '_')"
            )
        return value

    @field_validator("type", mode="before")
    @classmethod
    def _normalise_type(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("severity", mode="before")
    @classmethod
    def _normalise_severity(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("column")
    @classmethod
    def _check_column(cls, value: str | None) -> str | None:
        return None if value is None else _validate_column(value)

    @field_validator("columns")
    @classmethod
    def _check_columns(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [_validate_column(v) for v in value]
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("columns must not contain duplicates")
        return cleaned

    @field_validator("references_column")
    @classmethod
    def _check_references_column(cls, value: str | None) -> str | None:
        return None if value is None else _validate_column(value)

    @field_validator("references_asset")
    @classmethod
    def _check_references_asset(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or any(ord(c) < 32 for c in cleaned):
            raise ValueError("references_asset must be a non-empty asset name")
        return cleaned

    @field_validator("max_delay")
    @classmethod
    def _check_max_delay(cls, value: str | None) -> str | None:
        if value is not None:
            parse_duration_seconds(value)
        return value

    @field_validator("pattern")
    @classmethod
    def _check_pattern(cls, value: str | None) -> str | None:
        if value is not None:
            if not value:
                raise ValueError("pattern must not be empty")
            try:
                re.compile(value)
            except re.error as exc:
                raise ValueError(f"Invalid regular expression: {exc}") from exc
        return value

    @field_validator("values")
    @classmethod
    def _check_values(cls, value: list[Any] | None) -> list[Any] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("values must contain at least one allowed value")
        for item in value:
            if item is None or not isinstance(item, (str, int, float, bool)):
                raise ValueError("accepted_values entries must be strings, numbers or booleans")
            if isinstance(item, str) and len(item) > 512:
                raise ValueError("accepted_values string entries must be at most 512 characters")
        return value

    @model_validator(mode="after")
    def _validate_rule(self) -> CheckSpec:
        rule = self.type
        allowed = COMMON_FIELDS | RULE_FIELDS[rule]

        # Fields that were explicitly provided must be supported by this rule type.
        provided = set(self.model_fields_set)
        required = set(REQUIRED_FIELDS[rule])

        # Defaults that were not explicitly provided are fine, but a caller that
        # sets a rule-specific field on the wrong rule must get an error.
        unsupported = sorted(f for f in (provided & _ALL_RULE_SPECIFIC_FIELDS) - allowed)
        if unsupported:
            raise ValueError(
                f"unsupported_field:{unsupported[0]} — field(s) {', '.join(unsupported)} "
                f"are not supported for rule type '{rule.value}'"
            )

        missing = sorted(f for f in required if f not in provided)
        if missing:
            raise ValueError(
                f"missing_field:{missing[0]} — field(s) {', '.join(missing)} are required "
                f"for rule type '{rule.value}'"
            )

        if rule is RuleType.RANGE:
            if self.min is None and self.max is None:
                raise ValueError("missing_field:min — range requires min and/or max")
            if self.min is not None and self.max is not None and self.min > self.max:
                raise ValueError("min must be <= max")
        if rule is RuleType.STRING_LENGTH:
            if self.min_length is None and self.max_length is None:
                raise ValueError(
                    "missing_field:min_length — string_length requires min_length and/or max_length"
                )
            if (
                self.min_length is not None
                and self.max_length is not None
                and self.min_length > self.max_length
            ):
                raise ValueError("min_length must be <= max_length")
        if rule is RuleType.ROW_COUNT:
            if self.min_rows is None and self.max_rows is None:
                raise ValueError(
                    "missing_field:min_rows — row_count requires min_rows and/or max_rows"
                )
            if (
                self.min_rows is not None
                and self.max_rows is not None
                and self.min_rows > self.max_rows
            ):
                raise ValueError("min_rows must be <= max_rows")
        if rule is RuleType.UNIQUE and (self.columns is None or not self.columns):
            raise ValueError("columns must contain at least one column for unique checks")
        if rule is RuleType.DUPLICATE_ROWS and (self.columns is None or not self.columns):
            raise ValueError("columns must contain at least one column for duplicate_rows checks")
        if rule is RuleType.COLUMN_SET and (self.columns is None or not self.columns):
            raise ValueError("columns must contain at least one column for column_set checks")
        if rule is RuleType.COLUMN_TYPE and (self.types is None or not self.types):
            raise ValueError("types must contain at least one type category")
        if rule is RuleType.SQL_PREDICATE:
            from datasentinel_contracts.sqlpredicate import validate_predicate

            try:
                validate_predicate(self.predicate or "")
            except ValueError as exc:
                raise ValueError(f"field_error:predicate — {exc}") from exc
        if rule is RuleType.NULL_PERCENTAGE and self.max_percentage is None:
            raise ValueError("max_percentage is required")
        if rule is RuleType.DISTRIBUTION_DRIFT:
            if (self.min is None) != (self.max is None):
                raise ValueError(
                    "distribution_drift requires both min and max when fixing bin bounds (or neither)"
                )
            if self.min is not None and self.max is not None and self.min >= self.max:
                raise ValueError("distribution_drift requires min < max")
        if rule is RuleType.REFERENTIAL_INTEGRITY and not self.references_asset:
            raise ValueError("references_asset must not be empty")
        return self

    def label(self) -> str:
        return self.name or self.id

    def storage_dict(self) -> dict[str, Any]:
        """JSON-safe representation containing only fields valid for this rule type.

        Defaults belonging to *other* rule types (e.g. ``allow_null`` on a
        ``not_null`` check) are excluded so the stored JSON can be re-validated.
        """
        allowed = COMMON_FIELDS | RULE_FIELDS[self.type]
        dumped = self.model_dump(mode="json", exclude_none=True)
        return {key: value for key, value in dumped.items() if key in allowed}


_ALL_RULE_SPECIFIC_FIELDS: frozenset[str] = frozenset().union(*RULE_FIELDS.values())


class ContractSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    asset: ContractAsset
    schedule: ContractSchedule = Field(default_factory=ContractSchedule)
    checks: list[CheckSpec] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _unique_check_ids(self) -> ContractSpec:
        seen: dict[str, int] = {}
        for index, check in enumerate(self.checks):
            if check.id in seen:
                raise ValueError(
                    f"duplicate_check_id:{check.id} — check id '{check.id}' is duplicated "
                    f"(first at checks[{seen[check.id]}], again at checks[{index}])"
                )
            seen[check.id] = index
        return self

    def check(self, check_id: str) -> CheckSpec | None:
        for c in self.checks:
            if c.id == check_id:
                return c
        return None
