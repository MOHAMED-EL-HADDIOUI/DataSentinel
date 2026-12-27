from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.architecture

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "api" / "datasentinel_api"
WORKER = ROOT / "apps" / "worker" / "datasentinel_worker"
WEB = ROOT / "apps" / "web"
APP = ROOT / "packages" / "application" / "datasentinel_application"
PERSISTENCE = ROOT / "packages" / "persistence" / "datasentinel_persistence"
OBSERVABILITY = ROOT / "packages" / "observability" / "datasentinel_observability"
OUTBOUND = ROOT / "packages" / "outbound" / "datasentinel_outbound"


def _py_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.rglob("*.py") if "__pycache__" not in p.parts)


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            result.add(node.module)
    return result


def _top(module: str) -> str:
    return module.split(".", 1)[0]


def _violations(
    directory: Path,
    forbidden: set[str],
    *,
    allow: dict[Path, set[str]] | None = None,
) -> list[str]:
    allow = allow or {}
    failures: list[str] = []
    for path in _py_files(directory):
        allowed = allow.get(path, set())
        for module in _imports(path):
            root = _top(module)
            if root in forbidden and root not in allowed:
                failures.append(f"{path.relative_to(ROOT)} imports forbidden layer '{module}'")
    return failures


def _assert_no_violations(
    directory: Path, forbidden: set[str], allow: dict[Path, set[str]] | None = None
) -> None:
    failures = _violations(directory, forbidden, allow=allow)
    assert not failures, "\n".join(failures)


def test_domain_and_anomaly_are_pure_stdlib_or_self() -> None:
    for directory, self_prefix in (
        (ROOT / "packages" / "domain" / "datasentinel_domain", "datasentinel_domain"),
        (ROOT / "packages" / "anomaly" / "datasentinel_anomaly", "datasentinel_anomaly"),
    ):
        allowed = set(sys.stdlib_module_names) | {"__future__", self_prefix}
        failures = []
        for path in _py_files(directory):
            for module in _imports(path):
                if _top(module) not in allowed:
                    failures.append(f"{path.relative_to(ROOT)} imports {module}")
        assert not failures, "\n".join(failures)


def test_framework_free_shared_packages_have_no_framework_or_db_imports() -> None:
    forbidden = {
        "fastapi",
        "starlette",
        "sqlalchemy",
        "psycopg",
        "pymysql",
        "sqlite3",
        "redis",
        "celery",
        "httpx",
        "httpcore",
        "requests",
        "datasentinel_application",
        "datasentinel_persistence",
        "datasentinel_api",
        "datasentinel_worker",
        "datasentinel_connectors_postgres",
        "datasentinel_connectors_mysql",
        "datasentinel_connectors_duckdb",
        "datasentinel_connectors_files",
        "datasentinel_connectors_sqlite",
        "datasentinel_connectors_s3",
        "datasentinel_connectors_factory",
        "datasentinel_sdk",
    }
    for relative in (
        "packages/contracts/datasentinel_contracts",
        "packages/engine/datasentinel_engine",
        "packages/profiler/datasentinel_profiler",
        "packages/connectors/base/datasentinel_connectors_base",
    ):
        _assert_no_violations(ROOT / relative, forbidden)


def test_application_layer_has_no_web_db_driver_or_persistence_imports() -> None:
    forbidden = {
        "fastapi",
        "starlette",
        "sqlalchemy",
        "psycopg",
        "pymysql",
        "sqlite3",
        "redis",
        "celery",
        "httpx",
        "httpcore",
        "requests",
        "datasentinel_persistence",
        "datasentinel_api",
        "datasentinel_worker",
        "datasentinel_outbound",
        "datasentinel_connectors_postgres",
        "datasentinel_connectors_mysql",
        "datasentinel_connectors_duckdb",
        "datasentinel_connectors_files",
        "datasentinel_connectors_sqlite",
        "datasentinel_connectors_s3",
        "datasentinel_connectors_factory",
        "datasentinel_sdk",
    }
    _assert_no_violations(APP, forbidden)
    # Outbound HTTP/SMTP transports belong to the outbound adapter package, not application.
    transport_imports = {
        p.relative_to(ROOT).as_posix(): sorted(
            root
            for root in {_top(m) for m in _imports(p)}
            if root in {"httpcore", "smtplib", "httpx"}
        )
        for p in _py_files(APP)
    }
    assert all(not roots for roots in transport_imports.values()), transport_imports


