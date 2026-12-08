"""Read-only SQLite schema introspection and schema/data diff engine."""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import quote

T = TypeVar("T")


def quote_ident(name: str) -> str:
    """Safely double-quote a SQLite identifier."""
    return '"' + name.replace('"', '""') + '"'


def normalize_sql(sql: str) -> str:
    """Normalize SQL whitespace and trailing semicolons for comparison."""
    return re.sub(r"\s+", " ", sql.strip().rstrip(";").strip())


def _safe_sort_key(value: Any) -> tuple[int, Any]:
    """Deterministic sort key across heterogeneous SQLite storage classes."""
    if value is None:
        return (0, "")
    if isinstance(value, (int, float)):
        return (1, value)
    if isinstance(value, str):
        return (2, value)
    if isinstance(value, bytes):
        return (3, value)
    return (4, str(value))


def _row_key_sort(key: tuple[Any, ...]) -> tuple[tuple[int, Any], ...]:
    return tuple(_safe_sort_key(part) for part in key)


def _values_equal(old_val: Any, new_val: Any) -> bool:
    return type(old_val) is type(new_val) and bool(old_val == new_val)


def _serialize_value(value: Any) -> Any:
    return {"__blob_hex__": value.hex()} if isinstance(value, bytes) else value


# --- Schema Models ---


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
        return [c.name for c in sorted((c for c in self.columns if c.pk > 0), key=lambda c: c.pk)]

    @property
    def column_map(self) -> dict[str, ColumnInfo]:
        return {c.name: c for c in self.columns}

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "sql": self.sql, "columns": [c.to_dict() for c in self.columns]}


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


# --- Diff Models ---


@dataclass(frozen=True)
class ColumnChange:
    name: str
    old: ColumnInfo
    new: ColumnInfo

    @property
    def changed_attributes(self) -> list[str]:
        checks = (
            ("type", self.old.type.upper() != self.new.type.upper()),
            ("notnull", self.old.notnull != self.new.notnull),
            ("default", self.old.default != self.new.default),
            ("pk", self.old.pk != self.new.pk),
        )
        return [attr for attr, changed in checks if changed]

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "changed": self.changed_attributes,
            "old": self.old.to_dict(),
            "new": self.new.to_dict(),
        }


@dataclass
class TableDiff:
    name: str
    old_table: TableInfo
    new_table: TableInfo
    columns_added: list[ColumnInfo] = field(default_factory=list)
    columns_dropped: list[ColumnInfo] = field(default_factory=list)
    columns_modified: list[ColumnChange] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.columns_added or self.columns_dropped or self.columns_modified)

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "columns_added": [c.to_dict() for c in self.columns_added],
            "columns_dropped": [c.to_dict() for c in self.columns_dropped],
            "columns_modified": [c.to_dict() for c in self.columns_modified],
        }


@dataclass(frozen=True)
class ObjectChange:
    name: str
    old_sql: str
    new_sql: str
    table: str | None = None

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"name": self.name, "old_sql": self.old_sql, "new_sql": self.new_sql}
        if self.table is not None:
            out["table"] = self.table
        return out


@dataclass
class SchemaDiff:
    tables_added: list[TableInfo] = field(default_factory=list)
    tables_dropped: list[TableInfo] = field(default_factory=list)
    tables_modified: list[TableDiff] = field(default_factory=list)
    indexes_added: list[IndexInfo] = field(default_factory=list)
    indexes_dropped: list[IndexInfo] = field(default_factory=list)
    indexes_modified: list[ObjectChange] = field(default_factory=list)
    triggers_added: list[TriggerInfo] = field(default_factory=list)
    triggers_dropped: list[TriggerInfo] = field(default_factory=list)
    triggers_modified: list[ObjectChange] = field(default_factory=list)
    views_added: list[ViewInfo] = field(default_factory=list)
    views_dropped: list[ViewInfo] = field(default_factory=list)
    views_modified: list[ObjectChange] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return any(
            (
                self.tables_added,
                self.tables_dropped,
                self.tables_modified,
                self.indexes_added,
                self.indexes_dropped,
                self.indexes_modified,
                self.triggers_added,
                self.triggers_dropped,
                self.triggers_modified,
                self.views_added,
                self.views_dropped,
                self.views_modified,
            )
        )

    def to_dict(self) -> dict[str, object]:
        def _group(added: list[Any], dropped: list[Any], modified: list[Any]) -> dict[str, object]:
            return {
                "added": [x.to_dict() for x in added],
                "dropped": [x.to_dict() for x in dropped],
                "modified": [x.to_dict() for x in modified],
            }

        return {
            "tables": _group(self.tables_added, self.tables_dropped, self.tables_modified),
            "indexes": _group(self.indexes_added, self.indexes_dropped, self.indexes_modified),
            "triggers": _group(self.triggers_added, self.triggers_dropped, self.triggers_modified),
            "views": _group(self.views_added, self.views_dropped, self.views_modified),
        }


