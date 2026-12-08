# sqlitediff

[![CI](https://github.com/rfc1180/sqlitediff/actions/workflows/ci.yml/badge.svg)](https://github.com/rfc1180/sqlitediff/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Zero-dependency Python CLI & MCP server to diff SQLite schemas and row-level data and generate executable SQL migrations.

```text
$ sqlitediff old.db new.db --data
Diff: old.db -> new.db

Tables:
  + sessions (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, token TEXT NOT NULL)
  - legacy_logs
  ~ users
      + role TEXT NOT NULL DEFAULT 'member'
      - bio
      ~ email: TEXT -> TEXT NOT NULL

Indexes:
  + idx_sessions_token ON sessions
  ~ idx_users_email ON users (definition changed)

Data:
  ~ users (+1 / ~1 / -1)
      + id=4 name='Carol' email='carol@example.com' role='editor'
      ~ id=1: email: 'alice@old.example' -> 'alice@new.example', role: NULL -> 'admin'
      - id=2 name='Bob' email='bob@example.com'
```

## Features

- **Zero dependencies** — pure Python 3.10+ stdlib (`sqlite3`).
- **Strictly read-only** — opens databases with SQLite URI `mode=ro` and `PRAGMA query_only = ON`.
- **Full schema diff** — tables, columns (`type`, `NOT NULL`, `DEFAULT`, `PRIMARY KEY`), indexes, views, and triggers.
- **Row-level data diff (`--data`)** — inserts, updates, and deletes keyed by single/composite PK or `rowid`, with `--tables`, `--exclude-tables`, and `--limit`.
- **Executable SQL migrations (`--sql`)** — transaction-wrapped `CREATE`/`DROP`/`ALTER` (including table rebuilds) and `INSERT`/`UPDATE`/`DELETE`.
- **Automation-ready** — compact `--summary` counts for CI/PR logs, structured `--json`, CI exit codes (`0`/`1`/`2`), `NO_COLOR` support, and built-in MCP stdio server (`--mcp`).

## Install

```bash
# Try instantly without installing (requires uv)
uvx --from git+https://github.com/rfc1180/sqlitediff.git sqlitediff --help

# Or install permanently
pip install git+https://github.com/rfc1180/sqlitediff.git
```

Or run from a checkout:

```bash
PYTHONPATH=src python3 -m sqlitediff old.db new.db
```

## Usage

```bash
sqlitediff old.db new.db                                       # Schema diff
sqlitediff old.db new.db --data                                # Schema + row-level data diff
sqlitediff old.db new.db --data --summary                      # Compact drift counts for CI/PRs
sqlitediff old.db new.db --data --sql > migrate.sql            # Executable SQL migration
sqlitediff old.db new.db --data --json                         # Machine-readable JSON
sqlitediff old.db new.db --data --tables users --limit 50      # Filtered & bounded
sqlitediff old.db new.db --data --exclude-tables sessions,logs # Skip noisy tables
```

Try the self-contained schema migration demo:

```bash
./examples/demo.sh
```

## Flags

| Flag | Description |
| --- | --- |
| `--data` | Include row-level data diff (inserts, updates, deletes) |
| `--sql` | Output transaction-wrapped SQL migration (`BEGIN TRANSACTION; ... COMMIT;`) |
| `--json` | Output structured JSON diff |
| `--summary` | Output compact one-screen table/schema/row drift counts |
| `--tables T1,T2` | Comma-separated list of tables to compare |
| `--exclude-tables T1,T2` | Comma-separated list of tables to skip (e.g. `sessions,audit_log`) |
| `--limit N` | Max row changes per table with `--data` (`0` = unlimited, default: `1000`) |
| `--color` / `--no-color` | Force or disable ANSI colors (respects `NO_COLOR`) |
| `--mcp` | Run as a zero-dependency MCP stdio server |
| `--version` | Show version and exit |

## MCP Server (Cursor / Claude / Codex)

Expose `sqlitediff_compare` and `sqlitediff_migration_sql` over stdio with zero dependencies:

```json
{
  "mcpServers": {
    "sqlitediff": {
      "command": "sqlitediff",
      "args": ["--mcp"]
    }
  }
}
```

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Databases are identical |
| `1` | Differences found |
| `2` | Error (missing/invalid file or invalid arguments) |

## Related

- [envguard](https://github.com/rfc1180/envguard) — `.env` validator, secret-leak catcher & template generator
- [tokencut](https://github.com/rfc1180/tokencut) — codebase LLM token-weight & context budget profiler

## License

MIT