def test_outbound_adapter_confines_http_and_smtp_transports() -> None:
    forbidden = {
        "fastapi",
        "starlette",
        "sqlalchemy",
        "psycopg",
        "sqlite3",
        "redis",
        "celery",
        "datasentinel_persistence",
        "datasentinel_api",
        "datasentinel_worker",
    }
    _assert_no_violations(OUTBOUND, forbidden)
    httpcore_files = sorted(
        p.relative_to(ROOT).as_posix()
        for p in _py_files(OUTBOUND)
        if any(_top(m) == "httpcore" for m in _imports(p))
    )
    smtp_files = sorted(
        p.relative_to(ROOT).as_posix()
        for p in _py_files(OUTBOUND)
        if any(_top(m) == "smtplib" for m in _imports(p))
    )
    assert httpcore_files == ["packages/outbound/datasentinel_outbound/http.py"]
    assert smtp_files == ["packages/outbound/datasentinel_outbound/smtp.py"]
    for path in _py_files(OUTBOUND):
        modules = {_top(m) for m in _imports(path)}
        assert modules & {"datasentinel_application"} or path.name == "__init__.py", path


def test_observability_has_no_database_or_application_layer_imports() -> None:
    forbidden = {
        "sqlalchemy",
        "psycopg",
        "sqlite3",
        "redis",
        "celery",
        "fastapi",
        "starlette",
        "datasentinel_persistence",
        "datasentinel_application",
        "datasentinel_api",
        "datasentinel_worker",
        "datasentinel_sdk",
        "datasentinel_connectors_postgres",
        "datasentinel_connectors_mysql",
        "datasentinel_connectors_duckdb",
        "datasentinel_connectors_files",
        "datasentinel_connectors_sqlite",
        "datasentinel_connectors_s3",
        "datasentinel_connectors_factory",
    }
    _assert_no_violations(OBSERVABILITY, forbidden)


def test_data_access_layer_has_no_http_api_or_worker_imports() -> None:
    forbidden = {
        "fastapi",
        "starlette",
        "httpx",
        "httpcore",
        "redis",
        "celery",
        "datasentinel_api",
        "datasentinel_worker",
        "datasentinel_sdk",
        "datasentinel_connectors_postgres",
        "datasentinel_connectors_mysql",
        "datasentinel_connectors_duckdb",
        "datasentinel_connectors_files",
        "datasentinel_connectors_sqlite",
        "datasentinel_connectors_s3",
        "datasentinel_connectors_factory",
    }
    _assert_no_violations(PERSISTENCE, forbidden)


def test_orm_and_postgres_driver_are_confined_to_persistence_and_approved_infrastructure() -> None:
    scan_roots = [
        API,
        WORKER,
        ROOT / "packages" / "application" / "datasentinel_application",
        ROOT / "packages" / "domain" / "datasentinel_domain",
        ROOT / "packages" / "contracts" / "datasentinel_contracts",
        ROOT / "packages" / "engine" / "datasentinel_engine",
        ROOT / "packages" / "profiler" / "datasentinel_profiler",
        ROOT / "packages" / "anomaly" / "datasentinel_anomaly",
        ROOT / "packages" / "observability" / "datasentinel_observability",
        ROOT / "packages" / "sdk" / "datasentinel",
    ]
    allowed_sqlalchemy = {
        API / "routes" / "system.py"
    }  # documented health-check SELECT 1 exception
    failures = []
    for base in scan_roots:
        for path in _py_files(base):
            for module in _imports(path):
                root = _top(module)
                if root in {"sqlalchemy", "psycopg", "pymysql"} and path not in allowed_sqlalchemy:
                    failures.append(f"{path.relative_to(ROOT)} imports {module}")
    assert not failures, "\n".join(failures)


def test_mysql_driver_is_confined_to_mysql_connector_adapter() -> None:
    allowed = ROOT / "packages" / "connectors" / "mysql" / "datasentinel_connectors_mysql"
    roots = [
        *ROOT.glob("apps/*/datasentinel_*"),
        *ROOT.glob("packages/*/datasentinel_*"),
        *ROOT.glob("packages/*/*/datasentinel_*"),
    ]
    failures = []
    for base in roots:
        if not base.is_dir() or base == allowed:
            continue
        for path in _py_files(base):
            if any(_top(module) == "pymysql" for module in _imports(path)):
                failures.append(f"{path.relative_to(ROOT)} imports pymysql outside mysql connector")
    assert not failures, "\n".join(failures)


