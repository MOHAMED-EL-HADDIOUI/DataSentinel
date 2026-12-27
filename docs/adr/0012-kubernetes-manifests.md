# ADR-0012: Raw Kubernetes manifests + Kustomize for single-cluster deployments

- Status: Accepted
- Date: 2026-12-21
- Owners: System Architect, Security Engineer

## Context

v0.1.0 shipped Dockerfiles and Docker Compose profiles A/B, with no Kubernetes deployment artefacts. Production users on Kubernetes need reproducible manifests for API, worker, scheduler, web, migration, PostgreSQL/Valkey (or external equivalents), ingress, probes, resources and security contexts without adopting a heavyweight chart ecosystem immediately.

## Decision

- Provide raw manifests under `deployments/kubernetes/` orchestrated by a single `kustomization.yaml`:
  - Namespace, ServiceAccount (`automountServiceAccountToken: false`), ConfigMap, example Secret (not applied by kustomization), PostgreSQL StatefulSet + Service, Valkey Deployment + Service, API/Worker/Scheduler/Web Deployments and Services, Alembic migration Job, Ingress.
  - Image transformer in kustomization for `ghcr.io/your-org/datasentinel-api` / `-web` with tag `0.1.0`; placeholders documented for users to override.
  - Application pods run as non-root UID/GID 10001 (Dockerfiles create `app` with explicit 10001), drop ALL capabilities, disallow privilege escalation, set `seccompProfile: RuntimeDefault`, disable service-account token mounts, set requests/limits, probes and `/tmp` emptyDir mounts. API/worker/scheduler/migration use read-only root filesystems.
  - API Deployment has 2 replicas with `maxUnavailable: 0` rolling updates and readiness/liveness/startup probes; web 2 replicas; worker 2 replicas × concurrency 2 with Celery `inspect ping` liveness; scheduler exactly 1 replica Recreate.
  - Migration Job runs `alembic upgrade head`, with Argo CD sync-hook annotations and documented manual recreate on image upgrades (Jobs are immutable).
  - PostgreSQL/Valkey manifests are single-node convenience defaults for evaluation/small teams; docs explicitly recommend managed PostgreSQL/Redis for HA production and removing those resources from kustomization.
- Ingress exposes web (`datasentinel.example.com`) and API (`api.datasentinel.example.com`) with nginx-class annotations and TLS secret placeholder.

## Alternatives considered

- Helm chart: deferred — adds templating/tooling without immediate need; raw manifests + Kustomize are transparent and Argo CD/kubectl friendly. A Helm chart can wrap these later.
- Operator/CRDs: rejected for v0.1 — out of scope.
- Bundling PostgreSQL HA (Patroni/CloudNativePG) and Redis Sentinel: rejected — prefer managed services or operator choices; documented as production recommendation.

## Consequences

- `kubectl apply -f <(kustomize build deployments/kubernetes)` deploys the stack after supplying Secret, hosts, TLS secret and registry image names.
- Pod Security namespace enforces `baseline` (Postgres/Valkey official images are not restricted-compatible), while application pods use restricted-style contexts.
- No CI workflow currently applies manifests to a cluster (no cluster credentials); validation is static (`kubeconform -strict` and `kustomize build`). A future CI job can run `kubectl apply --dry-run=server` against a kind cluster.

## Validation

2026-12-21: `kubeconform v0.8.0 -strict -summary` over all manifest files (16 resources valid; `kustomization.yaml` is not a Kubernetes resource) and over `kustomize v5.8.3 build deployments/kubernetes` output (15 resources valid, 0 errors).
