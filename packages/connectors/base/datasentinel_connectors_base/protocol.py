from __future__ import annotations

from typing import Protocol, runtime_checkable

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
)


@runtime_checkable
class DataConnector(Protocol):
    """Stable connector interface implemented by every source adapter.

    Connectors must prefer source-side execution (SQL pushdown / lazy scans)
    and return aggregate metrics only. Secrets never appear in returned models
    or error messages.
    """

    def get_capabilities(self) -> ConnectorCapabilities: ...

    def test_connection(self) -> ConnectionTestResult: ...

    def discover_assets(self) -> list[DiscoveredAsset]: ...

    def inspect_schema(self, asset: AssetRef) -> SchemaSnapshot: ...

    def profile(self, asset: AssetRef, options: ProfileOptions) -> ProfileResult: ...

    def execute_check(
        self, asset: AssetRef, check: CompiledCheck, options: ExecutionOptions
    ) -> CheckOutcome: ...

    def close(self) -> None: ...