def test_api_routes_do_not_query_repositories_or_databases() -> None:
    route_files = _py_files(API / "routes")
    failures: list[str] = []
    sql_re = re.compile(
        r"\b(SELECT\s+|INSERT\s+INTO\s+|UPDATE\s+\w+\s+SET\s+|DELETE\s+FROM\s+)", re.I
    )
    system_route = API / "routes" / "system.py"
    # Only broad core DTOs/parsers are forbidden here; routes may import application services
    # and domain error types for HTTP error mapping.
    forbidden_route_imports = {
        "sqlalchemy",
        "psycopg",
        "pymysql",
        "redis",
        "datasentinel_persistence",
        "datasentinel_contracts",
        "datasentinel_connectors_base",
        "datasentinel_connectors_postgres",
        "datasentinel_connectors_mysql",
        "datasentinel_connectors_duckdb",
        "datasentinel_connectors_files",
        "datasentinel_connectors_sqlite",
        "datasentinel_connectors_s3",
        "datasentinel_connectors_factory",
    }
    for path in route_files:
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text())
        if path != system_route:
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module]
                else:
                    names = []
                for name in names:
                    if _top(name) in forbidden_route_imports:
                        failures.append(f"{rel} imports {name}")
                if isinstance(node, ast.Attribute) and node.attr in {"repo", "session"}:
                    failures.append(f"{rel}:{node.lineno} accesses .{node.attr}")
                if isinstance(node, ast.Name) and node.id == "SqlAlchemyRepository":
                    failures.append(f"{rel}:{node.lineno} references SqlAlchemyRepository")
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and sql_re.search(node.value)
                ):
                    failures.append(f"{rel}:{node.lineno} embeds SQL string")
        # Route validation/conversion must delegate to an application service module.
        if (
            path.parent.name == "v1"
            and path.name != "__init__.py"
            and not any(_top(m) == "datasentinel_application" for m in _imports(path))
        ):
            failures.append(f"{rel} does not delegate to an application service")
    # Only the documented health/metrics infrastructure route may contain SQL.
    system_source = system_route.read_text()
    sql_strings = re.findall(r'"([^"]*SELECT[^"]*)"', system_source, re.I)
    if sql_strings != ["SELECT 1"]:
        failures.append(f"routes/system.py SQL health query changed: {sql_strings}")
    assert not failures, "\n".join(failures)


def test_api_infrastructure_exceptions_are_explicit_and_narrow() -> None:
    allowed = {
        API / "main.py",
        API / "dependencies.py",
        API / "rate_limit.py",
        API / "routes" / "system.py",
    }
    failures = []
    for path in _py_files(API):
        for module in _imports(path):
            root = _top(module)
            if (
                root in {"datasentinel_persistence", "sqlalchemy", "psycopg", "pymysql", "redis"}
                and path not in allowed
            ):
                failures.append(
                    f"{path.relative_to(ROOT)} imports infrastructure '{module}' outside explicit exception"
                )
    assert not failures, "\n".join(failures)
    # Composition roots may wire the persistence adapter, but route modules must not.
    wiring_files = {
        p.relative_to(ROOT).as_posix()
        for p in (API / "main.py", API / "dependencies.py")
        if any(_top(m) == "datasentinel_persistence" for m in _imports(p))
    }
    assert wiring_files == {
        "apps/api/datasentinel_api/main.py",
        "apps/api/datasentinel_api/dependencies.py",
    }


def test_worker_tasks_delegate_to_application_services_without_direct_repository_calls() -> None:
    tasks = WORKER / "tasks.py"
    tree = ast.parse(tasks.read_text())
    failures: list[str] = []
    imported_roots = {_top(m) for m in _imports(tasks)}
    for forbidden in (
        "sqlalchemy",
        "psycopg",
        "pymysql",
        "datasentinel_persistence",
        "datasentinel_api",
        "fastapi",
        "starlette",
    ):
        if forbidden in imported_roots:
            failures.append(f"worker tasks import forbidden layer '{forbidden}'")
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in {"repo", "repository", "session"}
        ):
            failures.append(
                f"apps/worker/datasentinel_worker/tasks.py:{node.lineno} accesses repository method .{node.attr}"
            )
    for service in (
        "RunExecutor",
        "NotificationService",
        "OutboxPublisher",
        "SchedulerService",
        "WorkspaceService",
    ):
        if service not in tasks.read_text():
            failures.append(f"worker tasks do not use application service {service}")
    # Worker adapter modules must not import API/frontend code.
    for path in _py_files(WORKER):
        for module in _imports(path):
            if _top(module) in {"datasentinel_api", "fastapi", "starlette"}:
                failures.append(f"{path.relative_to(ROOT)} imports {module}")
    # Persistence wiring is confined to worker/context.py.
    for path in _py_files(WORKER):
        if path.name != "context.py" and any(
            _top(m) == "datasentinel_persistence" for m in _imports(path)
        ):
            failures.append(
                f"{path.relative_to(ROOT)} imports persistence outside worker composition root"
            )
    assert not failures, "\n".join(failures)


