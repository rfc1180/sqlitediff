# sqlitediff

Zero-dependency Python CLI to diff SQLite schemas and row-level data and generate executable SQL migrations.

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

- **Zero dependencies** — pure Python 3.10+ standard library (`sqlite3`).
- **Read-only by default** — opens both databases in SQLite URI `mode=ro` with `PRAGMA query_only = ON`, so source files are never modified.
- **Full schema diff** — detects added, dropped, and modified tables, columns (`type`, `NOT NULL`, `DEFAULT`, `PRIMARY KEY`), indexes, views, and triggers.
- **Row-level data diff (`--data`)** — reports inserts, updates, and deletes keyed by primary key (single or composite) or `rowid`, with `--tables` and `--limit`.
- **Executable SQL migrations (`--sql`)** — generates transaction-wrapped `CREATE TABLE`, `DROP TABLE`, `ALTER TABLE`, `CREATE INDEX`, `DROP INDEX`, and row-level `INSERT` / `UPDATE` / `DELETE` statements.
- **Machine-readable output (`--json`)** and **CI-friendly exit codes**.

## Install

```bash
pip install git+https://github.com/rfc1180/sqlitediff.git
```

Or run directly from a checkout:

```bash
PYTHONPATH=src python3 -m sqlitediff old.db new.db
```

## Usage

```bash
# Compare schemas (colorized human-readable diff)
sqlitediff old.db new.db

# Include row-level data changes
sqlitediff old.db new.db --data

# Generate an executable SQL migration script
sqlitediff old.db new.db --data --sql > migrate.sql

# Output structured JSON for scripts or CI
sqlitediff old.db new.db --data --json

# Limit comparison to specific tables and cap row diffs per table
sqlitediff old.db new.db --data --tables users,sessions --limit 100
```

## Flags

| Flag | Description |
| --- | --- |
| `--data` | Include row-level data diff (inserts, updates, deletes) |
| `--sql` | Output an executable SQL migration script wrapped in `BEGIN TRANSACTION; ... COMMIT;` |
| `--json` | Output machine-readable JSON diff |
| `--tables T1,T2` | Comma-separated list of table names to compare |
| `--limit N` | Max row changes per table with `--data` (`0` for unlimited, default: `1000`) |
| `--color` / `--no-color` | Force or disable ANSI color output (respects `NO_COLOR`) |
| `--mcp` | Run as a zero-dependency MCP stdio server (`sqlitediff_compare`, `sqlitediff_migration_sql`) |
| `--version` | Show version and exit |

## Use as an MCP Server (Cursor / Claude / Codex)

`sqlitediff` ships with a built-in zero-dependency MCP stdio server so AI coding agents can diff SQLite schemas/data and generate safe SQL migrations directly:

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
| `0` | Databases are identical (within the selected scope) |
| `1` | Differences found |
| `2` | Error (missing file, invalid SQLite database, or invalid arguments) |

## License

MIT
