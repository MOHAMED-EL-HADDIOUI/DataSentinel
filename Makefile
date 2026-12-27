SHELL := /bin/bash
.DEFAULT_GOAL := help
UV := uv
PNPM := pnpm
COMPOSE := docker compose

.PHONY: help setup infra-up infra-down migrate api worker beat web seed seed-pg stop \
	test test-unit test-contract test-integration test-security test-e2e benchmark \
	lint format typecheck check build-web e2e-web export-api generate-api

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

setup: ## Install Python workspace, frontend dependencies and create .env
	$(UV) sync --all-packages
	$(PNPM) install --frozen-lockfile
	@test -f .env || (cp .env.example .env && echo "Created .env — set DATASENTINEL_ENCRYPTION_KEY and SESSION_SECRET before production use")

infra-up: ## Start PostgreSQL 18 and Valkey 9 via Docker Compose
	$(COMPOSE) up -d postgres valkey

infra-down: ## Stop local infrastructure
	$(COMPOSE) down

migrate: ## Apply database migrations
	$(UV) run alembic upgrade head

api: ## Run the FastAPI control plane (reload)
	$(UV) run uvicorn datasentinel_api.main:create_app --factory --reload --host 127.0.0.1 --port 8000

worker: ## Run the Celery worker
	$(UV) run celery -A datasentinel_worker.celery_app:celery_app worker -Q datasentinel --loglevel=INFO --concurrency=2

beat: ## Run the Celery beat scheduler (single instance)
	$(UV) run celery -A datasentinel_worker.celery_app:celery_app beat --loglevel=INFO --schedule=/tmp/datasentinel-celerybeat-schedule

web: ## Run the Next.js dashboard in development
	$(PNPM) --filter web dev

seed: ## Load demo data and seed the local API (requires running API + worker + beat)
	$(UV) run python examples/generate_sample_data.py
	$(UV) run python scripts/load_demo_postgres.py
	$(UV) run python scripts/seed_demo.py --with-postgres

stop: ## Stop locally running API, worker, beat and web processes
	scripts/dev-services.sh stop all || true
	scripts/web-services.sh stop || true

test: ## Run the full backend test suite (needs PostgreSQL)
	$(UV) run pytest -q

test-unit: ## Run pure unit tests only
	$(UV) run pytest tests/unit -q

test-contract: ## Run connector and OpenAPI contract tests
	$(UV) run pytest tests/contract -q

test-integration: ## Run integration tests (needs PostgreSQL)
	$(UV) run pytest tests/integration -q

test-security: ## Run security tests (needs PostgreSQL)
	$(UV) run pytest tests/security -q

test-e2e: ## Run API end-to-end and CLI tests
	$(UV) run pytest tests/e2e -q

lint: ## Lint backend and frontend
	$(UV) run ruff check .
	$(PNPM) --filter web lint

format: ## Format backend and frontend
	$(UV) run ruff format .
	$(UV) run ruff check . --fix
	$(PNPM) --filter web format

typecheck: ## Type-check backend and frontend
	$(UV) run pyright
	$(PNPM) --filter web typecheck

check: lint typecheck test test-e2e ## Run lint, type checks and backend tests

build-web: ## Production build of the dashboard
	$(PNPM) --filter web build

e2e-web: ## Playwright E2E against running API + web (use E2E_BASE_URL to override)
	$(PNPM) --filter web e2e

unit-web: ## Frontend unit/component tests
	$(PNPM) --filter web test

benchmark: ## Run reproducible profiling benchmarks (writes docs/operations/benchmarks-results.json)
	$(UV) run python scripts/benchmark_profile.py --sizes 10000,100000,1000000 --postgres --api

export-api: ## Export OpenAPI schema to apps/web/lib/api/openapi.json
	$(UV) run python scripts/export_openapi.py

generate-api: export-api ## Regenerate the TypeScript API client from OpenAPI
	$(PNPM) --filter web generate:api
