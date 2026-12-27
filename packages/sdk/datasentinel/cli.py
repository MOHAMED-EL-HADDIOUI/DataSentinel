from __future__ import annotations

import contextlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any, NoReturn

import typer

from datasentinel.client import DataSentinelClient
from datasentinel.errors import APIConnectionError, APIError, DataSentinelError
from datasentinel.offline import run_offline_checks

CONFIG_FILENAME = ".datasentinel.json"
DEFAULT_SERVER = "http://localhost:8000"

app = typer.Typer(add_completion=False, no_args_is_help=True, help="DataSentinel developer CLI")
source_app = typer.Typer(no_args_is_help=True, help="Manage data sources")
assets_app = typer.Typer(no_args_is_help=True, help="Browse data assets")
contract_app = typer.Typer(no_args_is_help=True, help="Validate contracts")
run_app = typer.Typer(no_args_is_help=True, help="Inspect runs")
incidents_app = typer.Typer(no_args_is_help=True, help="Manage incidents")
notifications_app = typer.Typer(no_args_is_help=True, help="Manage notification channels")
operations_app = typer.Typer(no_args_is_help=True, help="Inspect and replay dead-letter events")
app.add_typer(source_app, name="source")
app.add_typer(assets_app, name="assets")
app.add_typer(contract_app, name="contract")
app.add_typer(run_app, name="run")
app.add_typer(incidents_app, name="incidents")
app.add_typer(notifications_app, name="notifications")
app.add_typer(operations_app, name="operations")

_CHANNEL_SECRET_KEYS = {
    "WEBHOOK": "signing_secret",
    "SLACK": "signing_secret",
    "TEAMS": "action_token",
    "PAGERDUTY": "routing_key",
}


class State:
    def __init__(self, json_output: bool, server: str | None, api_key: str | None) -> None:
        self.json_output = json_output
        self.server_override = server
        self.api_key_override = api_key


def _state(ctx: typer.Context) -> State:
    return ctx.obj


def _config_path() -> Path:
    return Path.cwd() / CONFIG_FILENAME


def _load_config() -> dict[str, Any]:
    path = _config_path()
    data: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError) as exc:
            raise DataSentinelError(
                f"Could not read {CONFIG_FILENAME}: {exc.__class__.__name__}"
            ) from exc
    return data


def _save_config(config: dict[str, Any]) -> None:
    path = _config_path()
    path.write_text(json.dumps(config, indent=2) + "\n")
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def _client(ctx: typer.Context, *, require_auth: bool = True) -> DataSentinelClient:
    state = _state(ctx)
    config = _load_config()
    server = (
        state.server_override
        or os.environ.get("DATASENTINEL_URL")
        or config.get("server")
        or DEFAULT_SERVER
    )
    api_key = (
        state.api_key_override or os.environ.get("DATASENTINEL_API_KEY") or config.get("api_key")
    )
    cookies = config.get("cookies") if not api_key else None
    csrf = config.get("csrf_token") if not api_key else None
    client = DataSentinelClient(
        server, api_key, cookies=cookies if isinstance(cookies, dict) else None, csrf_token=csrf
    )
    if require_auth and not api_key and not cookies:
        raise DataSentinelError(
            "Not authenticated. Run 'datasentinel login' or set DATASENTINEL_API_KEY / pass --api-key."
        )
    return client


def _emit(state: State, data: Any, lines: list[str]) -> None:
    if state.json_output:
        typer.echo(json.dumps(data, indent=2, default=str))
    else:
        for line in lines:
            typer.echo(line)


def _die(message: str, code: int) -> NoReturn:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=code)


def _handle_exception(ctx: typer.Context, exc: Exception) -> None:
    state = _state(ctx)
    if isinstance(exc, APIConnectionError):
        _die(str(exc), 3)
    if isinstance(exc, APIError):
        if state.json_output:
            typer.echo(
                json.dumps(
                    {
                        "error": {
                            "code": exc.code,
                            "message": exc.message,
                            "status_code": exc.status_code,
                            "field_errors": exc.field_errors,
                        }
                    },
                    indent=2,
                )
            )
        code = 3 if exc.status_code >= 500 or exc.status_code == 429 else 2
        if exc.status_code == 402:
            code = 2
        _die(f"{exc.code}: {exc.message}", code)
    if isinstance(exc, DataSentinelError):
        _die(str(exc), 2)
    raise exc


@app.callback()
def _root(
    ctx: typer.Context,
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output"),
    server: str | None = typer.Option(None, "--server", help="DataSentinel API base URL"),
    api_key: str | None = typer.Option(
        None, "--api-key", help="API key (prefer DATASENTINEL_API_KEY env var)"
    ),
) -> None:
    ctx.obj = State(json_output=json_output, server=server, api_key=api_key)


