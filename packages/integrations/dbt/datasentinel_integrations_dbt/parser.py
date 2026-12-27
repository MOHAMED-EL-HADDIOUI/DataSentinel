from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

_RESOURCE_TYPES = {"model", "seed", "snapshot", "source", "test"}


class _DbtManifest(BaseModel):
    model_config = ConfigDict(extra="allow")
    nodes: dict[str, dict[str, Any]] = Field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = Field(default_factory=dict)
    child_map: dict[str, list[str]] | None = None


class _DbtRunResults(BaseModel):
    model_config = ConfigDict(extra="allow")
    results: list[dict[str, Any]] = Field(default_factory=list)


@dataclass(frozen=True)
class DbtNode:
    unique_id: str
    namespace: str
    name: str
    resource_type: str
    materialized: str | None = None


@dataclass(frozen=True)
class DbtEdge:
    upstream_id: str
    downstream_id: str


@dataclass(frozen=True)
class DbtLineage:
    nodes: list[DbtNode] = field(default_factory=list)
    edges: list[DbtEdge] = field(default_factory=list)


@dataclass(frozen=True)
class DbtRunResult:
    unique_id: str
    status: str
    execution_time: float | None = None
    failures: int | None = None
    message: str | None = None


@dataclass(frozen=True)
class DbtRunSummary:
    results: list[DbtRunResult]
    counts: dict[str, int]


@dataclass(frozen=True)
class DbtTestInfo:
    unique_id: str
    name: str
    attached_node: str | None
    attached_dataset: str | None
    column: str | None
    severity: str
    package_name: str | None = None


@dataclass(frozen=True)
class DbtTestResult:
    unique_id: str
    name: str
    attached_node: str | None
    attached_dataset: str | None
    attached_namespace: str | None
    column: str | None
    severity: str
    status: str  # DataSentinel CheckStatus value: PASSED | FAILED | ERROR | SKIPPED
    raw_status: str
    failures: int
    execution_time_ms: int
    message: str | None


class DbtArtifactError(ValueError):
    pass


def _node_identity(node: dict[str, Any]) -> tuple[str, str, str]:
    database = str(node.get("database") or "default").strip()
    schema = str(node.get("schema") or "").strip()
    identifier = str(node.get("alias") or node.get("identifier") or node.get("name") or "").strip()
    namespace = f"dbt://{database}"
    name = f"{schema}.{identifier}" if schema else identifier
    return namespace, name, str(node.get("resource_type") or "model")


def parse_manifest_lineage(manifest: dict[str, Any]) -> DbtLineage:
    """Extract dataset/job lineage from a dbt manifest.json.

    Mapping:
      - sources/models/seeds/snapshots become DATASET nodes:
        namespace = ``dbt://<database>``, name = ``<schema>.<alias-or-identifier>``
        (this matches the mapping used by dbt's OpenLineage integration).
      - tests are skipped (they are checks, not datasets).
      - ``depends_on.nodes`` entries pointing at other datasets become edges.
    """
    try:
        parsed = _DbtManifest.model_validate(manifest)
    except ValidationError as exc:
        raise DbtArtifactError(
            "Invalid dbt manifest: "
            + "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
            )
        ) from exc

    raw_nodes: dict[str, dict[str, Any]] = {}
    raw_nodes.update(parsed.sources)
    raw_nodes.update(parsed.nodes)

    nodes: dict[str, DbtNode] = {}
    deps: dict[str, list[str]] = {}
    for unique_id, node in raw_nodes.items():
        resource_type = str(node.get("resource_type") or "")
        if resource_type not in _RESOURCE_TYPES or resource_type == "test":
            continue
        namespace, name, rtype = _node_identity(node)
        nodes[unique_id] = DbtNode(
            unique_id=unique_id,
            namespace=namespace,
            name=name,
            resource_type=rtype,
            materialized=node.get("config", {}).get("materialized")
            if isinstance(node.get("config"), dict)
            else None,
        )
        depends = node.get("depends_on") or {}
        upstream = depends.get("nodes") if isinstance(depends, dict) else []
        if isinstance(upstream, list):
            deps[unique_id] = [str(u) for u in upstream]

    edges: list[DbtEdge] = []
    seen: set[tuple[str, str]] = set()
    for downstream_id, upstream_ids in deps.items():
        if downstream_id not in nodes:
            continue
        for upstream_id in upstream_ids:
            if upstream_id in nodes and (upstream_id, downstream_id) not in seen:
                seen.add((upstream_id, downstream_id))
                edges.append(DbtEdge(upstream_id=upstream_id, downstream_id=downstream_id))
    return DbtLineage(nodes=sorted(nodes.values(), key=lambda n: n.unique_id), edges=edges)


_TEST_STATUS_MAP: dict[str, str] = {
    "pass": "PASSED",
    "success": "PASSED",
    "warn": "PASSED",
    "fail": "FAILED",
    "failure": "FAILED",
    "error": "ERROR",
    "skipped": "SKIPPED",
    "skip": "SKIPPED",
}


def _looks_like_test(unique_id: str, node: dict[str, Any] | None) -> bool:
    if node is not None and str(node.get("resource_type") or "") == "test":
        return True
    return unique_id.startswith("test.")


