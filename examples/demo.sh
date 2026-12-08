#!/usr/bin/env bash
# Runnable end-to-end demo of sqlitediff: schema/data diff, --summary, --exclude-tables,
# and applying a generated SQL migration to verify zero remaining drift.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
TMPDIR_DEMO="$(mktemp -d)"
trap 'rm -rf "$TMPDIR_DEMO"' EXIT

OLD_DB="$TMPDIR_DEMO/v1.db"
NEW_DB="$TMPDIR_DEMO/v2.db"
MIGRATED_DB="$TMPDIR_DEMO/migrated.db"
MIGRATION_SQL="$TMPDIR_DEMO/migrate.sql"

"$PYTHON" - "$OLD_DB" "$NEW_DB" <<'PY'
import sqlite3
import sys

old_db, new_db = sys.argv[1], sys.argv[2]

with sqlite3.connect(old_db) as conn:
    conn.executescript(
        """
        CREATE TABLE legacy_logs (id INTEGER PRIMARY KEY, note TEXT);
        CREATE TABLE sessions (id INTEGER PRIMARY KEY, token TEXT NOT NULL);
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT,
            bio TEXT
        );
        CREATE INDEX idx_users_email ON users(email);
        CREATE VIEW v_users AS SELECT id, name FROM users;

        INSERT INTO sessions VALUES (1, 'tok-v1');
        INSERT INTO users VALUES
            (1, 'Alice', 'alice@old.example', 'Founder'),
            (2, 'Bob', 'bob@example.com', 'Ops');
        """
    )

with sqlite3.connect(new_db) as conn:
    conn.executescript(
        """
        CREATE TABLE sessions (id INTEGER PRIMARY KEY, token TEXT NOT NULL, expires_at INTEGER);
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT,
            role TEXT NOT NULL DEFAULT 'member'
        );
        CREATE UNIQUE INDEX idx_users_email ON users(email);
        CREATE VIEW v_users AS SELECT id, name, role FROM users;

        INSERT INTO sessions VALUES (1, 'tok-v2', 1735689600);
        INSERT INTO users VALUES
            (1, 'Alice', 'alice@new.example', 'admin'),
            (3, 'Carol', 'carol@example.com', 'editor');
        """
    )
PY

run_diff() {
    local rc=0
    PYTHONPATH="$REPO_ROOT/src" "$PYTHON" -m sqlitediff "$@" || rc=$?
    if [[ "$rc" -ne 0 && "$rc" -ne 1 ]]; then
        echo "sqlitediff failed with unexpected exit code $rc" >&2
        exit "$rc"
    fi
}

echo "=== 1. Compact summary (--data --summary) ==="
run_diff "$OLD_DB" "$NEW_DB" --data --summary --no-color

echo
echo "=== 2. Human diff excluding noisy tables (--data --exclude-tables sessions) ==="
run_diff "$OLD_DB" "$NEW_DB" --data --exclude-tables sessions --no-color

echo
echo "=== 3. Generate & apply SQL migration (--data --sql) ==="
run_diff "$OLD_DB" "$NEW_DB" --data --sql > "$MIGRATION_SQL"
cat "$MIGRATION_SQL"

cp "$OLD_DB" "$MIGRATED_DB"
"$PYTHON" - "$MIGRATED_DB" "$MIGRATION_SQL" <<'PY'
import pathlib, sqlite3, sys

db_path, sql_path = sys.argv[1], sys.argv[2]
with sqlite3.connect(db_path) as conn:
    conn.executescript(pathlib.Path(sql_path).read_text(encoding="utf-8"))
PY

echo
echo "=== 4. Verify zero drift after applying migration ==="
PYTHONPATH="$REPO_ROOT/src" "$PYTHON" -m sqlitediff "$MIGRATED_DB" "$NEW_DB" --data --no-color
