"""Zero-dependency CLI to diff SQLite schemas and data and generate SQL migrations."""

from __future__ import annotations

__version__ = "0.1.0"

from sqlitediff.diff import (
    ColumnChange,
    DatabaseDiff,
    DataDiff,
    ObjectChange,
    RowUpdate,
    SchemaDiff,
    TableDataDiff,
    TableDiff,
    diff_databases,
    diff_schemas,
)
from sqlitediff.schema import (
    ColumnInfo,
    DatabaseSchema,
    IndexInfo,
    TableInfo,
    TriggerInfo,
    ViewInfo,
    load_schema,
    open_readonly,
)
from sqlitediff.sqlgen import generate_sql

__all__ = [
    "__version__",
    "ColumnChange",
    "ColumnInfo",
    "DatabaseDiff",
    "DatabaseSchema",
    "DataDiff",
    "IndexInfo",
    "ObjectChange",
    "RowUpdate",
    "SchemaDiff",
    "TableDataDiff",
    "TableDiff",
    "TableInfo",
    "TriggerInfo",
    "ViewInfo",
    "diff_databases",
    "diff_schemas",
    "generate_sql",
    "load_schema",
    "open_readonly",
]
