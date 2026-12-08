"""Read-only SQLite schema introspection."""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote


def quote_ident(name: str) -> str:
    """Safely double-quote a SQLite identifier."""
    return '"' + name.replace('"', '""') + '"'


def normalize_sql(sql: str) -> str:
    """Normalize SQL statement whitespace and trailing semicolons for comparison."""
    cleaned = sql.strip().rstrip(";").strip()
    return re.sub(r"\s+", " ", cleaned)


@dataclass(frozen=True)
class ColumnInfo:
    cid: int
    name: str
    type: str
    notnull: bool
    default: str | None
    pk: int

    def signature(self) -> tuple[str, bool, str | None, int]:
        return (self.type.upper(), self.notnull, self.default, self.pk)

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "type": self.type,
            "notnull": self.notnull,
            "default": self.default,
            "pk": self.pk,
        }


@dataclass(frozen=True)
class TableInfo:
    name: str
    sql: str
    columns: list[ColumnInfo] = field(default_factory=list)

    @property
    def primary_key_columns(self) -> list[str]:
        pks = [c for c in self.columns if c.pk > 0]
        pks.sort(key=lambda c: c.pk)
        return [c.name for c in pks]

    @property
    def column_map(self) -> dict[str, ColumnInfo]:
        return {c.name: c for c in self.columns}

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "sql": self.sql,
            "columns": [c.to_dict() for c in self.columns],
        }


@dataclass(frozen=True)
class IndexInfo:
    name: str
    table: str
    sql: str

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "table": self.table, "sql": self.sql}


@dataclass(frozen=True)
class TriggerInfo:
    name: str
    table: str
    sql: str

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "table": self.table, "sql": self.sql}


@dataclass(frozen=True)
class ViewInfo:
    name: str
    sql: str

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "sql": self.sql}


@dataclass
class DatabaseSchema:
    tables: dict[str, TableInfo] = field(default_factory=dict)
    indexes: dict[str, IndexInfo] = field(default_factory=dict)
    triggers: dict[str, TriggerInfo] = field(default_factory=dict)
    views: dict[str, ViewInfo] = field(default_factory=dict)


def open_readonly(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Open a SQLite database file strictly in read-only URI mode."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Database file not found: {path}")
    if p.is_dir():
        raise IsADirectoryError(f"Expected a SQLite file, got a directory: {path}")

    resolved = p.resolve()
    encoded = quote(resolved.as_posix(), safe="/:")
    uri = f"file:{encoded}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON;")
        conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise sqlite3.DatabaseError(f"Invalid or unreadable SQLite database '{path}': {exc}") from exc
    return conn


def load_schema(conn: sqlite3.Connection, tables_filter: set[str] | None = None) -> DatabaseSchema:
    """Introspect tables, columns, indexes, triggers, and views from a connection."""
    schema = DatabaseSchema()
    cur = conn.cursor()

    # Tables (exclude internal sqlite_* tables)
    cur.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    )
    for name, sql in cur.fetchall():
        if tables_filter is not None and name not in tables_filter:
            continue
        if not sql:
            continue
        col_cur = conn.execute(f"PRAGMA table_info({quote_ident(name)})")
        columns = [
            ColumnInfo(
                cid=int(row[0]),
                name=str(row[1]),
                type=str(row[2] or ""),
                notnull=bool(row[3]),
                default=row[4],
                pk=int(row[5]),
            )
            for row in col_cur.fetchall()
        ]
        schema.tables[name] = TableInfo(name=name, sql=sql.strip(), columns=columns)

    # Explicit indexes (exclude sqlite autoindexes where sql IS NULL)
    cur.execute(
        "SELECT name, tbl_name, sql FROM sqlite_master "
        "WHERE type = 'index' AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    )
    for name, tbl_name, sql in cur.fetchall():
        if tables_filter is not None and tbl_name not in tables_filter:
            continue
        schema.indexes[name] = IndexInfo(name=name, table=tbl_name, sql=sql.strip())

    # Triggers
    cur.execute(
        "SELECT name, tbl_name, sql FROM sqlite_master "
        "WHERE type = 'trigger' AND sql IS NOT NULL "
        "ORDER BY name"
    )
    for name, tbl_name, sql in cur.fetchall():
        if tables_filter is not None and tbl_name not in tables_filter:
            continue
        schema.triggers[name] = TriggerInfo(name=name, table=tbl_name, sql=sql.strip())

    # Views (included when no table filter is active, or if view name is explicitly listed)
    cur.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type = 'view' AND sql IS NOT NULL "
        "ORDER BY name"
    )
    for name, sql in cur.fetchall():
        if tables_filter is not None and name not in tables_filter:
            continue
        schema.views[name] = ViewInfo(name=name, sql=sql.strip())

    return schema
