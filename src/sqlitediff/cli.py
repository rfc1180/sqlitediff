"""Command-line interface and zero-dependency MCP stdio server for sqlitediff."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Sequence
from typing import Any, TextIO

from sqlitediff import __version__
from sqlitediff.diff import diff_databases
from sqlitediff.render import format_human, format_json, format_summary, generate_sql

PROTOCOL_VERSION = "2024-11-05"

_MCP_TOOL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "old": {"type": "string", "description": "Path to the source (old) SQLite database file."},
        "new": {"type": "string", "description": "Path to the target (new) SQLite database file."},
        "include_data": {
            "type": "boolean",
            "default": False,
            "description": "Include row-level inserts, updates, and deletes.",
        },
        "tables": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional list of table names to compare.",
        },
        "exclude_tables": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional list of table names to exclude from comparison.",
        },
        "limit": {
            "type": "integer",
            "default": 1000,
            "description": "Max row changes per table when include_data is true (0 = unlimited).",
        },
    },
    "required": ["old", "new"],
    "additionalProperties": False,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "sqlitediff_compare",
        "description": "Compare two SQLite databases (schema and optional data) and return a JSON diff.",
        "inputSchema": _MCP_TOOL_SCHEMA,
    },
    {
        "name": "sqlitediff_migration_sql",
        "description": "Generate a transaction-wrapped SQL migration script from old.db to new.db.",
        "inputSchema": _MCP_TOOL_SCHEMA,
    },
]


def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if not isinstance(method, str):
        return _rpc_error(req_id, -32600, "Invalid Request: missing method")
    if req_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        return _rpc_result(
            req_id,
            {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "sqlitediff", "version": __version__},
            },
        )
    if method == "ping":
        return _rpc_result(req_id, {})
    if method == "tools/list":
        return _rpc_result(req_id, {"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _rpc_error(req_id, -32602, "Invalid params: arguments must be an object")
        if name not in ("sqlitediff_compare", "sqlitediff_migration_sql"):
            return _rpc_error(req_id, -32602, f"Unknown tool: {name}")
        try:
            tables = [str(t) for t in arguments["tables"]] if arguments.get("tables") else None
            exclude_tables = (
                [str(t) for t in arguments["exclude_tables"]] if arguments.get("exclude_tables") else None
            )
            diff = diff_databases(
                str(arguments["old"]),
                str(arguments["new"]),
                include_data=bool(arguments.get("include_data", False)),
                tables=tables,
                exclude_tables=exclude_tables,
                limit=max(0, int(arguments.get("limit", 1000))),
            )
            text = format_json(diff).strip() if name == "sqlitediff_compare" else generate_sql(diff)
            is_error = False
        except Exception as exc:
            text, is_error = json.dumps({"error": str(exc)}), True
        return _rpc_result(req_id, {"content": [{"type": "text", "text": text}], "isError": is_error})

    if req_id is None:
        return None
    return _rpc_error(req_id, -32601, f"Method not found: {method}")


def serve_stdio(in_stream: TextIO | None = None, out_stream: TextIO | None = None) -> int:
    inp = in_stream or sys.stdin
    out = out_stream or sys.stdout

    for raw_line in inp:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = _rpc_error(None, -32700, f"Parse error: {exc.msg}")
        else:
            resp = handle_request(req) if isinstance(req, dict) else _rpc_error(None, -32600, "Invalid Request")
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sqlitediff",
        description="Diff two SQLite databases (schema and optional data) or generate SQL migrations.",
    )
    parser.add_argument("old", nargs="?", help="Source (old) SQLite database path")
    parser.add_argument("new", nargs="?", help="Target (new) SQLite database path")
    parser.add_argument("--data", action="store_true", help="Include row-level data diff")
    fmt = parser.add_mutually_exclusive_group()
    fmt.add_argument("--sql", action="store_true", help="Output executable SQL migration script")
    fmt.add_argument("--json", action="store_true", dest="as_json", help="Output structured JSON diff")
    fmt.add_argument("--summary", action="store_true", help="Output compact drift summary counts")
    parser.add_argument("--tables", metavar="T1,T2", help="Comma-separated table names to compare")
    parser.add_argument("--exclude-tables", metavar="T1,T2", help="Comma-separated table names to skip")
    parser.add_argument(
        "--limit",
        type=int,
        default=1000,
        metavar="N",
        help="Max row changes per table with --data (0 = unlimited, default: 1000)",
    )
    color = parser.add_mutually_exclusive_group()
    color.add_argument("--color", action="store_true", help="Force ANSI colors")
    color.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    parser.add_argument("--mcp", action="store_true", help="Run as a zero-dependency MCP stdio server")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color:
        return False
    if args.color:
        return True
    if os.environ.get("NO_COLOR"):
        return False
    return bool(hasattr(sys.stdout, "isatty") and sys.stdout.isatty())


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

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
    if args.tables is not None:
        tables = [t.strip() for t in args.tables.split(",") if t.strip()]
        if not tables:
            print("sqlitediff: error: --tables must specify at least one table name", file=sys.stderr)
            return 2

    exclude_tables: list[str] | None = None
    if args.exclude_tables is not None:
        exclude_tables = [t.strip() for t in args.exclude_tables.split(",") if t.strip()]
        if not exclude_tables:
            print("sqlitediff: error: --exclude-tables must specify at least one table name", file=sys.stderr)
            return 2

    try:
        diff = diff_databases(
            args.old,
            args.new,
            include_data=args.data,
            tables=tables,
            exclude_tables=exclude_tables,
            limit=args.limit,
        )
    except (FileNotFoundError, IsADirectoryError, sqlite3.DatabaseError, OSError) as exc:
        print(f"sqlitediff: error: {exc}", file=sys.stderr)
        return 2

    if args.sql:
        sys.stdout.write(generate_sql(diff))
    elif args.as_json:
        sys.stdout.write(format_json(diff))
    elif args.summary:
        sys.stdout.write(format_summary(diff, color=_use_color(args)))
    else:
        sys.stdout.write(format_human(diff, color=_use_color(args)))

    return 1 if diff.has_changes else 0