# ---- init / doctor / auth ----
@app.command("init")
def init_command(
    ctx: typer.Context,
    server: str = typer.Option(DEFAULT_SERVER, "--server", help="DataSentinel API base URL"),
    api_key: str | None = typer.Option(
        None, "--api-key", envvar="DATASENTINEL_API_KEY", help="API key to store"
    ),
    no_verify: bool = typer.Option(False, "--no-verify", help="Skip verifying the server/API key"),
) -> None:
    """Create a local .datasentinel.json configuration file (mode 0600)."""
    state = _state(ctx)
    config = _load_config()
    config["server"] = server.rstrip("/")
    if api_key:
        config["api_key"] = api_key
        config.pop("cookies", None)
        config.pop("csrf_token", None)
    if not no_verify:
        try:
            client = DataSentinelClient(config["server"], config.get("api_key"))
            try:
                client.health()
                if config.get("api_key"):
                    client.auth.me()
            finally:
                client.close()
        except (APIConnectionError, APIError) as exc:
            _die(f"Could not verify server configuration: {exc}", 3)
    _save_config(config)
    _emit(
        state,
        {
            "config_file": str(_config_path()),
            "server": config["server"],
            "authenticated": bool(config.get("api_key") or config.get("cookies")),
        },
        [f"Wrote {_config_path()} (server: {config['server']})"],
    )


