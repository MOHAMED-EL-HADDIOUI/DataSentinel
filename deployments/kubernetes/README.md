# Kubernetes deployment manifests

Raw Kubernetes manifests + Kustomize for a production-shaped single-cluster deployment (profile C in `docs/operations/runbook.md`). All application pods run as non-root UID/GID `10001`, drop Linux capabilities, disable privilege escalation and service-account token mounts, and have resource requests/limits, probes and `/tmp` emptyDir volumes. The API/worker/scheduler/migration containers use read-only root filesystems.

## What is included

| File | Resources |
| --- | --- |
| `namespace.yaml` | Namespace `datasentinel` (Pod Security `baseline` enforce; app pods follow restricted-style settings) |
| `serviceaccount.yaml` | ServiceAccount `datasentinel`, token automount disabled |
| `configmap.yaml` | `datasentinel-config`: production env (rate limiting on Valkey, broker URLs, public/API base URLs, CORS, allowed file roots, timeouts) |
| `secret.example.yaml` | Template Secret (not part of kustomization) — create the real one with `kubectl` or External Secrets |
| `postgres.yaml` | Single-node PostgreSQL 18 StatefulSet (10Gi PVC) + Service — replace with managed PostgreSQL in production; runs the initdb role script on a new PVC |
| `postgres-initdb.yaml` | Initdb script ConfigMap that creates `datasentinel_app` (least-privilege DML runtime role) from `POSTGRES_APP_PASSWORD` |
| `valkey.yaml` | Single Valkey 9 Deployment + Service (Celery broker/result backend and distributed rate limiter) |
| `api.yaml` | API Deployment (2 replicas, rolling update maxUnavailable=0) + Service, `/health/ready` and `/health/live` probes, 5s preStop drain, Prometheus scrape annotations |
| `worker.yaml` | Celery worker Deployment (2 replicas × concurrency 2) with `celery inspect ping` liveness probe |
| `scheduler.yaml` | Celery Beat Deployment (exactly 1 replica, Recreate strategy); scheduler tasks also take PostgreSQL session advisory locks |
| `web.yaml` | Next.js standalone web Deployment (2 replicas) + Service, `/login` probes, 5s preStop drain |
| `pdb.yaml` | PodDisruptionBudgets (`minAvailable: 1`) for API, web and worker replicas |
| `migration-job.yaml` | `alembic upgrade head` Job with Argo CD sync-hook annotations |
| `ingress.yaml` | Ingress for `datasentinel.example.com` → web and `api.datasentinel.example.com` → API, TLS secret `datasentinel-tls` |
| `kustomization.yaml` | Resource list + image tag transformer (`ghcr.io/your-org/datasentinel-{api,web}`) |

## Prerequisites