@dataclass(frozen=True)
class RowUpdate:
    key: dict[str, Any]
    changes: dict[str, tuple[Any, Any]]

    def to_dict(self) -> dict[str, object]:
        return {
            "key": {k: _serialize_value(v) for k, v in self.key.items()},
            "changes": {
                col: {"old": _serialize_value(old_v), "new": _serialize_value(new_v)}
                for col, (old_v, new_v) in self.changes.items()
            },
        }


@dataclass
class TableDataDiff:
    table: str
    key_columns: list[str]
    use_rowid: bool = False
    inserts: list[dict[str, Any]] = field(default_factory=list)
    updates: list[RowUpdate] = field(default_factory=list)
    deletes: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    total_changes: int = 0

    @property
    def has_changes(self) -> bool:
        return bool(self.inserts or self.updates or self.deletes or self.total_changes > 0)

    def to_dict(self) -> dict[str, object]:
        return {
            "table": self.table,
            "key_columns": self.key_columns,
            "use_rowid": self.use_rowid,
            "inserts": [{k: _serialize_value(v) for k, v in r.items()} for r in self.inserts],
            "updates": [u.to_dict() for u in self.updates],
            "deletes": [{k: _serialize_value(v) for k, v in r.items()} for r in self.deletes],
            "truncated": self.truncated,
            "total_changes": self.total_changes,
        }


@dataclass
class DataDiff:
    tables: list[TableDataDiff] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return any(t.has_changes for t in self.tables)

    def to_dict(self) -> dict[str, object]:
        return {"tables": [t.to_dict() for t in self.tables]}


@dataclass
class DatabaseDiff:
    old_path: str
    new_path: str
    schema: SchemaDiff
    data: DataDiff | None = None

    @property
    def has_changes(self) -> bool:
        return self.schema.has_changes or (self.data is not None and self.data.has_changes)

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "old": self.old_path,
            "new": self.new_path,
            "has_changes": self.has_changes,
            "schema": self.schema.to_dict(),
        }
        if self.data is not None:
            result["data"] = self.data.to_dict()
        return result


# --- Introspection ---


def open_readonly(path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Open a SQLite database file strictly in read-only URI mode."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Database file not found: {path}")
    if p.is_dir():
        raise IsADirectoryError(f"Expected a SQLite file, got a directory: {path}")

    uri = f"file:{quote(p.resolve().as_posix(), safe='/:')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON;")
        conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
    except sqlite3.DatabaseError as exc:
        conn.close()
        raise sqlite3.DatabaseError(f"Invalid or unreadable SQLite database '{path}': {exc}") from exc
    return conn


def load_schema(
    conn: sqlite3.Connection,
    tables_filter: set[str] | None = None,
    exclude_tables: set[str] | None = None,
) -> DatabaseSchema:
    """Introspect tables, columns, indexes, triggers, and views from a connection."""
    schema = DatabaseSchema()
    cur = conn.cursor()

    def _is_included(name: str) -> bool:
        if tables_filter is not None and name not in tables_filter:
            return False
        if exclude_tables is not None and name in exclude_tables:
            return False
        return True

    cur.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name"
    )
    for obj_type, name, tbl_name, raw_sql in cur.fetchall():
        sql = raw_sql.strip()
        if obj_type == "table":
            if not _is_included(name):
                continue
            columns = [
                ColumnInfo(
                    cid=int(row[0]),
                    name=str(row[1]),
                    type=str(row[2] or ""),
                    notnull=bool(row[3]),
                    default=row[4],
                    pk=int(row[5]),
                )
                for row in conn.execute(f"PRAGMA table_info({quote_ident(name)})").fetchall()
            ]
            schema.tables[name] = TableInfo(name=name, sql=sql, columns=columns)
        elif obj_type == "index":
            if _is_included(tbl_name):
                schema.indexes[name] = IndexInfo(name=name, table=tbl_name, sql=sql)
        elif obj_type == "trigger":
            if _is_included(tbl_name):
                schema.triggers[name] = TriggerInfo(name=name, table=tbl_name, sql=sql)
        elif obj_type == "view":
            if _is_included(name):
                schema.views[name] = ViewInfo(name=name, sql=sql)

    return schema