def parse_manifest_tests(manifest: dict[str, Any]) -> dict[str, DbtTestInfo]:
    """Extract test metadata from a dbt manifest keyed by test unique_id."""
    try:
        parsed = _DbtManifest.model_validate(manifest)
    except ValidationError as exc:
        raise DbtArtifactError(
            "Invalid dbt manifest: "
            + "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
            )
        ) from exc
    raw_nodes: dict[str, dict[str, Any]] = {}
    raw_nodes.update(parsed.sources)
    raw_nodes.update(parsed.nodes)
    tests: dict[str, DbtTestInfo] = {}
    for unique_id, node in raw_nodes.items():
        if not _looks_like_test(unique_id, node):
            continue
        depends = node.get("depends_on") or {}
        upstream = depends.get("nodes") if isinstance(depends, dict) else []
        attached_node: str | None = None
        attached_dataset: str | None = None
        if isinstance(upstream, list):
            for dep in upstream:
                dep_id = str(dep)
                if dep_id in raw_nodes:
                    attached_node = dep_id
                    dep_node = raw_nodes[dep_id]
                    _ns, dataset_name, _rtype = _node_identity(dep_node)
                    attached_dataset = dataset_name or None
                    break
        raw_metadata = node.get("test_metadata")
        metadata: dict[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}
        raw_kwargs = metadata.get("kwargs")
        kwargs: dict[str, Any] = raw_kwargs if isinstance(raw_kwargs, dict) else {}
        column = kwargs.get("column_name") or kwargs.get("column")
        if column is not None:
            column = str(column).strip() or None
        raw_config = node.get("config")
        config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
        raw_meta = config.get("meta")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        raw_severity = (
            config.get("severity") or meta.get("severity") or node.get("severity") or "ERROR"
        )
        severity = str(raw_severity).strip().upper()
        if severity == "WARN":
            severity = "WARNING"
        if severity not in {"INFO", "WARNING", "ERROR", "CRITICAL"}:
            severity = "ERROR"
        display_name = str(metadata.get("name") or node.get("name") or unique_id)
        tests[unique_id] = DbtTestInfo(
            unique_id=unique_id,
            name=display_name,
            attached_node=attached_node,
            attached_dataset=attached_dataset,
            column=column,
            severity=severity,
            package_name=str(node.get("package_name")) if node.get("package_name") else None,
        )
    return tests


def parse_test_results(
    manifest: dict[str, Any], run_results: dict[str, Any]
) -> list[DbtTestResult]:
    """Combine manifest test metadata with run_results test outcomes.

    Only entries representing dbt tests are returned; model/seed executions are ignored.
    """
    tests = parse_manifest_tests(manifest)
    try:
        parsed = _DbtRunResults.model_validate(run_results)
    except ValidationError as exc:
        raise DbtArtifactError(
            "Invalid dbt run_results: "
            + "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
            )
        ) from exc
    raw_manifest = _DbtManifest.model_validate(manifest)
    all_raw: dict[str, dict[str, Any]] = {}
    all_raw.update(raw_manifest.sources)
    all_raw.update(raw_manifest.nodes)

    results: list[DbtTestResult] = []
    seen: set[str] = set()
    for item in parsed.results:
        unique_id = str(item.get("unique_id") or "")
        if not unique_id or unique_id in seen:
            continue
        raw_node = all_raw.get(unique_id)
        if raw_node is not None:
            if not _looks_like_test(unique_id, raw_node):
                continue
        elif not (unique_id.startswith("test.") or unique_id in tests):
            continue
        seen.add(unique_id)
        info = tests.get(unique_id)
        raw_status = str(item.get("status") or "error").strip().lower()
        status = _TEST_STATUS_MAP.get(raw_status, "ERROR")
        severity = info.severity if info else "ERROR"
        if raw_status == "warn" and severity == "ERROR":
            severity = "WARNING"
        failures_raw = item.get("failures")
        failures = int(failures_raw) if isinstance(failures_raw, int) else 0
        exec_time = item.get("execution_time")
        execution_ms = int(float(exec_time) * 1000) if isinstance(exec_time, (int, float)) else 0
        attached_namespace: str | None = None
        if info and info.attached_node and info.attached_node in all_raw:
            attached_namespace = _node_identity(all_raw[info.attached_node])[0]
        message_raw = item.get("message")
        message = str(message_raw)[:1000] if message_raw is not None else None
        results.append(
            DbtTestResult(
                unique_id=unique_id,
                name=info.name if info else unique_id,
                attached_node=info.attached_node if info else None,
                attached_dataset=info.attached_dataset if info else None,
                attached_namespace=attached_namespace,
                column=info.column if info else None,
                severity=severity,
                status=status,
                raw_status=raw_status,
                failures=failures,
                execution_time_ms=max(execution_ms, 0),
                message=message,
            )
        )
    return results


def parse_run_results(run_results: dict[str, Any]) -> DbtRunSummary:
    try:
        parsed = _DbtRunResults.model_validate(run_results)
    except ValidationError as exc:
        raise DbtArtifactError(
            "Invalid dbt run_results: "
            + "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:3]
            )
        ) from exc
    results: list[DbtRunResult] = []
    for item in parsed.results:
        unique_id = str(item.get("unique_id") or "")
        if not unique_id:
            continue
        execution_time = item.get("execution_time")
        failures = item.get("failures")
        results.append(
            DbtRunResult(
                unique_id=unique_id,
                status=str(item.get("status") or "unknown"),
                execution_time=float(execution_time)
                if isinstance(execution_time, (int, float))
                else None,
                failures=int(failures) if isinstance(failures, int) else None,
                message=str(item.get("message"))[:500] if item.get("message") is not None else None,
            )
        )
    counts = dict(Counter(r.status for r in results))
    return DbtRunSummary(results=results, counts=counts)
