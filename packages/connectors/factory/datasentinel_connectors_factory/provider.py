from __future__ import annotations

import json
from typing import Any

from datasentinel_application.models import DataSource
from datasentinel_application.ports import SecretCipher
from datasentinel_application.settings import Settings
from datasentinel_connectors_base.errors import ConnectorPermanentError
from datasentinel_connectors_base.protocol import DataConnector
from datasentinel_connectors_duckdb import DuckDBConnector
from datasentinel_connectors_files import FilesConnector
from datasentinel_connectors_mysql import MySQLConnector
from datasentinel_connectors_postgres import PostgresConnector
from datasentinel_connectors_s3 import S3Connector
from datasentinel_connectors_sqlite import SQLiteConnector


class DefaultConnectorProvider:
    """Opens a source connector, decrypting its secret only in the execution plane."""

    def __init__(self, cipher: SecretCipher, settings: Settings) -> None:
        self.cipher = cipher
        self.settings = settings

    def _secret(self, source: DataSource) -> dict[str, Any]:
        if not source.secret_encrypted:
            return {}
        data = json.loads(self.cipher.decrypt(source.secret_encrypted))
        if not isinstance(data, dict):
            raise ConnectorPermanentError(
                "Stored source secret has an invalid shape", code="invalid_secret"
            )
        return {str(k): v for k, v in data.items()}

    def open(self, source: DataSource) -> DataConnector:
        secret = self._secret(source)
        config = dict(source.config_safe_json or {})
        if source.type == "postgres":
            return PostgresConnector(
                config,
                secret,
                allow_private_hosts=self.settings.allow_private_source_hosts,
                statement_timeout_ms=self.settings.db_statement_timeout_ms,
            )
        if source.type == "mysql":
            return MySQLConnector(
                config,
                secret,
                allow_private_hosts=self.settings.allow_private_source_hosts,
                statement_timeout_ms=self.settings.db_statement_timeout_ms,
            )
        if source.type in {"csv", "parquet", "jsonl"}:
            return FilesConnector(config, self.settings.allowed_file_roots, source.type)
        if source.type == "duckdb":
            return DuckDBConnector(config, self.settings.allowed_file_roots)
        if source.type == "sqlite":
            return SQLiteConnector(config, self.settings.allowed_file_roots)
        if source.type == "s3":
            return S3Connector(
                config,
                secret,
                allow_private_hosts=self.settings.allow_private_source_hosts,
            )
        raise ConnectorPermanentError(
            f"Unsupported source type '{source.type}'", code="unsupported_source_type"
        )
