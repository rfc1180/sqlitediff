"""Output renderers: human-readable diff, JSON, and executable SQL migrations."""

from __future__ import annotations

import json
from typing import Any

from sqlitediff.diff import ColumnInfo, DatabaseDiff, TableDiff, quote_ident

_ANSI = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}


def _paint(color: bool, style: str, text: str) -> str:
    return f"\033[{_ANSI[style]}m{text}\033[0m" if color else text


def _format_column_spec(col: ColumnInfo) -> str:
    parts: list[str] = []
    if col.type:
        parts.append(col.type)
    if col.pk > 0:
        parts.append("PRIMARY KEY")
    if col.notnull:
        parts.append("NOT NULL")
    if col.default is not None:
        parts.append(f"DEFAULT {col.default}")
    return " ".join(parts) if parts else "ANY"


def _format_value(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bytes):
        hex_str = val.hex()
        return f"X'{hex_str[:32] + '...' if len(hex_str) > 32 else hex_str}'"
    if isinstance(val, str) and len(val) > 60:
        return repr(val[:57] + "...")
    return repr(val)


def _format_row(row: dict[str, Any]) -> str:
    parts = [f"{k}={_format_value(v)}" for k, v in row.items() if k != "__rowid__"]
    if "__rowid__" in row:
        parts.insert(0, f"rowid={row['__rowid__']}")
    return " ".join(parts)


def _append_object_section(
    lines: list[str],
    title: str,
    added: list[Any],
    dropped: list[Any],
    modified: list[Any],
    *,
    color: bool,
    with_table: bool,
) -> None:
    if not (added or dropped or modified):
        return
    lines.extend(["", _paint(color, "cyan", f"{title}:")])
    for obj in added:
        suffix = f" ON {obj.table}" if with_table else ""
        lines.append(_paint(color, "green", f"  + {obj.name}{suffix}"))
    for obj in dropped:
        suffix = f" ON {obj.table}" if with_table else ""
        lines.append(_paint(color, "red", f"  - {obj.name}{suffix}"))
    for chg in modified:
        suffix = f" ON {chg.table}" if (with_table and chg.table) else ""
        lines.append(_paint(color, "yellow", f"  ~ {chg.name}{suffix} (definition changed)"))


def format_human(diff: DatabaseDiff, *, color: bool = False) -> str:
    """Format a DatabaseDiff as a scannable human-readable (optionally colorized) report."""
    if not diff.has_changes:
        return _paint(color, "dim", "No differences found.") + "\n"

    lines: list[str] = [_paint(color, "bold", f"Diff: {diff.old_path} -> {diff.new_path}")]
    schema = diff.schema

    if schema.tables_added or schema.tables_dropped or schema.tables_modified:
        lines.extend(["", _paint(color, "cyan", "Tables:")])
        for tbl in schema.tables_added:
            cols = ", ".join(f"{c.name} {_format_column_spec(c)}" for c in tbl.columns)
            lines.append(_paint(color, "green", f"  + {tbl.name} ({cols})"))
        for tbl in schema.tables_dropped:
            lines.append(_paint(color, "red", f"  - {tbl.name}"))
        for tbl_diff in schema.tables_modified:
            lines.append(_paint(color, "yellow", f"  ~ {tbl_diff.name}"))
            for col in tbl_diff.columns_added:
                lines.append(_paint(color, "green", f"      + {col.name} {_format_column_spec(col)}"))
            for col in tbl_diff.columns_dropped:
                lines.append(_paint(color, "red", f"      - {col.name}"))
            for chg in tbl_diff.columns_modified:
                desc = f"{chg.name}: {_format_column_spec(chg.old)} -> {_format_column_spec(chg.new)}"
                lines.append(_paint(color, "yellow", f"      ~ {desc}"))

    _append_object_section(
        lines, "Indexes", schema.indexes_added, schema.indexes_dropped, schema.indexes_modified,
        color=color, with_table=True,
    )
    _append_object_section(
        lines, "Views", schema.views_added, schema.views_dropped, schema.views_modified,
        color=color, with_table=False,
    )
    _append_object_section(
        lines, "Triggers", schema.triggers_added, schema.triggers_dropped, schema.triggers_modified,
        color=color, with_table=True,
    )

    if diff.data is not None and diff.data.has_changes:
        lines.extend(["", _paint(color, "cyan", "Data:")])
        for tbl_data in diff.data.tables:
            summary = f"+{len(tbl_data.inserts)} / ~{len(tbl_data.updates)} / -{len(tbl_data.deletes)}"
            lines.append(_paint(color, "yellow", f"  ~ {tbl_data.table} ({summary})"))
            for row in tbl_data.inserts:
                lines.append(_paint(color, "green", f"      + {_format_row(row)}"))
            for upd in tbl_data.updates:
                key_str = " ".join(f"{k}={_format_value(v)}" for k, v in upd.key.items())
                chg_str = ", ".join(
                    f"{col}: {_format_value(o)} -> {_format_value(n)}"
                    for col, (o, n) in upd.changes.items()
                )
                lines.append(_paint(color, "yellow", f"      ~ {key_str}: {chg_str}"))
            for row in tbl_data.deletes:
                lines.append(_paint(color, "red", f"      - {_format_row(row)}"))
            if tbl_data.truncated:
                shown = len(tbl_data.inserts) + len(tbl_data.updates) + len(tbl_data.deletes)
                lines.append(
                    _paint(color, "dim", f"      ... truncated (showing {shown} of {tbl_data.total_changes} changes)")
                )

    return "\n".join(lines) + "\n"


