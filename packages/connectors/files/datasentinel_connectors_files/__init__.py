"""Local CSV, Parquet and JSON Lines connector executed through DuckDB."""

from datasentinel_connectors_files.connector import FilesConnector, file_type_for_source

__all__ = ["FilesConnector", "file_type_for_source"]