- Kubernetes 1.27+ with an ingress controller (manifests assume ingress-nginx; adapt `ingressClassName`/annotations), a default StorageClass for the PostgreSQL PVC, and cert-manager or pre-created TLS secret `datasentinel-tls` in namespace `datasentinel`.
- Images pushed to your registry. Build/push via the release workflow (GHCR `ghcr.io/<owner>/<repo>-api` and `-web`) or locally, then update `images` in `kustomization.yaml` (or `kustomize edit set image ...`).
- Recommended production: managed PostgreSQL (backups/PITR, HA) and managed Redis/Valkey or a dedicated HA Valkey deployment. Remove `postgres.yaml`/`postgres-initdb.yaml`/`valkey.yaml` from `resources` and point `DATABASE_URL` (migration owner role), `DATABASE_URL_APP` (runtime role), `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `RATE_LIMIT_REDIS_URL` at the managed endpoints. Provision the runtime role with only `USAGE` on `public` plus `SELECT/INSERT/UPDATE/DELETE` and no `SUPERUSER`/`CREATEDB`/`CREATEROLE`.
- DNS records for `datasentinel.example.com` and `api.datasentinel.example.com` (edit `configmap.yaml`/`ingress.yaml` before applying).

## Deploy

```bash
# 1. Create namespace and the Secret (generate strong values; keep the Fernet key safe).
kubectl create namespace datasentinel --dry-run=client -o yaml | kubectl apply -f -
kubectl -n datasentinel create secret generic datasentinel-secrets \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -base64 32)" \
  --from-literal=POSTGRES_APP_PASSWORD="$(openssl rand -base64 32)" \
  --from-literal=DATABASE_URL='postgresql+psycopg://datasentinel:<owner-password>@postgres:5432/datasentinel' \
  --from-literal=DATABASE_URL_APP='postgresql+psycopg://datasentinel_app:<app-password>@postgres:5432/datasentinel' \
  --from-literal=SESSION_SECRET="$(openssl rand -base64 48)" \
  --from-literal=DATASENTINEL_ENCRYPTION_KEY="$(python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
  --from-literal=DATASENTINEL_METRICS_TOKEN="$(openssl rand -hex 32)" \
  --dry-run=client -o yaml | kubectl apply -f -

# 2. Edit image/repository, hosts, TLS secret and URLs in the manifests.
#    (Set images in kustomization.yaml; update configmap.yaml/ingress.yaml placeholders.)

# 3. Render and apply. The migration Job runs before the API starts rolling out.
kubectl kustomize deployments/kubernetes > /tmp/datasentinel-rendered.yaml
kubectl apply -f /tmp/datasentinel-rendered.yaml

# 4. Watch rollout and verify.
kubectl -n datasentinel get pods,jobs,ingress
kubectl -n datasentinel logs job/datasentinel-migrate
kubectl -n datasentinel port-forward svc/api 8000:8000
curl -s http://127.0.0.1:8000/health/ready
```

Notes:
- Kustomize includes the migration Job; on upgrades the Job spec is immutable. Delete it first (`kubectl -n datasentinel delete job datasentinel-migrate --ignore-not-found`) before re-applying a new image tag, or let Argo CD's `BeforeHookCreation` policy recreate it.
- API/worker/scheduler use `DATABASE_URL_APP` (`datasentinel_app`, least-privilege DML runtime role); only the migration Job uses `DATABASE_URL` (owner/migration role). The initdb script in `postgres-initdb.yaml` creates/grants the runtime role on a new PVC. For an existing PVC, run `deployments/postgres/init-app-role.sh` once against that database (or apply the equivalent `CREATE ROLE`/`GRANT`/`ALTER DEFAULT PRIVILEGES` statements from the runbook) and roll the application pods.
- The API/worker/scheduler share `datasentinel-secrets`; `DATASENTINEL_ENCRYPTION_KEY` must remain stable across restarts/backups or stored source passwords/webhook secrets become undecryptable.
- `DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=false` by default (SSRF protection). Only set it to `true` in `configmap.yaml` if monitored source databases live on private in-cluster addresses.
- `DATASENTINEL_ALLOWED_FILE_ROOTS=/tmp/datasentinel` by default; adjust/read-only mount source volumes for CSV/Parquet/DuckDB sources (or prefer object/database connectors).
- `RATE_LIMIT_BACKEND=valkey` makes all API replicas share rate-limit windows via `RATE_LIMIT_REDIS_URL`. The API fails closed to a per-process window if Valkey is temporarily unreachable (logged warning).
- API/web pods run a 5s preStop drain before SIGTERM so the Service stops routing before Uvicorn/Next shutdown; PodDisruptionBudgets keep one replica during voluntary disruptions. Production HA still requires managed PostgreSQL/Valkey (single-node manifests are for evaluation) and a cluster failover drill.
- SMTP settings (`SMTP_HOST`, etc.) and OTLP endpoint (`OTEL_EXPORTER_OTLP_ENDPOINT`) can be added to the ConfigMap/Secret.
- Prometheus: the API pod annotation scrapes `/system/metrics`; include `X-Metrics-Token` via your scrape config (production hides metrics without `DATASENTINEL_METRICS_TOKEN`).
- Grayscale/hardening: consider NetworkPolicies to restrict ingress to web/api from the ingress controller and egress from worker/api to Postgres, Valkey and source systems.

## Validation performed

Manifests validated in this environment with `kubeconform v0.8.0 -strict` (20 resources valid across 14 files, excluding `kustomization.yaml` which has no Kubernetes schema; secret example included), `kustomize v5.8.3 build` rendered 19 resources that also pass `kubeconform -strict` (all 19 valid), `actionlint 1.7.12 -shellcheck` passed for workflows and `shellcheck 0.12.0` passed for scripts/init role script. `docker buildx build --check` reported no warnings for both Dockerfiles. Full image builds/Trivy remain CI/release checks due sandbox disk limits.