def test_sdk_and_cli_use_http_api_and_do_not_import_metadata_persistence() -> None:
    sdk = ROOT / "packages" / "sdk" / "datasentinel"
    failures = []
    for path in _py_files(sdk):
        modules = {_top(m) for m in _imports(path)}
        for forbidden in (
            "datasentinel_persistence",
            "datasentinel_api",
            "sqlalchemy",
            "psycopg",
            "pymysql",
            "sqlite3",
            "redis",
        ):
            if forbidden in modules:
                failures.append(f"{path.relative_to(ROOT)} imports {forbidden}")
    assert not failures, "\n".join(failures)
    # Metadata CLI commands go through the SDK HTTP client.
    cli_source = (sdk / "cli.py").read_text()
    assert "DataSentinelClient" in cli_source and "client.notifications" in cli_source


def test_frontend_client_boundaries_and_approved_api_usage() -> None:
    package = json.loads((WEB / "package.json").read_text())
    deps = set(package.get("dependencies", {})) | set(package.get("devDependencies", {}))
    db_clients = {
        "pg",
        "postgres",
        "mysql",
        "mysql2",
        "mongodb",
        "mongoose",
        "redis",
        "ioredis",
        "sqlite3",
        "better-sqlite3",
        "prisma",
        "@prisma/client",
        "drizzle-orm",
        "typeorm",
        "sequelize",
        "knex",
    }
    assert not (deps & db_clients), (
        f"frontend includes database client packages: {sorted(deps & db_clients)}"
    )
    failures: list[str] = []
    import_re = re.compile(r"""(?:from\s+|import\s*\()["']([^"']+)["']""")
    for base in (WEB / "app", WEB / "components", WEB / "features", WEB / "lib"):
        for path in sorted(list(base.rglob("*.ts")) + list(base.rglob("*.tsx"))):
            rel = path.relative_to(ROOT).as_posix()
            source = path.read_text()
            imports = import_re.findall(source)
            is_client = "'use client'" in source[:400] or '"use client"' in source[:400]
            for imported in imports:
                if imported.startswith(
                    ("datasentinel_", "pg", "postgres", "mysql", "mongodb", "redis", "sqlite3")
                ):
                    failures.append(f"{rel} imports forbidden module {imported}")
                if is_client and (
                    imported.startswith("@/lib/api/server")
                    or imported
                    in {"next/headers", "next/server", "server-only", "fs", "path", "child_process"}
                ):
                    failures.append(
                        f"{rel} is a client component importing server-only module {imported}"
                    )
            if is_client:
                if "process.env" in source:
                    failures.append(f"{rel} client component reads process.env")
                if re.search(r"\bfetch\s*\(", source):
                    failures.append(
                        f"{rel} client component bypasses approved API client with fetch()"
                    )
    assert not failures, "\n".join(failures)
    # Server helper must only be imported from server components (never from a use-client file).
    server_helper = WEB / "lib" / "api" / "server.ts"
    assert server_helper.is_file()
    for base in (WEB / "app", WEB / "components", WEB / "features"):
        for path in sorted(list(base.rglob("*.ts")) + list(base.rglob("*.tsx"))):
            source = path.read_text()
            if "lib/api/server" in source:
                assert "'use client'" not in source[:400] and '"use client"' not in source[:400], (
                    f"{path.relative_to(ROOT)} mixes server helper into client component"
                )


