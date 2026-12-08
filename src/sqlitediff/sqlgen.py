"""Executable SQL migration generator from a DatabaseDiff."""

from __future__ import annotations

from typing import Any

from sqlitediff.diff import DatabaseDiff, TableDiff
from sqlitediff.schema import ColumnInfo, quote_ident


def format_sql_literal(value: Any) -> str:
    """Format a Python value as a safe SQLite SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, bytes):
        return f"X'{value.hex().upper()}'"
    if isinstance(value, str):
        escaped = value.replace("'", "''")
        return f"'{escaped}'"
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def _column_definition(col: ColumnInfo) -> str:
    parts = [quote_ident(col.name)]
    if col.type:
        parts.append(col.type)
    if col.notnull:
        parts.append("NOT NULL")
    if col.default is not None:
        parts.append(f"DEFAULT {col.default}")
    return " ".join(parts)


def _needs_table_rebuild(tbl_diff: TableDiff) -> bool:
    if tbl_diff.columns_modified:
        return True
    for col in tbl_diff.columns_added:
        if col.pk > 0:
            return True
        if col.notnull and col.default is None:
            return True
    for col in tbl_diff.columns_dropped:
        if col.pk > 0:
            return True
    return False


def _where_clause(key: dict[str, Any], use_rowid: bool) -> str:
    conditions: list[str] = []
    for col, val in key.items():
        col_expr = "rowid" if (use_rowid and col == "rowid") else quote_ident(col)
        if val is None:
            conditions.append(f"{col_expr} IS NULL")
        else:
            conditions.append(f"{col_expr} = {format_sql_literal(val)}")
    return " AND ".join(conditions)


def generate_sql(diff: DatabaseDiff) -> str:
    """Generate an executable SQLite migration script wrapped in a transaction."""
    if not diff.has_changes:
        return "-- No differences found.\n"

    lines: list[str] = ["BEGIN TRANSACTION;"]
    schema = diff.schema

    # 1. Drop removed or modified triggers and views
    for trg in schema.triggers_dropped:
        lines.append(f"DROP TRIGGER IF EXISTS {quote_ident(trg.name)};")
    for trg_chg in schema.triggers_modified:
        lines.append(f"DROP TRIGGER IF EXISTS {quote_ident(trg_chg.name)};")

    for view in schema.views_dropped:
        lines.append(f"DROP VIEW IF EXISTS {quote_ident(view.name)};")
    for view_chg in schema.views_modified:
        lines.append(f"DROP VIEW IF EXISTS {quote_ident(view_chg.name)};")

    # 2. Drop removed or modified indexes
    for idx in schema.indexes_dropped:
        lines.append(f"DROP INDEX IF EXISTS {quote_ident(idx.name)};")
    for idx_chg in schema.indexes_modified:
        lines.append(f"DROP INDEX IF EXISTS {quote_ident(idx_chg.name)};")

    # 3. Create added tables
    for tbl in schema.tables_added:
        lines.append(f"{tbl.sql.rstrip(';')};")

    # 4. Alter modified tables
    for tbl_diff in schema.tables_modified:
        if _needs_table_rebuild(tbl_diff):
            tmp_name = f"__sqlitediff_old_{tbl_diff.name}"
            common_cols = [
                c.name
                for c in tbl_diff.new_table.columns
                if c.name in tbl_diff.old_table.column_map
            ]
            lines.append(
                f"ALTER TABLE {quote_ident(tbl_diff.name)} RENAME TO {quote_ident(tmp_name)};"
            )
            lines.append(f"{tbl_diff.new_table.sql.rstrip(';')};")
            if common_cols:
                col_list = ", ".join(quote_ident(c) for c in common_cols)
                lines.append(
                    f"INSERT INTO {quote_ident(tbl_diff.name)} ({col_list}) "
                    f"SELECT {col_list} FROM {quote_ident(tmp_name)};"
                )
            lines.append(f"DROP TABLE {quote_ident(tmp_name)};")
        else:
            for col in tbl_diff.columns_added:
                lines.append(
                    f"ALTER TABLE {quote_ident(tbl_diff.name)} "
                    f"ADD COLUMN {_column_definition(col)};"
                )
            for col in tbl_diff.columns_dropped:
                lines.append(
                    f"ALTER TABLE {quote_ident(tbl_diff.name)} "
                    f"DROP COLUMN {quote_ident(col.name)};"
                )

    # 5. Drop removed tables
    for tbl in schema.tables_dropped:
        lines.append(f"DROP TABLE IF EXISTS {quote_ident(tbl.name)};")

    # 6. Row-level data changes (if --data was enabled)
    if diff.data is not None:
        for tbl_data in diff.data.tables:
            tbl_q = quote_ident(tbl_data.table)
            for row in tbl_data.deletes:
                if tbl_data.use_rowid:
                    key = {"rowid": row["__rowid__"]}
                else:
                    key = {k: row[k] for k in tbl_data.key_columns}
                lines.append(f"DELETE FROM {tbl_q} WHERE {_where_clause(key, tbl_data.use_rowid)};")

            for upd in tbl_data.updates:
                set_parts = [
                    f"{quote_ident(col)} = {format_sql_literal(new_val)}"
                    for col, (_, new_val) in upd.changes.items()
                ]
                where = _where_clause(upd.key, tbl_data.use_rowid)
                lines.append(f"UPDATE {tbl_q} SET {', '.join(set_parts)} WHERE {where};")

            for row in tbl_data.inserts:
                cols = [quote_ident(c) for c in row.keys()]
                vals = [format_sql_literal(v) for v in row.values()]
                lines.append(
                    f"INSERT INTO {tbl_q} ({', '.join(cols)}) VALUES ({', '.join(vals)});"
                )

    # 7. Create added or modified indexes
    for idx in schema.indexes_added:
        lines.append(f"{idx.sql.rstrip(';')};")
    for idx_chg in schema.indexes_modified:
        lines.append(f"{idx_chg.new_sql.rstrip(';')};")

    # 8. Create added or modified views
    for view in schema.views_added:
        lines.append(f"{view.sql.rstrip(';')};")
    for view_chg in schema.views_modified:
        lines.append(f"{view_chg.new_sql.rstrip(';')};")

    # 9. Create added or modified triggers
    for trg in schema.triggers_added:
        lines.append(f"{trg.sql.rstrip(';')};")
    for trg_chg in schema.triggers_modified:
        lines.append(f"{trg_chg.new_sql.rstrip(';')};")

    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"
