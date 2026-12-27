"""PostgreSQL source connector with SQL-pushdown profiling and checks."""

from datasentinel_connectors_base.hostpolicy import validate_source_host

from datasentinel_connectors_postgres.connector import PostgresConnector

__all__ = ["PostgresConnector", "validate_source_host"]
