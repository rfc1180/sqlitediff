"""Zero-dependency CLI to diff SQLite schemas and data and generate SQL migrations."""

from __future__ import annotations

__version__ = "0.2.0"

from sqlitediff.diff import (
    ColumnChange,
    ColumnInfo,
    DatabaseDiff,
    DatabaseSchema,
    DataDiff,
    IndexInfo,
    ObjectChange,
    RowUpdate,
    SchemaDiff,
    TableDataDiff,
    TableDiff,
    TableInfo,
    TriggerInfo,
    ViewInfo,
    diff_databases,
    diff_schemas,
    load_schema,
    open_readonly,
)
from sqlitediff.render import format_human, format_json, format_summary, generate_sql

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
    "format_human",
    "format_json",
    "format_summary",
    "generate_sql",
    "load_schema",
    "open_readonly",
]
