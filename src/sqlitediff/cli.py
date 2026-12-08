"""Command-line interface for sqlitediff."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections.abc import Sequence

from sqlitediff import __version__
from sqlitediff.diff import diff_databases
from sqlitediff.formatters import format_human, format_json
from sqlitediff.mcp_server import serve_stdio
from sqlitediff.sqlgen import generate_sql


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sqlitediff",
        description="Compare two SQLite database files (schema and optional data) and generate SQL migrations.",
    )
    parser.add_argument("old", nargs="?", help="Path to the source (old) SQLite database file")
    parser.add_argument("new", nargs="?", help="Path to the target (new) SQLite database file")
    parser.add_argument(
        "--data",
        action="store_true",
        help="Include row-level data diff (inserts, updates, deletes)",
    )
    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument(
        "--sql",
        action="store_true",
        help="Output an executable SQL migration script wrapped in a transaction",
    )
    output_group.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output machine-readable JSON diff",
    )
    parser.add_argument(
        "--tables",
        metavar="T1,T2",
        help="Comma-separated list of table names to compare",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=1000,
        metavar="N",
        help="Maximum row changes to report per table with --data (0 for unlimited, default: 1000)",
    )
    color_group = parser.add_mutually_exclusive_group()
    color_group.add_argument(
        "--color",
        action="store_true",
        help="Force ANSI color output",
    )
    color_group.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color output",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run sqlitediff as a zero-dependency MCP stdio server",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color:
        return False
    if args.color:
        return True
    if os.environ.get("NO_COLOR") is not None:
        return False
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 2

    if args.mcp:
        return serve_stdio()

    if not args.old or not args.new:
        parser.print_usage(sys.stderr)
        print("sqlitediff: error: the following arguments are required: old, new", file=sys.stderr)
        return 2

    if args.limit < 0:
        print("sqlitediff: error: --limit must be >= 0", file=sys.stderr)
        return 2

    tables: list[str] | None = None
    if args.tables:
        tables = [t.strip() for t in args.tables.split(",") if t.strip()]
        if not tables:
            print("sqlitediff: error: --tables must specify at least one table name", file=sys.stderr)
            return 2

    try:
        diff = diff_databases(
            args.old,
            args.new,
            include_data=args.data,
            tables=tables,
            limit=args.limit,
        )
    except (FileNotFoundError, IsADirectoryError, sqlite3.DatabaseError, OSError) as exc:
        print(f"sqlitediff: error: {exc}", file=sys.stderr)
        return 2

    if args.sql:
        sys.stdout.write(generate_sql(diff))
    elif args.as_json:
        sys.stdout.write(format_json(diff))
    else:
        sys.stdout.write(format_human(diff, color=_use_color(args)))

    return 1 if diff.has_changes else 0
