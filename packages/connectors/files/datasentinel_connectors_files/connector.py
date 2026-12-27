from __future__ import annotations

import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import duckdb
from datasentinel_connectors_base.errors import (
    ConnectorError,
    ConnectorNotFoundError,
    ConnectorPermanentError,
    ConnectorTransientError,
    ConnectorUnsafeError,
)
from datasentinel_connectors_base.models import (
    AssetRef,
    CheckOutcome,
    CompiledCheck,
    ConnectionTestResult,
    ConnectorCapabilities,
    DiscoveredAsset,
    ExecutionOptions,
    ProfileOptions,
    ProfileResult,
    SchemaSnapshot,
    new_schema_snapshot,
)
from datasentinel_connectors_base.rule_sql import SUPPORTED_RULES
from datasentinel_connectors_duckdb.connector import DuckDBRunner, quote_sql_string
from datasentinel_domain.enums import SourceType

_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "csv": (".csv",),
    "parquet": (".parquet",),
    "jsonl": (".jsonl", ".ndjson"),
}
_MULTI_EXT = (".csv", ".parquet", ".jsonl", ".ndjson")


def file_type_for_source(source_type: str) -> str:
    if source_type not in _EXTENSIONS:
        raise ConnectorPermanentError(
            f"Unsupported file source type {source_type!r}", code="invalid_config"
        )
    return source_type


def _resolve_root(raw: str, allowed_roots: Sequence[str | Path]) -> Path:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ConnectorPermanentError("File source requires a 'path'", code="invalid_config")
    try:
        resolved = Path(raw).resolve(strict=True)
    except FileNotFoundError as exc:
        raise ConnectorNotFoundError(
            "Configured file or directory does not exist", code="file_not_found"
        ) from exc
    except OSError as exc:
        raise ConnectorUnsafeError("Configured path cannot be resolved") from exc
    roots = [Path(r).resolve() for r in allowed_roots if str(r).strip()]
    for allowed in roots:
        if resolved == allowed or allowed in resolved.parents:
            return resolved
    raise ConnectorUnsafeError(
        "Path is outside the directories allowed for local file sources "
        "(configure DATASENTINEL_ALLOWED_FILE_ROOTS)",
        code="path_not_allowed",
    )