def format_summary(diff: DatabaseDiff, *, color: bool = False) -> str:
    """Format a compact one-screen summary of schema and row drift counts."""
    if not diff.has_changes:
        return _paint(color, "dim", "No differences found.") + "\n"

    lines: list[str] = [_paint(color, "bold", f"Summary: {diff.old_path} -> {diff.new_path}")]
    s = diff.schema

    def _counts(added: int, modified: int, dropped: int) -> str:
        return " / ".join(
            (
                _paint(color, "green", f"+{added}"),
                _paint(color, "yellow", f"~{modified}"),
                _paint(color, "red", f"-{dropped}"),
            )
        )

    schema_rows = [
        ("Tables", len(s.tables_added), len(s.tables_modified), len(s.tables_dropped)),
        (
            "Columns",
            sum(len(t.columns_added) for t in s.tables_modified),
            sum(len(t.columns_modified) for t in s.tables_modified),
            sum(len(t.columns_dropped) for t in s.tables_modified),
        ),
        ("Indexes", len(s.indexes_added), len(s.indexes_modified), len(s.indexes_dropped)),
        ("Views", len(s.views_added), len(s.views_modified), len(s.views_dropped)),
        ("Triggers", len(s.triggers_added), len(s.triggers_modified), len(s.triggers_dropped)),
    ]
    for label, added, modified, dropped in schema_rows:
        if added or modified or dropped:
            padded = f"{label}:".ljust(10)
            lines.append(f"  {_paint(color, 'cyan', padded)} {_counts(added, modified, dropped)}")

    if diff.data is not None and diff.data.has_changes:
        tables = diff.data.tables
        total_ins = sum(len(t.inserts) for t in tables)
        total_upd = sum(len(t.updates) for t in tables)
        total_del = sum(len(t.deletes) for t in tables)
        total_changes = sum(t.total_changes for t in tables)
        suffix = f" ({total_changes} total, truncated)" if any(t.truncated for t in tables) else ""
        tbl_word = "table" if len(tables) == 1 else "tables"
        lines.append(
            f"  {_paint(color, 'cyan', 'Data:     ')} "
            f"{len(tables)} {tbl_word} ({_counts(total_ins, total_upd, total_del)}){suffix}"
        )
        for tbl_data in tables:
            trunc = f" ({tbl_data.total_changes} total, truncated)" if tbl_data.truncated else ""
            lines.append(
                f"    {tbl_data.table}: "
                f"{_counts(len(tbl_data.inserts), len(tbl_data.updates), len(tbl_data.deletes))}{trunc}"
            )

    return "\n".join(lines) + "\n"


def format_json(diff: DatabaseDiff) -> str:
    """Format a DatabaseDiff as pretty-printed JSON."""
    return json.dumps(diff.to_dict(), indent=2, ensure_ascii=False) + "\n"


# --- SQL Migration Generator ---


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
    return bool(
        tbl_diff.columns_modified
        or any(c.pk > 0 or (c.notnull and c.default is None) for c in tbl_diff.columns_added)
        or any(c.pk > 0 for c in tbl_diff.columns_dropped)
    )