# --- Diff Engine ---


def _diff_objects(
    old_map: dict[str, T],
    new_map: dict[str, T],
    *,
    has_table: bool,
) -> tuple[list[T], list[T], list[ObjectChange]]:
    added = [new_map[name] for name in sorted(set(new_map) - set(old_map))]
    dropped = [old_map[name] for name in sorted(set(old_map) - set(new_map))]
    modified: list[ObjectChange] = []
    for name in sorted(set(old_map) & set(new_map)):
        old_obj: Any = old_map[name]
        new_obj: Any = new_map[name]
        table_changed = has_table and old_obj.table != new_obj.table
        if table_changed or normalize_sql(old_obj.sql) != normalize_sql(new_obj.sql):
            modified.append(
                ObjectChange(
                    name=name,
                    old_sql=old_obj.sql,
                    new_sql=new_obj.sql,
                    table=new_obj.table if has_table else None,
                )
            )
    return added, dropped, modified


def diff_schemas(old: DatabaseSchema, new: DatabaseSchema) -> SchemaDiff:
    """Compare two DatabaseSchema objects and return their structured diff."""
    old_names, new_names = set(old.tables), set(new.tables)
    tables_added = [new.tables[n] for n in sorted(new_names - old_names)]
    tables_dropped = [old.tables[n] for n in sorted(old_names - new_names)]
    tables_modified: list[TableDiff] = []

    for name in sorted(old_names & new_names):
        old_tbl, new_tbl = old.tables[name], new.tables[name]
        old_cols, new_cols = old_tbl.column_map, new_tbl.column_map
        tbl_diff = TableDiff(
            name=name,
            old_table=old_tbl,
            new_table=new_tbl,
            columns_added=[c for c in new_tbl.columns if c.name not in old_cols],
            columns_dropped=[c for c in old_tbl.columns if c.name not in new_cols],
            columns_modified=[
                ColumnChange(name=c.name, old=old_cols[c.name], new=c)
                for c in new_tbl.columns
                if c.name in old_cols and old_cols[c.name].signature() != c.signature()
            ],
        )
        if tbl_diff.has_changes:
            tables_modified.append(tbl_diff)

    idx_add, idx_drop, idx_mod = _diff_objects(old.indexes, new.indexes, has_table=True)
    trg_add, trg_drop, trg_mod = _diff_objects(old.triggers, new.triggers, has_table=True)
    view_add, view_drop, view_mod = _diff_objects(old.views, new.views, has_table=False)

    return SchemaDiff(
        tables_added=tables_added,
        tables_dropped=tables_dropped,
        tables_modified=tables_modified,
        indexes_added=idx_add,
        indexes_dropped=idx_drop,
        indexes_modified=idx_mod,
        triggers_added=trg_add,
        triggers_dropped=trg_drop,
        triggers_modified=trg_mod,
        views_added=view_add,
        views_dropped=view_drop,
        views_modified=view_mod,
    )


def _supports_rowid(conn: sqlite3.Connection, table_name: str) -> bool:
    try:
        conn.execute(f"SELECT rowid FROM {quote_ident(table_name)} LIMIT 0")
        return True
    except sqlite3.OperationalError:
        return False


def _fetch_keyed_rows(
    conn: sqlite3.Connection,
    table: TableInfo,
    key_columns: list[str],
    use_rowid: bool,
) -> dict[tuple[Any, ...], dict[str, Any]]:
    col_names = [c.name for c in table.columns]
    select_list = ", ".join(quote_ident(c) for c in col_names)
    prefix = "rowid, " if use_rowid else ""
    rows: dict[tuple[Any, ...], dict[str, Any]] = {}
    for raw in conn.execute(f"SELECT {prefix}{select_list} FROM {quote_ident(table.name)}"):
        if use_rowid:
            rows[(raw[0],)] = dict(zip(col_names, raw[1:]))
        else:
            row_dict = dict(zip(col_names, raw))
            rows[tuple(row_dict[k] for k in key_columns)] = row_dict
    return rows


def _record_change(target: list[Any], item: Any, tbl_data: TableDataDiff, limit: int) -> None:
    tbl_data.total_changes += 1
    shown = len(tbl_data.inserts) + len(tbl_data.updates) + len(tbl_data.deletes)
    if limit <= 0 or shown < limit:
        target.append(item)
    else:
        tbl_data.truncated = True