@app.command("login")
def login_command(
    ctx: typer.Context,
    email: str = typer.Option(..., "--email", prompt=True),
    password: str = typer.Option(..., "--password", prompt=True, hide_input=True),
    org: str | None = typer.Option(None, "--org", help="Organization slug"),
) -> None:
    """Sign in with email/password and store the session in .datasentinel.json (mode 0600)."""
    state = _state(ctx)
    try:
        config = _load_config()
        server = (
            state.server_override
            or os.environ.get("DATASENTINEL_URL")
            or config.get("server")
            or DEFAULT_SERVER
        )
        with DataSentinelClient(server) as client:
            data = client.auth.login(email, password, org)
            session = client.session_state()
        config["server"] = server
        config["cookies"] = session["cookies"]
        config["csrf_token"] = session["csrf_token"]
        config.pop("api_key", None)
        _save_config(config)
        _emit(
            state,
            {"user": data["user"], "organization": data["organization"], "role": data["role"]},
            [
                f"Signed in as {data['user']['email']} ({data['role']} @ {data['organization']['name']})"
            ],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@app.command("whoami")
def whoami_command(ctx: typer.Context) -> None:
    """Show the authenticated identity and permissions."""
    try:
        with _client(ctx) as client:
            data = client.auth.me()
        state = _state(ctx)
        _emit(
            state,
            data,
            [
                f"{data['display_name']} <{data['email']}> role={data['role']} "
                f"org={data['organization']['name']} ({data['auth_type']})"
            ],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@app.command("doctor")
def doctor_command(ctx: typer.Context) -> None:
    """Check configuration, API reachability and authentication."""
    state = _state(ctx)
    config_path = _config_path()
    checks: list[dict[str, Any]] = [
        {"name": "config_file", "ok": config_path.is_file(), "detail": str(config_path)}
    ]
    server = (
        state.server_override
        or os.environ.get("DATASENTINEL_URL")
        or _load_config().get("server")
        or DEFAULT_SERVER
    )
    try:
        with _client(ctx, require_auth=False) as client:
            health = client.health()
            checks.append(
                {"name": "api_ready", "ok": health.get("status") == "ready", "detail": health}
            )
            config = _load_config()
            if (
                state.api_key_override
                or os.environ.get("DATASENTINEL_API_KEY")
                or config.get("api_key")
                or config.get("cookies")
            ):
                me = client.auth.me()
                checks.append(
                    {
                        "name": "auth",
                        "ok": True,
                        "detail": {
                            "email": me["email"],
                            "role": me["role"],
                            "org": me["organization"]["name"],
                        },
                    }
                )
            else:
                checks.append(
                    {
                        "name": "auth",
                        "ok": False,
                        "detail": "Not authenticated (run 'datasentinel login' or configure an API key)",
                    }
                )
    except Exception as exc:
        checks.append({"name": "api_ready", "ok": False, "detail": str(exc)})
    ok = all(c["ok"] for c in checks)
    data = {"ok": ok, "server": server, "checks": checks}
    lines = [f"[{'ok' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}" for c in checks]
    _emit(state, data, lines)
    raise typer.Exit(code=0 if ok else 3)


# ---- sources ----
@source_app.command("add")
def source_add(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Source name, e.g. warehouse"),
    source_type: str = typer.Option(
        ..., "--type", help="postgres | mysql | s3 | sqlite | csv | parquet | jsonl | duckdb"
    ),
    host: str | None = typer.Option(None, "--host"),
    port: int | None = typer.Option(
        None, "--port", help="Server port (defaults to 5432 for postgres, 3306 for mysql)"
    ),
    database: str | None = typer.Option(None, "--database"),
    user: str | None = typer.Option(None, "--user"),
    password_env: str | None = typer.Option(
        None, "--password-env", help="Environment variable holding the password"
    ),
    sslmode: str = typer.Option("prefer", "--sslmode"),
    ssl_ca: str | None = typer.Option(
        None, "--ssl-ca", help="CA certificate file path for MySQL TLS"
    ),
    path: str | None = typer.Option(
        None, "--path", help="Local file, directory, SQLite or DuckDB path (server-relative)"
    ),
    bucket: str | None = typer.Option(None, "--bucket", help="S3 bucket name"),
    prefix: str = typer.Option("", "--prefix", help="S3 key prefix (directory)"),
    region: str = typer.Option("us-east-1", "--region", help="S3 region"),
    endpoint_url: str | None = typer.Option(
        None, "--endpoint-url", help="S3-compatible endpoint URL (optional)"
    ),
    access_key_id_env: str | None = typer.Option(
        None, "--access-key-id-env", help="Environment variable holding the S3 access key ID"
    ),
    secret_access_key_env: str | None = typer.Option(
        None, "--secret-access-key-env", help="Environment variable holding the S3 secret key"
    ),
    session_token_env: str | None = typer.Option(
        None, "--session-token-env", help="Environment variable holding an optional session token"
    ),
) -> None:
    """Register a data source. Secrets are read from environment variables, never CLI args."""
    state = _state(ctx)
    config_safe: dict[str, Any] = {}
    secret: dict[str, Any] | None = None
    if source_type in {"postgres", "mysql"}:
        if not (host and database and user):
            _die(f"{source_type} sources require --host, --database and --user", 2)
        if source_type != "mysql" and ssl_ca:
            _die("--ssl-ca is only supported for mysql sources", 2)
        config_safe = {
            "host": host,
            "port": port if port is not None else (3306 if source_type == "mysql" else 5432),
            "database": database,
            "user": user,
            "sslmode": sslmode,
            **({"ssl_ca": ssl_ca} if source_type == "mysql" and ssl_ca else {}),
        }
        if password_env:
            password = os.environ.get(password_env)
            if password is None:
                _die(f"Environment variable {password_env} is not set", 2)
            secret = {"password": password}
    elif source_type == "s3":
        if not bucket:
            _die("s3 sources require --bucket", 2)
        config_safe = {
            "bucket": bucket,
            "prefix": prefix,
            "region": region,
            **({"endpoint_url": endpoint_url} if endpoint_url else {}),
        }
        if bool(access_key_id_env) != bool(secret_access_key_env):
            _die("s3 sources require both --access-key-id-env and --secret-access-key-env", 2)
        if access_key_id_env and secret_access_key_env:
            access_key_id = os.environ.get(access_key_id_env)
            if access_key_id is None:
                _die(f"Environment variable {access_key_id_env} is not set", 2)
            secret_access_key = os.environ.get(secret_access_key_env)
            if secret_access_key is None:
                _die(f"Environment variable {secret_access_key_env} is not set", 2)
            secret = {
                "access_key_id": access_key_id,
                "secret_access_key": secret_access_key,
            }
            if session_token_env:
                session_token = os.environ.get(session_token_env)
                if session_token is None:
                    _die(f"Environment variable {session_token_env} is not set", 2)
                secret["session_token"] = session_token
        else:
            _die(
                "s3 sources require credentials via --access-key-id-env and "
                "--secret-access-key-env",
                2,
            )
    elif source_type in {"csv", "parquet", "jsonl", "duckdb", "sqlite"}:
        if not path:
            _die(f"{source_type} sources require --path", 2)
        config_safe = {"path": path}
    else:
        _die(
            "Unsupported --type. Use postgres, mysql, s3, sqlite, csv, parquet, jsonl or duckdb.",
            2,
        )
    try:
        with _client(ctx) as client:
            source = client.sources.create(name, source_type, config_safe, secret)
        data = source.model_dump(mode="json")
        _emit(
            state,
            data,
            [f"Created source {source.name} ({source.type}) id={source.id} status={source.status}"],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


def _resolve_source(client: DataSentinelClient, name_or_id: str) -> Any:
    if len(name_or_id) == 36 and name_or_id.count("-") == 4:
        return client.sources.get(name_or_id)
    page = client.sources.list(limit=200)
    for source in page.items:
        if source.name == name_or_id:
            return source
    raise DataSentinelError(f"Source '{name_or_id}' not found")


@source_app.command("list")
def source_list(ctx: typer.Context) -> None:
    """List registered data sources."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            page = client.sources.list(limit=200)
        items = [s.model_dump(mode="json") for s in page.items]
        _emit(
            state,
            {"items": items},
            [f"{s.name:20} {s.type:10} {s.status:10} {s.id}" for s in page.items]
            or ["No sources registered."],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@source_app.command("test")
def source_test(ctx: typer.Context, name: str = typer.Argument(...)) -> None:
    """Test a registered data source connection."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            source = _resolve_source(client, name)
            result = client.sources.test(source.id)
        data = result.model_dump(mode="json")
        _emit(
            state,
            data,
            [
                f"{'OK' if result.ok else 'FAILED'}: {result.message}"
                + (f" ({result.latency_ms} ms)" if result.ok else "")
            ],
        )
        if not result.ok:
            raise typer.Exit(code=3)
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@app.command("discover")
def discover_command(
    ctx: typer.Context,
    source: str = typer.Argument(..., help="Source name or id"),
    wait: bool = typer.Option(True, "--wait/--no-wait"),
) -> None:
    """Start asset discovery for a source."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            src = _resolve_source(client, source)
            accepted = client.sources.discover(src.id)
            if not wait:
                _emit(
                    state,
                    accepted.model_dump(mode="json"),
                    [f"Discovery queued: run {accepted.run_id}"],
                )
                return
            run = client.runs.wait(accepted.run_id, timeout=180)
        data = {"run": run.model_dump(mode="json")}
        _emit(state, data, [f"Run {run.id}: {run.status} {json.dumps(run.summary_json)}"])
        if run.status != "SUCCEEDED":
            raise typer.Exit(code=3)
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


# ---- assets ----
def _resolve_asset(client: DataSentinelClient, target: str, source: str | None) -> Any:
    asset = (
        client.assets.get(target)
        if (len(target) == 36 and target.count("-") == 4)
        else client.assets.find_by_name(target, source)
    )
    if asset is None:
        _die(f"Asset '{target}' not found", 2)
    return asset


@assets_app.command("list")
def assets_list(
    ctx: typer.Context,
    q: str | None = typer.Option(None, "--q"),
    health: str | None = typer.Option(None, "--health"),
    limit: int = typer.Option(50, "--limit"),
) -> None:
    """List data assets."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            page = client.assets.list(q=q, health=health, limit=limit)
        items = [a.model_dump(mode="json") for a in page.items]
        _emit(
            state,
            {"items": items, "next_cursor": page.next_cursor},
            [f"{a.qualified_name:40} {a.health_status:9} {a.id}" for a in page.items]
            or ["No assets found."],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@assets_app.command("update")
def assets_update(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="Asset qualified name or id"),
    source: str | None = typer.Option(
        None, "--source", help="Source name (when resolving by qualified name)"
    ),
    owner: str | None = typer.Option(None, "--owner", help="Set owner (empty string clears)"),
    clear_owner: bool = typer.Option(False, "--clear-owner", help="Clear owner"),
    tags: str | None = typer.Option(
        None, "--tags", help="Comma-separated tags to set (empty string clears)"
    ),
    clear_tags: bool = typer.Option(False, "--clear-tags", help="Remove all tags"),
    description: str | None = typer.Option(
        None, "--description", help="Set description (empty string clears)"
    ),
    clear_description: bool = typer.Option(False, "--clear-description", help="Clear description"),
) -> None:
    """Update catalogue metadata (owner, tags, description) for an asset."""
    state = _state(ctx)
    if owner is not None and clear_owner:
        _die("--owner and --clear-owner are mutually exclusive", 2)
    if tags is not None and clear_tags:
        _die("--tags and --clear-tags are mutually exclusive", 2)
    if description is not None and clear_description:
        _die("--description and --clear-description are mutually exclusive", 2)
    updates: dict[str, Any] = {}
    if clear_owner:
        updates["owner"] = None
    elif owner is not None:
        updates["owner"] = owner
    if clear_tags:
        updates["tags"] = []
    elif tags is not None:
        updates["tags"] = [part.strip() for part in tags.split(",") if part.strip()]
    if clear_description:
        updates["description"] = None
    elif description is not None:
        updates["description"] = description
    if not updates:
        _die(
            "Provide at least one of --owner/--clear-owner, --tags/--clear-tags or --description/--clear-description",
            2,
        )
    try:
        with _client(ctx) as client:
            asset = _resolve_asset(client, target, source)
            updated = client.assets.update_metadata(asset.id, **updates)
        tags_display = ",".join(updated.tags) or "-"
        _emit(
            state,
            updated.model_dump(mode="json"),
            [
                f"Updated {updated.qualified_name}: owner={updated.owner or '-'} "
                f"tags={tags_display} description={updated.description or '-'}"
            ],
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@app.command("profile")
def profile_command(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="Asset qualified name or id"),
    source: str | None = typer.Option(
        None, "--source", help="Source name (when resolving by qualified name)"
    ),
    strategy: str = typer.Option("FULL", "--strategy", help="FULL | SAMPLE | INCREMENTAL"),
    sample_percent: float = typer.Option(10.0, "--sample-percent"),
    incremental_column: str | None = typer.Option(
        None, "--incremental-column", help="Monotonic column for INCREMENTAL profiles"
    ),
    excluded_column: list[str] | None = typer.Option(
        None, "--excluded-column", help="Column to exclude from profiling (repeatable)"
    ),
    include_top_values: bool = typer.Option(
        False, "--include-top-values/--no-top-values", help="Include opt-in top values"
    ),
    top_values_limit: int = typer.Option(5, "--top-values-limit"),
    wait: bool = typer.Option(True, "--wait/--no-wait"),
) -> None:
    """Run a profile for an asset and show results."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            asset = _resolve_asset(client, target, source)
            accepted = client.assets.start_profile_run(
                asset.id,
                strategy=strategy,
                sample_percent=sample_percent,
                timeout_seconds=60.0,
                include_top_values=include_top_values,
                top_values_limit=top_values_limit,
                excluded_columns=excluded_column or [],
                incremental_column=incremental_column,
            )
            if not wait:
                _emit(
                    state,
                    accepted.model_dump(mode="json"),
                    [f"Profile queued: run {accepted.run_id}"],
                )
                return
            run = client.runs.wait(accepted.run_id, timeout=300)
            latest = client.assets.latest_profile(asset.id) if run.status == "SUCCEEDED" else None
        data = {"run": run.model_dump(mode="json"), "latest": latest}
        if run.status != "SUCCEEDED" or latest is None:
            _emit(
                state,
                data,
                [
                    f"Run {run.id}: {run.status} {run.error_code or ''} {run.error_message or ''}".strip()
                ],
            )
            raise typer.Exit(code=3)
        table = latest["profile_json"]
        lines = [
            f"Profile for {asset.qualified_name}: {table['row_count']} rows, {table['column_count']} columns "
            f"(strategy={latest['strategy']}, exact={latest['is_exact']}, {latest['duration_ms']} ms)",
        ]
        for col in table.get("columns", []):
            lines.append(
                f"  {col['name']:24} {col['data_type']:18} nulls={col.get('null_percentage')}% distinct={col.get('distinct_count')}"
            )
        _emit(state, data, lines)
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


# ---- contracts ----
@contract_app.command("validate")
def contract_validate(
    ctx: typer.Context, file: Path = typer.Argument(..., exists=True, readable=True)
) -> None:
    """Validate a YAML/JSON contract locally (field/line-level errors, no server needed)."""
    state = _state(ctx)
    from datasentinel_contracts import (
        ContractValidationError,
        parse_contract_json,
        parse_contract_yaml,
    )

    text = file.read_text()
    try:
        spec = (
            parse_contract_json(text)
            if file.suffix.lower() == ".json"
            else parse_contract_yaml(text)
        )
    except ContractValidationError as exc:
        errors = [issue.as_dict() for issue in exc.issues]
        _emit(
            state,
            {"valid": False, "errors": errors},
            [f"INVALID {file}: {e['path']} (line {e['line']}): {e['message']}" for e in errors],
        )
        raise typer.Exit(code=1) from None
    _emit(
        state,
        {"valid": True, "errors": [], "spec": spec.model_dump(mode="json", exclude_none=True)},
        [f"VALID {file}: {len(spec.checks)} check(s), asset {spec.asset.source}:{spec.asset.name}"],
    )
    raise typer.Exit(code=0)


@run_app.command("show")
def run_show(
    ctx: typer.Context,
    run_id: str = typer.Argument(...),
    wait: bool = typer.Option(False, "--wait"),
) -> None:
    """Show a run and its check results."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            run = client.runs.wait(run_id, timeout=300) if wait else client.runs.get(run_id)
            results = client.runs.results(run_id) if run.kind == "VALIDATION" else []
        data = {
            "run": run.model_dump(mode="json"),
            "results": [r.model_dump(mode="json") for r in results],
        }
        lines = [
            f"Run {run.id} [{run.kind}] {run.status} trigger={run.trigger_type} attempts={run.attempt_count}/{run.max_attempts}"
        ]
        if run.error_code:
            lines.append(f"  error: {run.error_code}: {run.error_message}")
        if run.summary_json:
            lines.append(f"  summary: {json.dumps(run.summary_json)}")
        for r in results:
            lines.append(f"  [{r.status:7}] {r.severity:8} {r.check_key:28} {r.message or ''}")
        _emit(state, data, lines)
    except Exception as exc:
        _handle_exception(ctx, exc)


@app.command("check")
def check_command(
    ctx: typer.Context,
    file: Path = typer.Argument(..., exists=True, readable=True, help="Contract YAML/JSON file"),
    name: str = typer.Option("default", "--name", help="Contract name on the server"),
    wait: bool = typer.Option(True, "--wait/--no-wait"),
    offline: bool = typer.Option(
        False, "--offline", help="Execute deterministic checks locally without a server"
    ),
    source_type: str = typer.Option(
        "csv", "--source-type", help="Offline: csv | parquet | jsonl | duckdb | sqlite"
    ),
    source_path: str | None = typer.Option(
        None, "--source-path", help="Offline: local file/dir or DuckDB path"
    ),
) -> None:
    """Validate a contract and run its checks (server-backed or fully offline)."""
    state = _state(ctx)
    from datasentinel_contracts import (
        ContractValidationError,
        parse_contract_json,
        parse_contract_yaml,
    )

    text = file.read_text()
    try:
        (parse_contract_json(text) if file.suffix.lower() == ".json" else parse_contract_yaml(text))
    except ContractValidationError as exc:
        errors = [issue.as_dict() for issue in exc.issues]
        if state.json_output:
            typer.echo(json.dumps({"valid": False, "errors": errors}, indent=2))
        else:
            for e in errors:
                typer.echo(f"INVALID {e['path']} (line {e['line']}): {e['message']}", err=True)
        raise typer.Exit(code=1) from None

    if offline:
        if not source_path:
            _die("--offline requires --source-path", 2)
        from datasentinel_connectors_base.errors import ConnectorError

        try:
            report = run_offline_checks(text, source_type=source_type, source_path=source_path)
        except ContractValidationError as exc:
            for issue in exc.issues:
                typer.echo(f"INVALID {issue.path} (line {issue.line}): {issue.message}", err=True)
            raise typer.Exit(code=1) from None
        except ConnectorError as exc:
            _die(exc.message, 3)
        except (ValueError, FileNotFoundError) as exc:
            _die(str(exc), 2)
        lines = [
            f"Offline check for {report['asset']} ({source_type}): {report['summary']['passed']} passed, {report['summary']['failed']} failed, {report['summary']['errors']} errors, {report['summary']['skipped']} skipped"
        ]
        for r in report["results"]:
            lines.append(
                f"  [{r['status']:7}] {r['severity']:8} {r['check_key']:28} {r['message'] or ''}"
            )
        _emit(state, report, lines)
        raise typer.Exit(code=0 if report["ok"] else 1)

    try:
        from datasentinel.contracts_helpers import ensure_contract

        with _client(ctx) as client:
            contract = ensure_contract(client, text, name)
            if contract.status != "ACTIVE":
                _die(f"Contract '{name}' is disabled; enable it before running checks", 2)
            accepted = client.contracts.start_run(contract.id)
            if not wait:
                _emit(
                    state,
                    {
                        "contract_id": contract.id,
                        "run_id": accepted.run_id,
                        "status": accepted.status,
                    },
                    [
                        f"Check run queued: {accepted.run_id} (contract {contract.id} v{contract.current_version})"
                    ],
                )
                return
            run = client.runs.wait(accepted.run_id, timeout=300)
            results = client.runs.results(run.id)
        data = {
            "contract_id": contract.id,
            "run": run.model_dump(mode="json"),
            "results": [r.model_dump(mode="json") for r in results],
        }
        if run.status != "SUCCEEDED":
            _emit(
                state, data, [f"Run {run.id}: {run.status} ({run.error_code}: {run.error_message})"]
            )
            raise typer.Exit(code=3)
        summary = run.summary_json
        lines = [
            f"Run {run.id}: {summary.get('passed', 0)} passed, {summary.get('failed', 0)} failed, {summary.get('errors', 0)} errors"
        ]
        for r in results:
            lines.append(f"  [{r.status:7}] {r.severity:8} {r.check_key:28} {r.message or ''}")
        _emit(state, data, lines)
        raise typer.Exit(
            code=0 if (summary.get("failed", 0) == 0 and summary.get("errors", 0) == 0) else 1
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


# ---- incidents ----
@incidents_app.command("list")
def incidents_list(
    ctx: typer.Context,
    state_filter: str | None = typer.Option(None, "--state"),
    severity: str | None = typer.Option(None, "--severity"),
    limit: int = typer.Option(50, "--limit"),
) -> None:
    """List incidents."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            page = client.incidents.list(state=state_filter, severity=severity, limit=limit)
        items = [i.model_dump(mode="json") for i in page.items]
        _emit(
            state,
            {"items": items, "next_cursor": page.next_cursor},
            [f"{i.severity:8} {i.state:12} {i.title} ({i.id})" for i in page.items]
            or ["No incidents."],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@incidents_app.command("ack")
def incidents_ack(
    ctx: typer.Context,
    incident_id: str = typer.Argument(...),
    note: str | None = typer.Option(None, "--note"),
) -> None:
    """Acknowledge an open incident."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            incident = client.incidents.acknowledge(incident_id, note)
        _emit(
            state,
            incident.model_dump(mode="json"),
            [f"Incident {incident.id} is now {incident.state}"],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@incidents_app.command("resolve")
def incidents_resolve(
    ctx: typer.Context,
    incident_id: str = typer.Argument(...),
    note: str = typer.Option(..., "--note"),
) -> None:
    """Resolve an incident with a resolution note."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            incident = client.incidents.resolve(incident_id, note)
        _emit(
            state,
            incident.model_dump(mode="json"),
            [f"Incident {incident.id} is now {incident.state}"],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


# ---- notifications ----
def _secret_env_value(env_name: str) -> str:
    value = os.environ.get(env_name)
    if value is None:
        _die(f"Environment variable {env_name} is not set", 2)
    if not value.strip():
        _die(f"Environment variable {env_name} is empty", 2)
    return value


def _resolve_channel(client: DataSentinelClient, target: str) -> Any:
    if len(target) == 36 and target.count("-") == 4:
        return client.notifications.get(target)
    page = client.notifications.list(limit=200)
    for channel in page.items:
        if channel.name == target:
            return channel
    raise DataSentinelError(f"Notification channel '{target}' not found")


def _channel_destination(channel: Any) -> str:
    cfg = channel.config_safe_json
    if channel.type == "EMAIL":
        recipients = cfg.get("recipients")
        return ", ".join(str(r) for r in recipients) if isinstance(recipients, list) else "-"
    if channel.type == "PAGERDUTY":
        return str(cfg.get("events_url") or "https://events.pagerduty.com/v2/enqueue")
    return str(cfg.get("url") or "-")


@notifications_app.command("list")
def notifications_list(
    ctx: typer.Context,
    limit: int = typer.Option(50, "--limit"),
) -> None:
    """List notification channels."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            page = client.notifications.list(limit=limit)
        items = [c.model_dump(mode="json") for c in page.items]
        _emit(
            state,
            {"items": items, "next_cursor": page.next_cursor},
            [
                f"{c.name:24} {c.type:10} {'on' if c.enabled else 'off':3} "
                f"{_channel_destination(c)} ({c.id})"
                for c in page.items
            ]
            or ["No notification channels."],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("show")
def notifications_show(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="Channel name or id"),
) -> None:
    """Show a notification channel (secrets are never returned)."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            channel = _resolve_channel(client, target)
        _emit(
            state,
            channel.model_dump(mode="json"),
            [
                f"{channel.name} [{channel.type}] enabled={'yes' if channel.enabled else 'no'} "
                f"id={channel.id}",
                f"destination: {_channel_destination(channel)}",
            ],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("add")
def notifications_add(
    ctx: typer.Context,
    name: str = typer.Argument(..., help="Channel name"),
    channel_type: str = typer.Option(
        ..., "--type", help="WEBHOOK | EMAIL | SLACK | TEAMS | PAGERDUTY"
    ),
    url: str | None = typer.Option(None, "--url", help="Webhook URL (WEBHOOK, SLACK or TEAMS)"),
    recipients: str | None = typer.Option(
        None, "--recipients", help="Comma-separated email addresses (EMAIL)"
    ),
    events_url: str | None = typer.Option(
        None, "--events-url", help="Optional Events API URL (PAGERDUTY)"
    ),
    secret_env: str | None = typer.Option(
        None, "--secret-env", help="Environment variable holding the signing secret/token/key"
    ),
) -> None:
    """Create a notification channel. Secrets are read from environment variables, never CLI args."""
    state = _state(ctx)
    ctype = channel_type.strip().upper()
    if ctype not in {"WEBHOOK", "EMAIL", "SLACK", "TEAMS", "PAGERDUTY"}:
        _die("Unsupported --type. Use WEBHOOK, EMAIL, SLACK, TEAMS or PAGERDUTY.", 2)
    config: dict[str, Any]
    secret: dict[str, Any] | None = None
    if ctype == "EMAIL":
        if url is not None or events_url is not None or secret_env is not None:
            _die("EMAIL channels only accept --recipients (no URL or secret)", 2)
        if not recipients:
            _die("EMAIL channels require --recipients", 2)
        addresses = [part.strip() for part in recipients.split(",") if part.strip()]
        if not addresses:
            _die("--recipients must contain at least one email address", 2)
        config = {"recipients": addresses}
    elif ctype == "PAGERDUTY":
        if url is not None or recipients is not None:
            _die("PAGERDUTY channels accept --events-url and --secret-env only", 2)
        if not secret_env:
            _die("PAGERDUTY channels require --secret-env (routing key environment variable)", 2)
        config = {"events_url": events_url.strip()} if events_url and events_url.strip() else {}
        secret = {"routing_key": _secret_env_value(secret_env)}
    else:
        if recipients is not None or events_url is not None:
            _die(f"{ctype} channels accept --url and optional --secret-env only", 2)
        if not url:
            _die(f"{ctype} channels require --url", 2)
        config = {"url": url}
        if secret_env is not None:
            secret = {_CHANNEL_SECRET_KEYS[ctype]: _secret_env_value(secret_env)}
    try:
        with _client(ctx) as client:
            channel = client.notifications.create(name, ctype, config, secret)
        _emit(
            state,
            channel.model_dump(mode="json"),
            [f"Created {channel.type} channel {channel.name} id={channel.id}"],
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("update")
def notifications_update(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="Channel name or id"),
    name: str | None = typer.Option(None, "--name", help="New channel name"),
    enable: bool = typer.Option(False, "--enable", help="Enable the channel"),
    disable: bool = typer.Option(False, "--disable", help="Disable the channel"),
    url: str | None = typer.Option(None, "--url", help="Replacement webhook URL"),
    recipients: str | None = typer.Option(
        None, "--recipients", help="Replacement comma-separated email addresses"
    ),
    events_url: str | None = typer.Option(
        None, "--events-url", help="Replacement PagerDuty Events API URL"
    ),
    clear_events_url: bool = typer.Option(
        False, "--clear-events-url", help="Clear the PagerDuty Events API URL override"
    ),
    secret_env: str | None = typer.Option(
        None, "--secret-env", help="Environment variable holding a replacement secret"
    ),
    clear_secret: bool = typer.Option(
        False, "--clear-secret", help="Remove a stored optional secret (WEBHOOK/SLACK/TEAMS)"
    ),
) -> None:
    """Update a channel's name, destination, secret or enabled state."""
    state = _state(ctx)
    if enable and disable:
        _die("--enable and --disable are mutually exclusive", 2)
    if secret_env is not None and clear_secret:
        _die("--secret-env and --clear-secret are mutually exclusive", 2)
    if events_url is not None and clear_events_url:
        _die("--events-url and --clear-events-url are mutually exclusive", 2)
    try:
        with _client(ctx) as client:
            channel = _resolve_channel(client, target)
            ctype = channel.type
            updates: dict[str, Any] = {}
            if name is not None:
                updates["name"] = name
            if enable:
                updates["enabled"] = True
            elif disable:
                updates["enabled"] = False
            if url is not None:
                if ctype not in {"WEBHOOK", "SLACK", "TEAMS"}:
                    _die("--url is only valid for WEBHOOK, SLACK and TEAMS channels", 2)
                updates["config"] = {"url": url}
            if recipients is not None:
                if ctype != "EMAIL":
                    _die("--recipients is only valid for EMAIL channels", 2)
                updates["config"] = {
                    "recipients": [part.strip() for part in recipients.split(",") if part.strip()]
                }
            if events_url is not None or clear_events_url:
                if ctype != "PAGERDUTY":
                    _die("--events-url/--clear-events-url are only valid for PAGERDUTY channels", 2)
                updates["config"] = (
                    {}
                    if clear_events_url or not events_url or not events_url.strip()
                    else {"events_url": events_url.strip()}
                )
            if clear_secret:
                if ctype not in {"WEBHOOK", "SLACK", "TEAMS"}:
                    _die(
                        "--clear-secret is only supported for WEBHOOK, SLACK and TEAMS channels", 2
                    )
                updates["secret"] = None
            elif secret_env is not None:
                if ctype not in _CHANNEL_SECRET_KEYS:
                    _die(f"{ctype} channels do not accept secrets", 2)
                updates["secret"] = {_CHANNEL_SECRET_KEYS[ctype]: _secret_env_value(secret_env)}
            if not updates:
                _die(
                    "Provide at least one update option: --name, --enable/--disable, --url, "
                    "--recipients, --events-url/--clear-events-url, --secret-env or --clear-secret",
                    2,
                )
            updated = client.notifications.update(
                channel.id, expected_version=channel.version, **updates
            )
        _emit(
            state,
            updated.model_dump(mode="json"),
            [
                f"Updated {updated.type} channel {updated.name} enabled="
                f"{'yes' if updated.enabled else 'no'} id={updated.id}"
            ],
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("test")
def notifications_test(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="Channel name or id"),
) -> None:
    """Send a test notification using the stored channel configuration."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            channel = _resolve_channel(client, target)
            result = client.notifications.test(channel.id)
        status = f" (HTTP {result.status_code})" if result.status_code is not None else ""
        _emit(
            state,
            result.model_dump(mode="json"),
            [f"{'OK' if result.ok else 'FAILED'}: {result.message}{status}"],
        )
        if not result.ok:
            raise typer.Exit(code=3)
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("delete")
def notifications_delete(
    ctx: typer.Context,
    target: str = typer.Argument(..., help="Channel name or id"),
) -> None:
    """Delete a notification channel."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            channel = _resolve_channel(client, target)
            client.notifications.delete(channel.id)
        _emit(
            state,
            {"deleted": True, "id": channel.id, "name": channel.name},
            [f"Deleted notification channel {channel.name} ({channel.id})"],
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("deliveries")
def notifications_deliveries(
    ctx: typer.Context,
    limit: int = typer.Option(50, "--limit"),
) -> None:
    """List recent notification delivery attempts."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            deliveries = client.notifications.deliveries(limit=limit)
        _emit(
            state,
            {"items": [d.model_dump(mode="json") for d in deliveries]},
            [
                f"{d.status:8} attempt={d.attempt_count} {d.event_type} "
                f"channel={d.channel_id} id={d.id}"
                for d in deliveries
            ]
            or ["No notification deliveries."],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@notifications_app.command("retry-delivery")
def notifications_retry_delivery(
    ctx: typer.Context,
    delivery_id: str = typer.Argument(..., help="Failed delivery id"),
) -> None:
    """Requeue a FAILED notification delivery (creates a durable outbox event)."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            delivery = client.notifications.retry_delivery(delivery_id)
        _emit(
            state,
            delivery.model_dump(mode="json"),
            [f"Delivery {delivery.id} requeued with status {delivery.status}"],
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@operations_app.command("dead-letters")
def operations_dead_letters(
    ctx: typer.Context,
    limit: int = typer.Option(50, "--limit"),
    cursor: str | None = typer.Option(None, "--cursor"),
) -> None:
    """List dead-lettered outbox events for the workspace."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            page = client.operations.dead_letters(limit=limit, cursor=cursor)
        _emit(
            state,
            {
                "items": [event.model_dump(mode="json") for event in page.items],
                "next_cursor": page.next_cursor,
            },
            [
                f"{event.event_type} attempts={event.attempts} id={event.id} "
                f"error={event.last_error or '-'}"
                for event in page.items
            ]
            or ["No dead-letter outbox events."],
        )
    except Exception as exc:
        _handle_exception(ctx, exc)


@operations_app.command("replay-dead-letter")
def operations_replay_dead_letter(
    ctx: typer.Context,
    event_id: str = typer.Argument(..., help="Dead-letter outbox event id"),
) -> None:
    """Requeue a dead-lettered outbox event for publication."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            replayed = client.operations.replay_dead_letter(event_id)
        _emit(
            state,
            replayed.model_dump(mode="json"),
            [f"Replayed outbox event {replayed.id}"],
        )
    except typer.Exit:
        raise
    except Exception as exc:
        _handle_exception(ctx, exc)


@app.command("lineage")
def lineage_command(
    ctx: typer.Context, asset_id: str = typer.Argument(..., help="Asset id")
) -> None:
    """Show upstream/downstream lineage for an asset."""
    state = _state(ctx)
    try:
        with _client(ctx) as client:
            data = client.lineage.get(asset_id)
        lines = [
            f"{n['direction']:10} d={n['depth']} {n['node_type']:7} {n['namespace']} :: {n['name']}"
            for n in data.get("nodes", [])
        ] or ["No lineage recorded for this asset."]
        _emit(state, data, lines)
    except Exception as exc:
        _handle_exception(ctx, exc)


def main() -> None:
    # Allow --json anywhere on the command line by hoisting it before the subcommand.
    if "--json" in sys.argv[1:]:
        sys.argv = [sys.argv[0], "--json", *[arg for arg in sys.argv[1:] if arg != "--json"]]
    app()


if __name__ == "__main__":
    main()
