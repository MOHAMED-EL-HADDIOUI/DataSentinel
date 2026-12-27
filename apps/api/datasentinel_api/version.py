"""Single application version derived from the installed package metadata."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("datasentinel-api")
except PackageNotFoundError:  # pragma: no cover - package is always installed in the workspace
    __version__ = "0.0.0"

APP_VERSION = __version__

__all__ = ["APP_VERSION", "__version__"]
