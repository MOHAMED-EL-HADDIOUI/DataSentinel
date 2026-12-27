"""Export the FastAPI OpenAPI schema for the TypeScript client.

Usage: uv run python scripts/export_openapi.py
Writes apps/web/lib/api/openapi.json. Run `pnpm --filter web generate:api` afterwards.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "apps" / "web" / "lib" / "api" / "openapi.json"


def main() -> None:
    warnings.filterwarnings("ignore")
    from datasentinel_application.settings import Settings

    from datasentinel_api.main import create_app

    settings = Settings(_env_file=None, app_env="test")
    app = create_app(settings)
    schema = app.openapi()
    app.state.engine.dispose()
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
    print(
        f"Wrote {TARGET} ({len(schema['paths'])} paths, {len(schema['components']['schemas'])} schemas)"
    )


if __name__ == "__main__":
    main()
