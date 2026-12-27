from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Literal

from datasentinel_domain.enums import CheckStatus, SourceType
from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


def to_jsonable(value: Any) -> Any:
    """Convert database result scalars to JSON-safe Python values."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, datetime):
        return value.isoformat()
    from decimal import Decimal

    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    return str(value)


class ConnectorCapabilities(BaseModel):
    source_type: SourceType
    sql_pushdown: bool = True
    sampling: bool = True
    approximate_distinct: bool = False
    read_only_transactions: bool = True
    query_cancellation: bool = False
    schema_inspection: bool = True
    profile_strategies: list[str] = Field(default_factory=lambda: ["FULL", "SAMPLE"])
    check_rules: list[str] = Field(default_factory=list)
    notes: str | None = None


class AssetRef(BaseModel):
    qualified_name: str
    namespace: str | None = None
    asset_type: str = "table"
    owner: str | None = None
    tags: list[str] = Field(default_factory=list)


class SchemaColumn(BaseModel):
    name: str
    data_type: str
    type_category: str
    is_nullable: bool = True
    ordinal_position: int = 0


class SchemaSnapshot(BaseModel):
    columns: list[SchemaColumn]
    fingerprint: str


def schema_fingerprint(columns: list[SchemaColumn]) -> str:
    payload = [
        {
            "name": c.name,
            "data_type": c.data_type.strip().lower(),
            "type_category": c.type_category,
            "is_nullable": c.is_nullable,
        }
        for c in sorted(columns, key=lambda c: c.name)
    ]
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def new_schema_snapshot(columns: list[SchemaColumn]) -> SchemaSnapshot:
    ordered = sorted(columns, key=lambda c: (c.ordinal_position, c.name))
    return SchemaSnapshot(columns=ordered, fingerprint=schema_fingerprint(ordered))


def categorize_type(raw_type: str) -> str:
    """Map a connector-specific type name to a portable category."""
    t = raw_type.strip().lower()
    base = t.split("(")[0].strip()
    if base in {"bool", "boolean"}:
        return "boolean"
    if base in {
        "int",
        "int2",
        "int4",
        "int8",
        "integer",
        "bigint",
        "smallint",
        "tinyint",
        "hugeint",
        "mediumint",
        "utinyint",
        "usmallint",
        "uinteger",
        "ubigint",
        "serial",
        "bigserial",
        "smallserial",
        "int1",
        "int16",
        "int32",
        "int64",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
    } or base.startswith(("int", "uint", "tinyint", "smallint", "bigint")):
        return "integer"
    if base in {
        "real",
        "float",
        "float4",
        "float8",
        "double",
        "double precision",
    } or base.startswith("float"):
        return "float"
    if base in {"numeric", "decimal", "number"} or base.startswith(("numeric", "decimal")):
        return "decimal"
    if base == "date":
        return "date"
    if base.startswith("timestamp") or base == "datetime" or base.startswith("timestamptz"):
        return "timestamp"
    if base in {"json", "jsonb"} or base.startswith("json"):
        return "json"
    if base in {
        "text",
        "varchar",
        "char",
        "character",
        "character varying",
        "bpchar",
        "string",
        "uuid",
        "enum",
        "set",
        "longtext",
        "mediumtext",
        "tinytext",
        "citext",
        "name",
    } or base.startswith(("varchar", "char", "character")):
        return "string"
    return "other"


class DiscoveredAsset(BaseModel):
    qualified_name: str
    namespace: str | None
    asset_type: Literal["table", "view", "file", "query"] = "table"
    schema_snapshot: SchemaSnapshot | None = None
    owner: str | None = None
    tags: list[str] = Field(default_factory=list)
    description: str | None = None


class ConnectionTestResult(BaseModel):
    ok: bool
    message: str
    latency_ms: int = 0
    server_version: str | None = None
    capabilities: ConnectorCapabilities | None = None


class ProfileOptions(BaseModel):
    strategy: Literal["FULL", "SAMPLE", "INCREMENTAL"] = "FULL"
    sample_percent: float = Field(default=10.0, gt=0, le=100)
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    include_top_values: bool = False
    top_values_limit: int = Field(default=5, ge=1, le=20)
    excluded_columns: list[str] = Field(default_factory=list)
    # INCREMENTAL strategy: monotonic numeric/temporal column to filter on.
    # ``incremental_since`` is injected by the worker from the previous
    # incremental profile's watermark; API clients should not set it.
    incremental_column: str | None = None
    incremental_since: str | float | int | None = None

    def model_post_init(self, __context: Any) -> None:
        if self.strategy == "INCREMENTAL":
            if not self.incremental_column or not self.incremental_column.strip():
                raise ValueError(
                    "incremental_column is required for the INCREMENTAL profile strategy"
                )
            self.incremental_column = self.incremental_column.strip()


class ColumnProfile(BaseModel):
    name: str
    data_type: str
    type_category: str
    is_nullable: bool
    null_count: int | None = None
    null_percentage: float | None = None
    distinct_count: int | None = None
    distinct_is_approximate: bool = False
    min_value: Any = None
    max_value: Any = None
    mean: float | None = None
    stddev: float | None = None
    quantiles: dict[str, float] = Field(default_factory=dict)
    min_length: int | None = None
    max_length: int | None = None
    avg_length: float | None = None
    top_values: list[dict[str, Any]] | None = None
    histogram: list[dict[str, Any]] | None = None


class TableProfile(BaseModel):
    row_count: int
    column_count: int
    schema_fingerprint: str
    size_bytes: int | None = None
    freshness_column: str | None = None
    freshness_max_value: str | None = None
    strategy: Literal["FULL", "SAMPLE", "INCREMENTAL"] = "FULL"
    is_exact: bool = True
    sample_percent: float | None = None
    incremental_column: str | None = None
    incremental_watermark: str | None = None
    columns: list[ColumnProfile] = Field(default_factory=list)
    collected_at: datetime = Field(default_factory=utcnow)
    duration_ms: int = 0
    connector: str = ""
    notes: list[str] = Field(default_factory=list)


class ProfileResult(BaseModel):
    schema_snapshot: SchemaSnapshot
    table: TableProfile
    distinct_approximate: bool = False


class CompiledCheck(BaseModel):
    check_key: str
    rule_type: str
    params: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = 30.0


class ExecutionOptions(BaseModel):
    timeout_seconds: float = 30.0


class CheckOutcome(BaseModel):
    status: CheckStatus
    observed: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, Any] = Field(default_factory=dict)
    message: str | None = None
    error_code: str | None = None
    duration_ms: int = 0
