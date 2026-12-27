from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
from typing import Any

from datasentinel_domain.enums import LineageNodeType, Permission
from datasentinel_domain.errors import NotFoundError

from datasentinel_application.access import require_permission
from datasentinel_application.audit import audit
from datasentinel_application.models import LineageEdge, LineageNode, Principal
from datasentinel_application.ports import Repository
from datasentinel_application.transactions import transactional_service


def _now() -> datetime:
    return datetime.now(UTC)


@transactional_service
class LineageService:
    def __init__(self, repo: Repository) -> None:
        self.repo = repo

    def ingest_openlineage(self, principal: Principal, payload: dict[str, Any]) -> dict[str, Any]:
        require_permission(principal, Permission.LINEAGE_WRITE)
        from datasentinel_integrations_openlineage import (
            OpenLineageValidationError,
            parse_openlineage_event,
        )
        from datasentinel_integrations_openlineage.schema import NormalizedLineageEvent

        normalized: NormalizedLineageEvent
        try:
            normalized = parse_openlineage_event(payload)
        except OpenLineageValidationError as exc:
            raise _validation_error(exc.errors) from exc
        now = _now()
        org = principal.organization_id
        job_node = self.repo.upsert_lineage_node(
            org, normalized.job.namespace, normalized.job.name, LineageNodeType.JOB.value, None, now
        )
        edges_touched = 0
        for ds in normalized.inputs:
            node = self.repo.upsert_lineage_node(
                org, ds.namespace, ds.name, LineageNodeType.DATASET.value, None, now
            )
            self.repo.upsert_lineage_edge(
                org, node.id, job_node.id, normalized.run_id, normalized.event_time, now
            )
            edges_touched += 1
        for ds in normalized.outputs:
            node = self.repo.upsert_lineage_node(
                org, ds.namespace, ds.name, LineageNodeType.DATASET.value, None, now
            )
            self.repo.upsert_lineage_edge(
                org, job_node.id, node.id, normalized.run_id, normalized.event_time, now
            )
            edges_touched += 1
        audit(
            self.repo,
            org,
            principal.user_id,
            "lineage.event_ingested",
            "lineage_run",
            normalized.run_id,
            {
                "event_type": normalized.event_type,
                "job": normalized.job.name,
                "edges": edges_touched,
            },
            now=now,
        )
        self.repo.commit()
        return {
            "accepted": True,
            "event_type": normalized.event_type,
            "run_id": normalized.run_id,
            "job": {"namespace": normalized.job.namespace, "name": normalized.job.name},
            "inputs": len(normalized.inputs),
            "outputs": len(normalized.outputs),
            "edges_touched": edges_touched,
        }

    def ingest_dbt(
        self,
        principal: Principal,
        manifest: dict[str, Any],
        run_results: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        require_permission(principal, Permission.LINEAGE_WRITE)
        from datasentinel_integrations_dbt import (
            DbtArtifactError,
            parse_manifest_lineage,
            parse_run_results,
            parse_test_results,
        )

        from datasentinel_application.dbt_ingest import ingest_dbt_test_results

        try:
            lineage = parse_manifest_lineage(manifest)
            summary = parse_run_results(run_results) if run_results is not None else None
            tests = parse_test_results(manifest, run_results) if run_results is not None else []
        except DbtArtifactError as exc:
            raise _validation_error([{"path": "artifact", "message": str(exc)}]) from exc
        if tests:
            require_permission(principal, Permission.RUNS_CREATE)
        now = _now()
        org = principal.organization_id
        node_by_uid: dict[str, LineageNode] = {}
        for node in lineage.nodes:
            node_by_uid[node.unique_id] = self.repo.upsert_lineage_node(
                org, node.namespace, node.name, LineageNodeType.DATASET.value, None, now
            )
        for edge in lineage.edges:
            up = node_by_uid.get(edge.upstream_id)
            down = node_by_uid.get(edge.downstream_id)
            if up and down:
                self.repo.upsert_lineage_edge(org, up.id, down.id, None, now, now)
        run_id: str | None = None
        test_summary: dict[str, int] | None = None
        if tests:
            run, test_summary = ingest_dbt_test_results(self.repo, principal, tests, now)
            run_id = run.id
        audit(
            self.repo,
            org,
            principal.user_id,
            "lineage.dbt_ingested",
            "lineage",
            "dbt",
            {
                "nodes": len(lineage.nodes),
                "edges": len(lineage.edges),
                "tests": len(tests),
                "run_id": run_id,
            },
            now=now,
        )
        self.repo.commit()
        response: dict[str, Any] = {
            "accepted": True,
            "nodes": len(lineage.nodes),
            "edges": len(lineage.edges),
            "run_results": summary.counts if summary else None,
        }
        if run_id is not None:
            response["run_id"] = run_id
            response["test_results"] = test_summary
        return response

    def get_lineage(self, principal: Principal, asset_id: str, limit: int = 1000) -> dict[str, Any]:
        require_permission(principal, Permission.LINEAGE_READ)
        asset = self.repo.get_asset(principal.organization_id, asset_id)
        if asset is None:
            raise NotFoundError("Asset not found")
        target = self.repo.get_lineage_node_for_asset(asset_id)
        if target is None:
            return {
                "target_node_id": None,
                "nodes": [],
                "edges": [],
                "table": [],
                "truncated": False,
            }
        cap = max(1, min(int(limit), 5000))
        nodes, edges, truncated = self.repo.get_lineage_graph(
            principal.organization_id, node_limit=cap, edge_limit=cap * 2
        )
        node_map = {n.id: n for n in nodes}
        node_map.setdefault(target.id, target)
        fwd: dict[str, list[LineageEdge]] = {}
        rev: dict[str, list[LineageEdge]] = {}
        for edge in edges:
            fwd.setdefault(edge.upstream_node_id, []).append(edge)
            rev.setdefault(edge.downstream_node_id, []).append(edge)

        def traverse(
            start: str, adjacency: dict[str, list[LineageEdge]], forward: bool
        ) -> dict[str, int]:
            depths: dict[str, int] = {}
            queue: deque[tuple[str, int]] = deque([(start, 0)])
            while queue:
                cur, depth = queue.popleft()
                for edge in adjacency.get(cur, []):
                    nxt = edge.downstream_node_id if forward else edge.upstream_node_id
                    if nxt == start or nxt in depths or nxt not in node_map:
                        continue
                    depths[nxt] = depth + 1
                    queue.append((nxt, depth + 1))
            return depths

        upstream = traverse(target.id, rev, False)
        downstream = traverse(target.id, fwd, True)
        included = {target.id} | set(upstream) | set(downstream)
        out_nodes: list[dict[str, Any]] = []
        for node_id in included:
            node = node_map[node_id]
            if node_id == target.id:
                direction, depth = "target", 0
            elif node_id in upstream and node_id in downstream:
                direction, depth = "both", min(upstream[node_id], downstream[node_id])
            elif node_id in upstream:
                direction, depth = "upstream", upstream[node_id]
            else:
                direction, depth = "downstream", downstream[node_id]
            out_nodes.append(
                {
                    "id": node.id,
                    "namespace": node.namespace,
                    "name": node.name,
                    "node_type": node.node_type,
                    "asset_id": node.asset_id,
                    "direction": direction,
                    "depth": depth,
                }
            )
        out_nodes.sort(
            key=lambda n: (n["depth"], 0 if n["direction"] == "target" else 1, n["name"])
        )
        out_edges = [
            {
                "id": e.id,
                "source": e.upstream_node_id,
                "target": e.downstream_node_id,
                "last_run_id": e.last_run_id,
                "observed_at": e.observed_at.isoformat(),
            }
            for e in edges
            if e.upstream_node_id in included and e.downstream_node_id in included
        ]
        table = [
            {
                "id": n["id"],
                "namespace": n["namespace"],
                "name": n["name"],
                "node_type": n["node_type"],
                "direction": n["direction"],
                "depth": n["depth"],
                "asset_id": n["asset_id"],
            }
            for n in out_nodes
        ]
        return {
            "target_node_id": target.id,
            "nodes": out_nodes,
            "edges": out_edges,
            "table": table,
            "truncated": truncated,
        }

    def list_graph(self, principal: Principal, limit: int = 1000) -> dict[str, Any]:
        require_permission(principal, Permission.LINEAGE_READ)
        cap = max(1, min(int(limit), 5000))
        nodes, edges, truncated = self.repo.get_lineage_graph(
            principal.organization_id, node_limit=cap, edge_limit=cap * 2
        )
        return {
            "truncated": truncated,
            "nodes": [
                {
                    "id": n.id,
                    "namespace": n.namespace,
                    "name": n.name,
                    "node_type": n.node_type,
                    "asset_id": n.asset_id,
                }
                for n in nodes
            ],
            "edges": [
                {
                    "id": e.id,
                    "source": e.upstream_node_id,
                    "target": e.downstream_node_id,
                    "last_run_id": e.last_run_id,
                    "observed_at": e.observed_at.isoformat(),
                }
                for e in edges
            ],
        }


def _validation_error(errors: list[dict[str, Any]]) -> Exception:
    from datasentinel_domain.errors import RuleError

    first = errors[0] if errors else {"path": "", "message": "Invalid payload"}
    return RuleError(
        f"{first.get('path') or 'payload'}: {first.get('message')}", code="validation_error"
    )
