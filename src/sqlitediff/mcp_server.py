"""Zero-dependency Model Context Protocol (MCP) stdio server for sqlitediff."""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from sqlitediff import __version__
from sqlitediff.diff import diff_databases
from sqlitediff.formatters import format_json
from sqlitediff.sqlgen import generate_sql

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "sqlitediff_compare",
        "description": (
            "Compare two SQLite database files (schema and optional row-level data) "
            "and return a structured JSON diff."
        ),
        "inputSchema": {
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
                "limit": {
                    "type": "integer",
                    "default": 1000,
                    "description": "Max row changes per table when include_data is true (0 = unlimited).",
                },
            },
            "required": ["old", "new"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sqlitediff_migration_sql",
        "description": (
            "Generate an executable SQL migration script wrapped in a transaction "
            "to transform the old SQLite database into the new one."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "old": {"type": "string", "description": "Path to the source (old) SQLite database file."},
                "new": {"type": "string", "description": "Path to the target (new) SQLite database file."},
                "include_data": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include INSERT/UPDATE/DELETE statements for row changes.",
                },
                "tables": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of table names to include.",
                },
                "limit": {
                    "type": "integer",
                    "default": 1000,
                    "description": "Max row changes per table when include_data is true.",
                },
            },
            "required": ["old", "new"],
            "additionalProperties": False,
        },
    },
]


def _run_diff(arguments: dict[str, Any]):
    old = str(arguments["old"])
    new = str(arguments["new"])
    include_data = bool(arguments.get("include_data", False))
    tables = [str(t) for t in arguments["tables"]] if arguments.get("tables") else None
    limit = max(0, int(arguments.get("limit", 1000)))
    return diff_databases(old, new, include_data=include_data, tables=tables, limit=limit)


def handle_request(request: dict[str, Any]) -> dict[str, Any] | None:
    req_id = request.get("id")
    method = request.get("method")
    params = request.get("params") or {}

    if not isinstance(method, str):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: missing method"},
        }

    if req_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        client_version = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_version,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "sqlitediff", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: arguments must be an object"},
            }
        try:
            if name == "sqlitediff_compare":
                diff = _run_diff(arguments)
                text, is_error = format_json(diff).strip(), False
            elif name == "sqlitediff_migration_sql":
                diff = _run_diff(arguments)
                text, is_error = generate_sql(diff), False
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {name}"},
                }
        except Exception as exc:
            text, is_error = json.dumps({"error": str(exc)}), True

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "isError": is_error,
            },
        }

    if req_id is None:
        return None

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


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
            resp: dict[str, Any] | None = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc.msg}"},
            }
        else:
            if not isinstance(req, dict):
                resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                }
            else:
                resp = handle_request(req)

        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()

    return 0