def test_workspace_package_dependency_graph_is_acyclic_and_inward() -> None:
    roots: dict[str, Path] = {}
    for pyproject in list((ROOT / "apps").glob("*/pyproject.toml")) + list(
        (ROOT / "packages").rglob("pyproject.toml")
    ):
        project_name = re.search(r'^name = "([^"]+)"', pyproject.read_text(), re.M)
        wheels = re.findall(r'packages = \["([^"]+)"\]', pyproject.read_text())
        if not project_name or not wheels:
            continue
        module = wheels[0]
        roots[module] = pyproject.parent / module
    all_roots = set(roots)

    def module_imports(module: str) -> set[str]:
        result: set[str] = set()
        for path in _py_files(roots[module]):
            for name in _imports(path):
                top = _top(name)
                if top == "datasentinel":
                    result.add("datasentinel")  # SDK package imported as datasentinel.*
                elif top in all_roots:
                    result.add(top)
        result.discard(module)
        return result

    graph = {module: module_imports(module) for module in roots}
    allowed_edges = {
        "datasentinel_domain": set(),
        "datasentinel_anomaly": set(),
        "datasentinel_contracts": {"datasentinel_domain"},
        "datasentinel_engine": {
            "datasentinel_domain",
            "datasentinel_contracts",
            "datasentinel_connectors_base",
            "datasentinel_anomaly",
        },
        "datasentinel_profiler": {"datasentinel_connectors_base"},
        "datasentinel_connectors_base": {"datasentinel_domain", "datasentinel_contracts"},
        "datasentinel_connectors_mysql": {
            "datasentinel_connectors_base",
            "datasentinel_domain",
            "datasentinel_profiler",
        },
        "datasentinel_application": {
            "datasentinel_domain",
            "datasentinel_contracts",
            "datasentinel_connectors_base",
            "datasentinel_engine",
            "datasentinel_anomaly",
            "datasentinel_integrations_dbt",
            "datasentinel_integrations_openlineage",
        },
        "datasentinel_persistence": {
            "datasentinel_application",
            "datasentinel_domain",
            "datasentinel_connectors_base",
        },
        "datasentinel_observability": set(),
        "datasentinel_outbound": {"datasentinel_application"},
        "datasentinel_api": {
            "datasentinel_application",
            "datasentinel_persistence",
            "datasentinel_observability",
            "datasentinel_outbound",
            "datasentinel_contracts",
            "datasentinel_domain",
            "datasentinel_connectors_base",
            "datasentinel_connectors_factory",
        },
        "datasentinel_worker": {
            "datasentinel_application",
            "datasentinel_persistence",
            "datasentinel_observability",
            "datasentinel_outbound",
            "datasentinel_domain",
            "datasentinel_connectors_factory",
        },
    }
    for module in allowed_edges:
        unexpected = graph[module] - allowed_edges[module]
        assert not unexpected, f"{module} has unexpected outgoing layer edges: {sorted(unexpected)}"
    # Cycle detection.
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for dep in graph[node]:
            if state.get(dep) == 1:
                raise AssertionError(f"circular package dependency: {' -> '.join([*stack, dep])}")
            if not state.get(dep) and dep in graph:
                visit(dep)
        stack.pop()
        state[node] = 2

    for module in graph:
        if not state.get(module):
            visit(module)


def test_mysql_connector_ships_in_shared_api_worker_image() -> None:
    dockerfile = (ROOT / "deployments" / "docker" / "api.Dockerfile").read_text()
    assert (
        "COPY packages/connectors/mysql/pyproject.toml "
        "packages/connectors/mysql/pyproject.toml" in dockerfile
    )
    assert "COPY packages packages" in dockerfile
    assert "uv sync --frozen --all-packages --no-dev" in dockerfile

    compose = (ROOT / "docker-compose.yml").read_text()
    assert compose.count("dockerfile: deployments/docker/api.Dockerfile") == 3
    worker_block = compose.split("  worker:", 1)[1]
    assert "dockerfile: deployments/docker/api.Dockerfile" in worker_block

    k8s = ROOT / "deployments" / "kubernetes"
    api_image = re.search(r"image:\s*(\S+)", (k8s / "api.yaml").read_text())
    worker_image = re.search(r"image:\s*(\S+)", (k8s / "worker.yaml").read_text())
    assert api_image and worker_image and api_image.group(1) == worker_image.group(1)