class FilesConnector:
    """Read-only connector over local CSV/Parquet/JSONL files.

    Config: ``{"path": "<file or directory within allowed_file_roots>"}``.
    Files are never copied into DataSentinel: DuckDB scans them lazily at source.
    """

    def __init__(
        self,
        config: dict[str, Any],
        allowed_file_roots: Sequence[str | Path],
        source_type: str,
    ) -> None:
        self.file_type = file_type_for_source(source_type)
        self.source_type = source_type
        engine = str(config.get("engine") or "duckdb").strip().lower()
        if engine not in {"duckdb", "polars"}:
            raise ConnectorPermanentError(
                "File source 'engine' must be 'duckdb' (default) or 'polars'", code="invalid_config"
            )
        if engine == "polars" and self.file_type not in {"csv", "parquet"}:
            raise ConnectorPermanentError(
                "The Polars profiling engine supports CSV and Parquet file sources only",
                code="invalid_config",
            )
        self.engine = engine
        self.root = _resolve_root(str(config.get("path", "")), allowed_file_roots)
        self.allowed_roots = [Path(r).resolve() for r in allowed_file_roots if str(r).strip()]
        if self.root.is_file():
            if self.root.suffix.lower() not in _EXTENSIONS[self.file_type]:
                raise ConnectorPermanentError(
                    f"File '{self.root.name}' does not match source type '{self.file_type}'",
                    code="invalid_config",
                )
        elif not self.root.is_dir():
            raise ConnectorPermanentError(
                "Configured path must be a file or directory", code="invalid_config"
            )
        self._runner: DuckDBRunner | None = None

    def _connect(self) -> DuckDBRunner:
        if self._runner is None:
            try:
                conn = duckdb.connect(":memory:")
            except duckdb.Error as exc:
                raise ConnectorTransientError(
                    "Unable to initialise local DuckDB engine", code="connect_failed"
                ) from exc
            self._runner = DuckDBRunner(conn)
        return self._runner

    def close(self) -> None:
        if self._runner is not None:
            self._runner.close()
        self._runner = None

    def get_capabilities(self) -> ConnectorCapabilities:
        return ConnectorCapabilities(
            source_type=SourceType(self.source_type),
            sql_pushdown=True,
            sampling=True,
            approximate_distinct=False,
            read_only_transactions=True,
            query_cancellation=True,
            schema_inspection=True,
            profile_strategies=["FULL", "SAMPLE"],
            check_rules=sorted(SUPPORTED_RULES),
            notes=(
                "Local files are scanned lazily by DuckDB (default) or Polars when the source "
                "config sets engine='polars' for CSV/Parquet profiling; no raw rows are copied "
                "into the metadata database. DuckDB SAMPLE uses Bernoulli random() sampling; "
                "Polars SAMPLE draws one seeded random sample."
            ),
        )

    def test_connection(self) -> ConnectionTestResult:
        started = time.perf_counter()
        try:
            files = self._list_files()
            if not files:
                return ConnectionTestResult(
                    ok=False,
                    message=f"No {'/'.join(_EXTENSIONS[self.file_type])} files found under the configured path",
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    capabilities=self.get_capabilities(),
                )
            runner = self._connect()
            runner.query("SELECT 1", timeout=5)
        except ConnectorError as exc:
            return ConnectionTestResult(
                ok=False,
                message=exc.message,
                latency_ms=int((time.perf_counter() - started) * 1000),
                capabilities=self.get_capabilities(),
            )
        return ConnectionTestResult(
            ok=True,
            message=f"Found {len(files)} readable {self.file_type.upper()} file(s)",
            latency_ms=int((time.perf_counter() - started) * 1000),
            server_version=None,
            capabilities=self.get_capabilities(),
        )

    def _within_allowed(self, path: Path) -> bool:
        resolved = path.resolve()
        return any(resolved == r or r in resolved.parents for r in self.allowed_roots)

    def _list_files(self) -> list[Path]:
        suffixes = _EXTENSIONS[self.file_type]
        if self.root.is_file():
            return [self.root] if self.root.suffix.lower() in suffixes else []
        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in sorted(filenames):
                if name.startswith("."):
                    continue
                candidate = Path(dirpath) / name
                if candidate.suffix.lower() not in suffixes:
                    continue
                resolved = candidate.resolve()
                if not resolved.is_file():
                    continue
                # Skip symlinks whose target escapes allowed roots or the source root.
                if not (
                    self._within_allowed(resolved)
                    and (resolved == self.root or self.root in resolved.parents)
                ):
                    continue
                files.append(resolved)
        return files

    def _qualified_name(self, path: Path) -> str:
        if self.root.is_file():
            return self.root.name
        return path.resolve().relative_to(self.root).as_posix()

    def _path_for_asset(self, asset: AssetRef) -> Path:
        qn = asset.qualified_name
        if not qn or "\x00" in qn or qn.startswith("/") or "\\" in qn:
            raise ConnectorNotFoundError("Asset not found", code="asset_not_found")
        parts = Path(qn).parts
        if any(part in ("..", ".", "") for part in parts) or len(parts) == 0:
            raise ConnectorNotFoundError("Asset not found", code="asset_not_found")
        if self.root.is_file():
            candidate = self.root if qn == self.root.name else None
        else:
            candidate = self.root.joinpath(*parts)
        if candidate is None or candidate.suffix.lower() not in _EXTENSIONS[self.file_type]:
            raise ConnectorNotFoundError("Asset not found", code="asset_not_found")
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError) as exc:
            raise ConnectorNotFoundError(
                "Asset file no longer exists", code="asset_not_found"
            ) from exc
        if not resolved.is_file() or not self._within_allowed(resolved):
            raise ConnectorNotFoundError("Asset not found", code="asset_not_found")
        if self.root.is_dir() and not (resolved == self.root or self.root in resolved.parents):
            raise ConnectorNotFoundError("Asset not found", code="asset_not_found")
        return resolved

    def _scan_sql(self, path: Path) -> str:
        literal = quote_sql_string(path.as_posix())
        if self.file_type == "csv":
            return f"read_csv_auto({literal})"
        if self.file_type == "parquet":
            return f"read_parquet({literal})"
        return f"read_json_auto({literal})"

    def _scan_for_asset(self, asset: AssetRef) -> str:
        return self._scan_sql(self._path_for_asset(asset))

    def discover_assets(self) -> list[DiscoveredAsset]:
        files = self._list_files()
        if not files:
            raise ConnectorNotFoundError(
                f"No {'/'.join(_EXTENSIONS[self.file_type])} files found under the configured path",
                code="no_files",
            )
        assets: list[DiscoveredAsset] = []
        runner = self._connect()
        for path in files:
            qualified = self._qualified_name(path)
            if self.root.is_file():
                namespace = None
            else:
                parent = Path(qualified).parent.as_posix()
                namespace = "" if parent == "." else parent
            AssetRef(qualified_name=qualified, namespace=namespace or "", asset_type="file")
            scan = self._scan_sql(path)
            try:
                columns = runner.describe(scan, timeout=20)
                snapshot = new_schema_snapshot(columns) if columns else None
            except ConnectorError:
                snapshot = None
            assets.append(
                DiscoveredAsset(
                    qualified_name=qualified,
                    namespace=namespace,
                    asset_type="file",
                    schema_snapshot=snapshot,
                )
            )
        return assets

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot:
        runner = self._connect()
        scan = self._scan_for_asset(asset)
        try:
            columns = runner.describe(scan, timeout=20)
        except ConnectorNotFoundError:
            raise
        except ConnectorPermanentError as exc:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' could not be read as {self.file_type.upper()}",
                code="asset_not_found",
            ) from exc
        if not columns:
            raise ConnectorNotFoundError(
                f"Asset '{asset.qualified_name}' has no discoverable columns",
                code="asset_not_found",
            )
        return new_schema_snapshot(columns)

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult:
        path = self._path_for_asset(asset)
        schema = self.inspect_schema(asset)
        try:
            size_bytes = path.stat().st_size
        except OSError:
            size_bytes = None
        if self.engine == "polars":
            try:
                import polars as pl
                from datasentinel_profiler import run_polars_profile
            except ImportError as exc:  # pragma: no cover - dependency is installed in workspace
                raise ConnectorPermanentError(
                    "Polars is required for engine='polars' file sources", code="invalid_config"
                ) from exc
            try:
                if self.file_type == "parquet":
                    frame = pl.scan_parquet(str(path))
                else:
                    frame = pl.scan_csv(str(path), try_parse_dates=True)
                return run_polars_profile(
                    frame=frame,
                    schema=schema,
                    options=options,
                    connector_name=f"files:{self.file_type}:polars",
                    size_bytes=size_bytes,
                )
            except ConnectorError:
                raise
            except Exception as exc:
                raise ConnectorPermanentError(
                    f"Polars could not profile '{asset.qualified_name}': "
                    f"{str(exc).splitlines()[0][:200]}",
                    code="query_failed",
                ) from exc
        runner = self._connect()
        return runner.profile_from_source(
            self._scan_sql(path),
            schema,
            options,
            connector_name=f"files:{self.file_type}",
            size_bytes=size_bytes,
        )

    def from_clause_for(self, qualified_name: str) -> str:
        path = self._path_for_asset(AssetRef(qualified_name=qualified_name, asset_type="file"))
        return self._scan_sql(path)

    def execute_check(
        self, asset: AssetRef, check: CompiledCheck, options: ExecutionOptions
    ) -> CheckOutcome:
        scan = self._scan_for_asset(asset)
        runner = self._connect()
        return runner.execute_check_from_source(
            asset, scan, check, options, from_resolver=self.from_clause_for
        )
