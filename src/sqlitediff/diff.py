"""Schema and row-level data diffing for SQLite databases."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from sqlitediff.schema import (
    ColumnInfo,
    DatabaseSchema,
    IndexInfo,
    TableInfo,
    TriggerInfo,
    ViewInfo,
    load_schema,
    normalize_sql,
    open_readonly,
    quote_ident,
)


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
    if old_val is None and new_val is None:
        return True
    if old_val is None or new_val is None:
        return False
    if type(old_val) is not type(new_val):
        return False
    return bool(old_val == new_val)


def _serialize_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"__blob_hex__": value.hex()}
    return value


@dataclass(frozen=True)
class ColumnChange:
    name: str
    old: ColumnInfo
    new: ColumnInfo

    @property
    def changed_attributes(self) -> list[str]:
        attrs: list[str] = []
        if self.old.type.upper() != self.new.type.upper():
            attrs.append("type")
        if self.old.notnull != self.new.notnull:
            attrs.append("notnull")
        if self.old.default != self.new.default:
            attrs.append("default")
        if self.old.pk != self.new.pk:
            attrs.append("pk")
        return attrs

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
        out: dict[str, object] = {
            "name": self.name,
            "old_sql": self.old_sql,
            "new_sql": self.new_sql,
        }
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
            [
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
            ]
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "tables": {
                "added": [t.to_dict() for t in self.tables_added],
                "dropped": [t.to_dict() for t in self.tables_dropped],
                "modified": [t.to_dict() for t in self.tables_modified],
            },
            "indexes": {
                "added": [i.to_dict() for i in self.indexes_added],
                "dropped": [i.to_dict() for i in self.indexes_dropped],
                "modified": [i.to_dict() for i in self.indexes_modified],
            },
            "triggers": {
                "added": [t.to_dict() for t in self.triggers_added],
                "dropped": [t.to_dict() for t in self.triggers_dropped],
                "modified": [t.to_dict() for t in self.triggers_modified],
            },
            "views": {
                "added": [v.to_dict() for v in self.views_added],
                "dropped": [v.to_dict() for v in self.views_dropped],
                "modified": [v.to_dict() for v in self.views_modified],
            },
        }


@dataclass(frozen=True)
class RowUpdate:
    key: dict[str, Any]
    changes: dict[str, tuple[Any, Any]]

    def to_dict(self) -> dict[str, object]:
        return {
            "key": {k: _serialize_value(v) for k, v in self.key.items()},
            "changes": {
                col: {
                    "old": _serialize_value(old_v),
                    "new": _serialize_value(new_v),
                }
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


def diff_schemas(old: DatabaseSchema, new: DatabaseSchema) -> SchemaDiff:
    """Compare two DatabaseSchema objects and return their structured diff."""
    result = SchemaDiff()

    old_table_names = set(old.tables)
    new_table_names = set(new.tables)

    for name in sorted(new_table_names - old_table_names):
        result.tables_added.append(new.tables[name])

    for name in sorted(old_table_names - new_table_names):
        result.tables_dropped.append(old.tables[name])

    for name in sorted(old_table_names & new_table_names):
        old_tbl = old.tables[name]
        new_tbl = new.tables[name]
        old_cols = old_tbl.column_map
        new_cols = new_tbl.column_map

        tbl_diff = TableDiff(name=name, old_table=old_tbl, new_table=new_tbl)

        for col in new_tbl.columns:
            if col.name not in old_cols:
                tbl_diff.columns_added.append(col)

        for col in old_tbl.columns:
            if col.name not in new_cols:
                tbl_diff.columns_dropped.append(col)

        for col in new_tbl.columns:
            if col.name in old_cols:
                old_col = old_cols[col.name]
                if old_col.signature() != col.signature():
                    tbl_diff.columns_modified.append(
                        ColumnChange(name=col.name, old=old_col, new=col)
                    )

        if tbl_diff.has_changes:
            result.tables_modified.append(tbl_diff)

    # Indexes
    for name in sorted(set(new.indexes) - set(old.indexes)):
        result.indexes_added.append(new.indexes[name])
    for name in sorted(set(old.indexes) - set(new.indexes)):
        result.indexes_dropped.append(old.indexes[name])
    for name in sorted(set(old.indexes) & set(new.indexes)):
        old_idx = old.indexes[name]
        new_idx = new.indexes[name]
        if old_idx.table != new_idx.table or normalize_sql(old_idx.sql) != normalize_sql(
            new_idx.sql
        ):
            result.indexes_modified.append(
                ObjectChange(
                    name=name,
                    old_sql=old_idx.sql,
                    new_sql=new_idx.sql,
                    table=new_idx.table,
                )
            )

    # Triggers
    for name in sorted(set(new.triggers) - set(old.triggers)):
        result.triggers_added.append(new.triggers[name])
    for name in sorted(set(old.triggers) - set(new.triggers)):
        result.triggers_dropped.append(old.triggers[name])
    for name in sorted(set(old.triggers) & set(new.triggers)):
        old_trg = old.triggers[name]
        new_trg = new.triggers[name]
        if old_trg.table != new_trg.table or normalize_sql(old_trg.sql) != normalize_sql(
            new_trg.sql
        ):
            result.triggers_modified.append(
                ObjectChange(
                    name=name,
                    old_sql=old_trg.sql,
                    new_sql=new_trg.sql,
                    table=new_trg.table,
                )
            )

    # Views
    for name in sorted(set(new.views) - set(old.views)):
        result.views_added.append(new.views[name])
    for name in sorted(set(old.views) - set(new.views)):
        result.views_dropped.append(old.views[name])
    for name in sorted(set(old.views) & set(new.views)):
        old_view = old.views[name]
        new_view = new.views[name]
        if normalize_sql(old_view.sql) != normalize_sql(new_view.sql):
            result.views_modified.append(
                ObjectChange(name=name, old_sql=old_view.sql, new_sql=new_view.sql)
            )

    return result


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
    select_cols = [quote_ident(c) for c in col_names]
    if use_rowid:
        query = f"SELECT rowid, {', '.join(select_cols)} FROM {quote_ident(table.name)}"
    else:
        query = f"SELECT {', '.join(select_cols)} FROM {quote_ident(table.name)}"

    rows: dict[tuple[Any, ...], dict[str, Any]] = {}
    cur = conn.execute(query)
    for raw in cur:
        if use_rowid:
            rowid_val = raw[0]
            row_dict = dict(zip(col_names, raw[1:]))
            rows[(rowid_val,)] = row_dict
        else:
            row_dict = dict(zip(col_names, raw))
            key = tuple(row_dict[k] for k in key_columns)
            rows[key] = row_dict
    return rows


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
        old_tbl = old_schema.tables[name]
        new_tbl = new_schema.tables[name]

        old_pks = old_tbl.primary_key_columns
        new_pks = new_tbl.primary_key_columns

        if old_pks and old_pks == new_pks:
            key_cols = new_pks
            use_rowid = False
        elif _supports_rowid(old_conn, name) and _supports_rowid(new_conn, name):
            key_cols = ["rowid"]
            use_rowid = True
        else:
            # Fallback to common columns as composite key
            common = [c.name for c in new_tbl.columns if c.name in old_tbl.column_map]
            if not common:
                continue
            key_cols = common
            use_rowid = False

        old_rows = _fetch_keyed_rows(old_conn, old_tbl, key_cols, use_rowid)
        new_rows = _fetch_keyed_rows(new_conn, new_tbl, key_cols, use_rowid)

        old_col_names = set(old_tbl.column_map)
        new_col_names = [c.name for c in new_tbl.columns]

        tbl_data = TableDataDiff(table=name, key_columns=key_cols, use_rowid=use_rowid)
        recorded = 0

        def _can_record() -> bool:
            return limit <= 0 or recorded < limit

        # Deletes
        for key in sorted(set(old_rows) - set(new_rows), key=_row_key_sort):
            tbl_data.total_changes += 1
            if _can_record():
                row_copy = dict(old_rows[key])
                if use_rowid:
                    row_copy["__rowid__"] = key[0]
                tbl_data.deletes.append(row_copy)
                recorded += 1
            else:
                tbl_data.truncated = True

        # Updates
        for key in sorted(set(old_rows) & set(new_rows), key=_row_key_sort):
            old_row = old_rows[key]
            new_row = new_rows[key]
            changes: dict[str, tuple[Any, Any]] = {}
            for col in new_col_names:
                if col in old_col_names:
                    if not _values_equal(old_row[col], new_row[col]):
                        changes[col] = (old_row[col], new_row[col])
                else:
                    # Newly added column with non-null value
                    if new_row[col] is not None:
                        changes[col] = (None, new_row[col])
            if changes:
                tbl_data.total_changes += 1
                if _can_record():
                    key_dict = dict(zip(key_cols, key))
                    tbl_data.updates.append(RowUpdate(key=key_dict, changes=changes))
                    recorded += 1
                else:
                    tbl_data.truncated = True

        # Inserts
        for key in sorted(set(new_rows) - set(old_rows), key=_row_key_sort):
            tbl_data.total_changes += 1
            if _can_record():
                tbl_data.inserts.append(dict(new_rows[key]))
                recorded += 1
            else:
                tbl_data.truncated = True

        if tbl_data.has_changes:
            result.tables.append(tbl_data)

    # 2. Newly added tables: include their initial rows as inserts
    for name in sorted(set(new_schema.tables) - set(old_schema.tables)):
        new_tbl = new_schema.tables[name]
        pks = new_tbl.primary_key_columns
        use_rowid = not pks and _supports_rowid(new_conn, name)
        key_cols = pks if pks else (["rowid"] if use_rowid else [c.name for c in new_tbl.columns])
        if not key_cols:
            continue
        new_rows = _fetch_keyed_rows(new_conn, new_tbl, key_cols, use_rowid)
        if not new_rows:
            continue

        tbl_data = TableDataDiff(table=name, key_columns=key_cols, use_rowid=use_rowid)
        recorded = 0
        for key in sorted(new_rows, key=_row_key_sort):
            tbl_data.total_changes += 1
            if limit <= 0 or recorded < limit:
                tbl_data.inserts.append(dict(new_rows[key]))
                recorded += 1
            else:
                tbl_data.truncated = True

        if tbl_data.has_changes:
            result.tables.append(tbl_data)

    return result


def diff_databases(
    old_path: str,
    new_path: str,
    *,
    include_data: bool = False,
    tables: list[str] | None = None,
    limit: int = 1000,
) -> DatabaseDiff:
    """Open both SQLite databases read-only and compute schema (and optional data) diff."""
    tables_filter = set(tables) if tables else None

    old_conn = open_readonly(old_path)
    try:
        new_conn = open_readonly(new_path)
        try:
            old_schema = load_schema(old_conn, tables_filter=tables_filter)
            new_schema = load_schema(new_conn, tables_filter=tables_filter)
            schema_diff = diff_schemas(old_schema, new_schema)
            data_diff: DataDiff | None = None
            if include_data:
                data_diff = diff_data(
                    old_conn,
                    new_conn,
                    old_schema,
                    new_schema,
                    limit=limit,
                )
            return DatabaseDiff(
                old_path=old_path,
                new_path=new_path,
                schema=schema_diff,
                data=data_diff,
            )
        finally:
            new_conn.close()
    finally:
        old_conn.close()