def test_enum_columns_have_database_check_constraints() -> None:
    expected = {
        "ck_users_status",
        "ck_organization_members_role",
        "ck_invitations_role",
        "ck_api_keys_role",
        "ck_data_sources_type",
        "ck_data_sources_status",
        "ck_data_assets_asset_type",
        "ck_data_assets_health_status",
        "ck_contracts_status",
        "ck_checks_severity",
        "ck_runs_kind",
        "ck_runs_trigger_type",
        "ck_runs_status",
        "ck_check_results_severity",
        "ck_check_results_status",
        "ck_asset_profiles_strategy",
        "ck_incidents_severity",
        "ck_incidents_state",
        "ck_incident_events_event_type",
        "ck_notification_channels_type",
        "ck_notification_deliveries_status",
        "ck_lineage_nodes_node_type",
    }
    models_source = (PERSISTENCE / "models.py").read_text()
    migration_source = (
        ROOT / "migrations" / "versions" / "d9a1e6c4f2b7_enum_check_constraints.py"
    ).read_text()
    missing_models = sorted(name for name in expected if f'name="{name}"' not in models_source)
    missing_migration = sorted(name for name in expected if f'"{name}"' not in migration_source)
    assert not missing_models, f"models missing CheckConstraint: {missing_models}"
    assert not missing_migration, f"migration missing CheckConstraint: {missing_migration}"


def test_deployment_runtime_roles_are_least_privilege_and_separate_from_migration_owner() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    assert compose.count("DATABASE_URL: postgresql+psycopg://datasentinel_app:") == 3
    assert "MIGRATION_DATABASE_URL: postgresql+psycopg://datasentinel:" in compose
    assert "init-app-role.sh:/docker-entrypoint-initdb.d/10-datasentinel-app-role.sh:ro" in compose

    k8s = ROOT / "deployments" / "kubernetes"
    for name in ("api.yaml", "worker.yaml", "scheduler.yaml"):
        source = (k8s / name).read_text()
        assert "key: DATABASE_URL_APP" in source, f"{name} does not use runtime app DB role"
    migration_job = (k8s / "migration-job.yaml").read_text()
    assert "key: DATABASE_URL\n" in migration_job
    assert "key: DATABASE_URL_APP" not in migration_job
    postgres = (k8s / "postgres.yaml").read_text()
    assert "key: POSTGRES_APP_PASSWORD" in postgres
    assert "datasentinel-postgres-initdb" in postgres

    init_script = (ROOT / "deployments" / "postgres" / "init-app-role.sh").read_text()
    assert "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT" in init_script
    assert "ALTER DEFAULT PRIVILEGES" in init_script
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES" in init_script
    assert "CREATE ROLE" in init_script
    configmap = (k8s / "postgres-initdb.yaml").read_text()
    assert "datasentinel-postgres-initdb" in configmap
    assert init_script.rstrip() in "\n".join(
        line[4:] if line.startswith("    ") else line for line in configmap.splitlines()
    ), "Kubernetes initdb ConfigMap drifted from deployments/postgres/init-app-role.sh"


def test_destructive_demo_source_loader_requires_explicit_remote_opt_in() -> None:
    source = (ROOT / "scripts" / "load_demo_postgres.py").read_text()
    assert "--allow-remote" in source
    assert (
        "TRUNCATE analytics.orders" in source and "DROP TABLE IF EXISTS public.customers" in source
    )
    assert "allow_remote" in source and "Refusing to modify a non-local PostgreSQL host" in source


def test_migrations_have_single_head_and_linear_ancestry() -> None:
    versions = ROOT / "migrations" / "versions"
    revisions: dict[str, str | None] = {}
    for path in sorted(versions.glob("*.py")):
        tree = ast.parse(path.read_text())
        values: dict[str, str | None] = {}
        for node in tree.body:
            target = None
            value = None
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                target = node.targets[0].id
                value = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target = node.target.id
                value = node.value
            if target in {"revision", "down_revision"} and isinstance(value, ast.Constant):
                values[target] = value.value if isinstance(value.value, str) else None
        assert "revision" in values and isinstance(values["revision"], str), (
            f"missing revision in {path.name}"
        )
        assert "down_revision" in values, f"missing down_revision in {path.name}"
        revisions[values["revision"]] = values["down_revision"]
    assert len(revisions) == len(list(versions.glob("*.py")))
    children: dict[str | None, list[str]] = {}
    for rev, down in revisions.items():
        children.setdefault(down, []).append(rev)
    heads = [rev for rev in revisions if rev not in {d for d in revisions.values() if d}]
    assert len(heads) == 1, f"expected one migration head, got {heads}"
    # Walk from the single head to base; every migration must be reachable.
    seen: set[str] = set()
    current: str | None = heads[0]
    while current is not None:
        assert current in revisions and current not in seen
        seen.add(current)
        current = revisions[current]
    assert seen == set(revisions)