def diff_data(
    old_conn: sqlite3.Connection,
    new_conn: sqlite3.Connection,
    old_schema: DatabaseSchema,
    new_schema: DatabaseSchema,
    limit: int = 1000,
) -> DataDiff:
    """Compare row-level data across tables present in old and/or new schemas."""
    result = DataDiff()

    # 1. Tables present in both databases
    for name in sorted(set(old_schema.tables) & set(new_schema.tables)):
        old_tbl, new_tbl = old_schema.tables[name], new_schema.tables[name]
        old_pks, new_pks = old_tbl.primary_key_columns, new_tbl.primary_key_columns

        if old_pks and old_pks == new_pks:
            key_cols, use_rowid = new_pks, False
        elif _supports_rowid(old_conn, name) and _supports_rowid(new_conn, name):
            key_cols, use_rowid = ["rowid"], True
        else:
            common = [c.name for c in new_tbl.columns if c.name in old_tbl.column_map]
            if not common:
                continue
            key_cols, use_rowid = common, False

        old_rows = _fetch_keyed_rows(old_conn, old_tbl, key_cols, use_rowid)
        new_rows = _fetch_keyed_rows(new_conn, new_tbl, key_cols, use_rowid)
        old_col_names = set(old_tbl.column_map)
        new_col_names = [c.name for c in new_tbl.columns]
        tbl_data = TableDataDiff(table=name, key_columns=key_cols, use_rowid=use_rowid)

        for key in sorted(set(old_rows) - set(new_rows), key=_row_key_sort):
            row_copy = dict(old_rows[key])
            if use_rowid:
                row_copy["__rowid__"] = key[0]
            _record_change(tbl_data.deletes, row_copy, tbl_data, limit)

        for key in sorted(set(old_rows) & set(new_rows), key=_row_key_sort):
            old_row, new_row = old_rows[key], new_rows[key]
            changes: dict[str, tuple[Any, Any]] = {}
            for col in new_col_names:
                if col in old_col_names:
                    if not _values_equal(old_row[col], new_row[col]):
                        changes[col] = (old_row[col], new_row[col])
                elif new_row[col] is not None:
                    changes[col] = (None, new_row[col])
            if changes:
                _record_change(
                    tbl_data.updates,
                    RowUpdate(key=dict(zip(key_cols, key)), changes=changes),
                    tbl_data,
                    limit,
                )

        for key in sorted(set(new_rows) - set(old_rows), key=_row_key_sort):
            _record_change(tbl_data.inserts, dict(new_rows[key]), tbl_data, limit)

        if tbl_data.has_changes:
            result.tables.append(tbl_data)

    # 2. Newly added tables: include their initial rows as inserts
    for name in sorted(set(new_schema.tables) - set(old_schema.tables)):
        new_tbl = new_schema.tables[name]
        pks = new_tbl.primary_key_columns
        use_rowid = not pks and _supports_rowid(new_conn, name)
        key_cols = pks or (["rowid"] if use_rowid else [c.name for c in new_tbl.columns])
        if not key_cols:
            continue
        new_rows = _fetch_keyed_rows(new_conn, new_tbl, key_cols, use_rowid)
        if not new_rows:
            continue

        tbl_data = TableDataDiff(table=name, key_columns=key_cols, use_rowid=use_rowid)
        for key in sorted(new_rows, key=_row_key_sort):
            _record_change(tbl_data.inserts, dict(new_rows[key]), tbl_data, limit)
        if tbl_data.has_changes:
            result.tables.append(tbl_data)

    return result


def diff_databases(
    old_path: str,
    new_path: str,
    *,
    include_data: bool = False,
    tables: list[str] | None = None,
    exclude_tables: list[str] | None = None,
    limit: int = 1000,
) -> DatabaseDiff:
    """Open both SQLite databases read-only and compute schema (and optional data) diff."""
    tables_filter = set(tables) if tables else None
    excluded = set(exclude_tables) if exclude_tables else None
    with (
        contextlib.closing(open_readonly(old_path)) as old_conn,
        contextlib.closing(open_readonly(new_path)) as new_conn,
    ):
        old_schema = load_schema(old_conn, tables_filter=tables_filter, exclude_tables=excluded)
        new_schema = load_schema(new_conn, tables_filter=tables_filter, exclude_tables=excluded)
        schema_diff = diff_schemas(old_schema, new_schema)
        data_diff = (
            diff_data(old_conn, new_conn, old_schema, new_schema, limit=limit)
            if include_data
            else None
        )
        return DatabaseDiff(old_path=old_path, new_path=new_path, schema=schema_diff, data=data_diff)