def _where_clause(key: dict[str, Any], use_rowid: bool) -> str:
    parts = []
    for col, val in key.items():
        expr = "rowid" if (use_rowid and col == "rowid") else quote_ident(col)
        parts.append(f"{expr} IS NULL" if val is None else f"{expr} = {format_sql_literal(val)}")
    return " AND ".join(parts)


def generate_sql(diff: DatabaseDiff) -> str:
    """Generate an executable SQLite migration script wrapped in a transaction."""
    if not diff.has_changes:
        return "-- No differences found.\n"

    lines: list[str] = ["BEGIN TRANSACTION;"]
    s = diff.schema

    # 1. Drop removed or modified triggers, views, and indexes
    for kind, items in (
        ("TRIGGER", [*s.triggers_dropped, *s.triggers_modified]),
        ("VIEW", [*s.views_dropped, *s.views_modified]),
        ("INDEX", [*s.indexes_dropped, *s.indexes_modified]),
    ):
        for item in items:
            lines.append(f"DROP {kind} IF EXISTS {quote_ident(item.name)};")

    # 2. Create added tables
    for tbl in s.tables_added:
        lines.append(f"{tbl.sql.rstrip(';')};")

    # 3. Alter or rebuild modified tables
    for tbl_diff in s.tables_modified:
        tbl_q = quote_ident(tbl_diff.name)
        if _needs_table_rebuild(tbl_diff):
            tmp_q = quote_ident(f"__sqlitediff_old_{tbl_diff.name}")
            common = [c.name for c in tbl_diff.new_table.columns if c.name in tbl_diff.old_table.column_map]
            lines.append(f"ALTER TABLE {tbl_q} RENAME TO {tmp_q};")
            lines.append(f"{tbl_diff.new_table.sql.rstrip(';')};")
            if common:
                col_list = ", ".join(quote_ident(c) for c in common)
                lines.append(f"INSERT INTO {tbl_q} ({col_list}) SELECT {col_list} FROM {tmp_q};")
            lines.append(f"DROP TABLE {tmp_q};")
        else:
            for col in tbl_diff.columns_added:
                lines.append(f"ALTER TABLE {tbl_q} ADD COLUMN {_column_definition(col)};")
            for col in tbl_diff.columns_dropped:
                lines.append(f"ALTER TABLE {tbl_q} DROP COLUMN {quote_ident(col.name)};")

    # 4. Drop removed tables
    for tbl in s.tables_dropped:
        lines.append(f"DROP TABLE IF EXISTS {quote_ident(tbl.name)};")

    # 5. Row-level data changes (when --data is enabled)
    if diff.data is not None:
        for tbl_data in diff.data.tables:
            tbl_q = quote_ident(tbl_data.table)
            for row in tbl_data.deletes:
                key = {"rowid": row["__rowid__"]} if tbl_data.use_rowid else {k: row[k] for k in tbl_data.key_columns}
                lines.append(f"DELETE FROM {tbl_q} WHERE {_where_clause(key, tbl_data.use_rowid)};")
            for upd in tbl_data.updates:
                set_sql = ", ".join(
                    f"{quote_ident(col)} = {format_sql_literal(new_val)}"
                    for col, (_, new_val) in upd.changes.items()
                )
                lines.append(f"UPDATE {tbl_q} SET {set_sql} WHERE {_where_clause(upd.key, tbl_data.use_rowid)};")
            for row in tbl_data.inserts:
                cols = ", ".join(quote_ident(c) for c in row)
                vals = ", ".join(format_sql_literal(v) for v in row.values())
                lines.append(f"INSERT INTO {tbl_q} ({cols}) VALUES ({vals});")

    # 6. Recreate added or modified indexes, views, and triggers
    for sql_stmt in (
        *(i.sql for i in s.indexes_added),
        *(i.new_sql for i in s.indexes_modified),
        *(v.sql for v in s.views_added),
        *(v.new_sql for v in s.views_modified),
        *(t.sql for t in s.triggers_added),
        *(t.new_sql for t in s.triggers_modified),
    ):
        lines.append(f"{sql_stmt.rstrip(';')};")

    lines.append("COMMIT;")
    return "\n".join(lines) + "\n"
