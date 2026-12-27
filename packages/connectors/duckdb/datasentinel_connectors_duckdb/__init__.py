"""DuckDB connector package."""

from datasentinel_connectors_duckdb.connector import DuckDBConnector, DuckDBRunner, quote_sql_string

__all__ = ["DuckDBConnector", "DuckDBRunner", "quote_sql_string"]
