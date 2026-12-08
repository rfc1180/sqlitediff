"""Human-readable (colorized) and JSON formatters for DatabaseDiff."""

from __future__ import annotations

import json
from typing import Any

from sqlitediff.diff import ColumnChange, DatabaseDiff
from sqlitediff.schema import ColumnInfo

_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_RED = "\033[31m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_CYAN = "\033[36m"


class _Palette:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        if not self.enabled:
            return text
        return f"{code}{text}{_RESET}"

    def bold(self, text: str) -> str:
        return self._wrap(_BOLD, text)

    def dim(self, text: str) -> str:
        return self._wrap(_DIM, text)

    def green(self, text: str) -> str:
        return self._wrap(_GREEN, text)

    def red(self, text: str) -> str:
        return self._wrap(_RED, text)

    def yellow(self, text: str) -> str:
        return self._wrap(_YELLOW, text)

    def cyan(self, text: str) -> str:
        return self._wrap(_CYAN, text)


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


def _format_column_change(chg: ColumnChange) -> str:
    old_spec = _format_column_spec(chg.old)
    new_spec = _format_column_spec(chg.new)
    return f"{chg.name}: {old_spec} -> {new_spec}"


def _format_value(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bytes):
        hex_str = val.hex()
        if len(hex_str) > 32:
            hex_str = hex_str[:32] + "..."
        return f"X'{hex_str}'"
    if isinstance(val, str):
        if len(val) > 60:
            return repr(val[:57] + "...")
        return repr(val)
    return repr(val)


def _format_row(row: dict[str, Any]) -> str:
    parts = [f"{k}={_format_value(v)}" for k, v in row.items() if k != "__rowid__"]
    if "__rowid__" in row:
        parts.insert(0, f"rowid={row['__rowid__']}")
    return " ".join(parts)


def format_human(diff: DatabaseDiff, *, color: bool = False) -> str:
    """Format a DatabaseDiff as a human-readable colorized report."""
    p = _Palette(color)

    if not diff.has_changes:
        return p.dim("No differences found.") + "\n"

    lines: list[str] = []
    lines.append(p.bold(f"Diff: {diff.old_path} -> {diff.new_path}"))

    schema = diff.schema

    # Tables
    if schema.tables_added or schema.tables_dropped or schema.tables_modified:
        lines.append("")
        lines.append(p.cyan("Tables:"))
        for tbl in schema.tables_added:
            col_summary = ", ".join(f"{c.name} {_format_column_spec(c)}" for c in tbl.columns)
            lines.append(p.green(f"  + {tbl.name} ({col_summary})"))
        for tbl in schema.tables_dropped:
            lines.append(p.red(f"  - {tbl.name}"))
        for tbl_diff in schema.tables_modified:
            lines.append(p.yellow(f"  ~ {tbl_diff.name}"))
            for col in tbl_diff.columns_added:
                lines.append(p.green(f"      + {col.name} {_format_column_spec(col)}"))
            for col in tbl_diff.columns_dropped:
                lines.append(p.red(f"      - {col.name}"))
            for col_chg in tbl_diff.columns_modified:
                lines.append(p.yellow(f"      ~ {_format_column_change(col_chg)}"))

    # Indexes
    if schema.indexes_added or schema.indexes_dropped or schema.indexes_modified:
        lines.append("")
        lines.append(p.cyan("Indexes:"))
        for idx in schema.indexes_added:
            lines.append(p.green(f"  + {idx.name} ON {idx.table}"))
        for idx in schema.indexes_dropped:
            lines.append(p.red(f"  - {idx.name} ON {idx.table}"))
        for idx_chg in schema.indexes_modified:
            target = f" ON {idx_chg.table}" if idx_chg.table else ""
            lines.append(p.yellow(f"  ~ {idx_chg.name}{target} (definition changed)"))

    # Views
    if schema.views_added or schema.views_dropped or schema.views_modified:
        lines.append("")
        lines.append(p.cyan("Views:"))
        for view in schema.views_added:
            lines.append(p.green(f"  + {view.name}"))
        for view in schema.views_dropped:
            lines.append(p.red(f"  - {view.name}"))
        for view_chg in schema.views_modified:
            lines.append(p.yellow(f"  ~ {view_chg.name} (definition changed)"))

    # Triggers
    if schema.triggers_added or schema.triggers_dropped or schema.triggers_modified:
        lines.append("")
        lines.append(p.cyan("Triggers:"))
        for trg in schema.triggers_added:
            lines.append(p.green(f"  + {trg.name} ON {trg.table}"))
        for trg in schema.triggers_dropped:
            lines.append(p.red(f"  - {trg.name} ON {trg.table}"))
        for trg_chg in schema.triggers_modified:
            target = f" ON {trg_chg.table}" if trg_chg.table else ""
            lines.append(p.yellow(f"  ~ {trg_chg.name}{target} (definition changed)"))

    # Data
    if diff.data is not None and diff.data.has_changes:
        lines.append("")
        lines.append(p.cyan("Data:"))
        for tbl_data in diff.data.tables:
            summary = (
                f"+{len(tbl_data.inserts)} / ~{len(tbl_data.updates)} / -{len(tbl_data.deletes)}"
            )
            lines.append(p.yellow(f"  ~ {tbl_data.table} ({summary})"))
            for row in tbl_data.inserts:
                lines.append(p.green(f"      + {_format_row(row)}"))
            for upd in tbl_data.updates:
                key_str = " ".join(f"{k}={_format_value(v)}" for k, v in upd.key.items())
                chg_str = ", ".join(
                    f"{col}: {_format_value(old_v)} -> {_format_value(new_v)}"
                    for col, (old_v, new_v) in upd.changes.items()
                )
                lines.append(p.yellow(f"      ~ {key_str}: {chg_str}"))
            for row in tbl_data.deletes:
                lines.append(p.red(f"      - {_format_row(row)}"))
            if tbl_data.truncated:
                shown = len(tbl_data.inserts) + len(tbl_data.updates) + len(tbl_data.deletes)
                lines.append(
                    p.dim(f"      ... truncated (showing {shown} of {tbl_data.total_changes} changes)")
                )

    return "\n".join(lines) + "\n"


def format_json(diff: DatabaseDiff) -> str:
    """Format a DatabaseDiff as pretty-printed JSON."""
    return json.dumps(diff.to_dict(), indent=2, ensure_ascii=False) + "\n"
