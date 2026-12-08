"""Round-trip tests for SQL migration generation (--sql)."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlitediff import diff_databases, generate_sql


def _create_db(path: Path, statements: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(statements)
        conn.commit()
    finally:
        conn.close()


def _apply_sql(db_path: Path, sql: str) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(sql)
    finally:
        conn.close()


class TestSqlMigrationRoundTrip(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_schema_migration_round_trip(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        migrated_db = self.root / "migrated.db"

        _create_db(
            old_db,
            """
            CREATE TABLE legacy (id INTEGER PRIMARY KEY);
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                bio TEXT
            );
            CREATE INDEX idx_legacy ON legacy(id);
            CREATE INDEX idx_users_name ON users(name);
            CREATE VIEW v_users AS SELECT id FROM users;
            CREATE TRIGGER trg_old AFTER INSERT ON users BEGIN SELECT 1; END;
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE sessions (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                token TEXT NOT NULL
            );
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'member'
            );
            CREATE UNIQUE INDEX idx_users_name ON users(name);
            CREATE INDEX idx_sessions_token ON sessions(token);
            CREATE VIEW v_users AS SELECT id, name, role FROM users;
            CREATE TRIGGER trg_new AFTER UPDATE ON users BEGIN SELECT 1; END;
            """,
        )

        diff = diff_databases(str(old_db), str(new_db))
        sql = generate_sql(diff)

        self.assertIn("BEGIN TRANSACTION;", sql)
        self.assertIn("COMMIT;", sql)
        self.assertIn('ALTER TABLE "users" ADD COLUMN "role" TEXT NOT NULL DEFAULT \'member\';', sql)
        self.assertIn('DROP TABLE IF EXISTS "legacy";', sql)
        self.assertIn("CREATE TABLE sessions", sql)

        shutil.copy2(old_db, migrated_db)
        _apply_sql(migrated_db, sql)

        after = diff_databases(str(migrated_db), str(new_db))
        self.assertFalse(after.has_changes, f"Expected identical schema after migration, got: {after.to_dict()}")

    def test_schema_and_data_migration_round_trip(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        migrated_db = self.root / "migrated.db"

        _create_db(
            old_db,
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT,
                avatar BLOB
            );
            INSERT INTO users VALUES (1, 'Alice', 'alice@old.example', X'0102');
            INSERT INTO users VALUES (2, 'Bob', 'bob@example.com', NULL);
            INSERT INTO users VALUES (3, 'O''Brien', 'obrien@example.com', X'AABB');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT,
                avatar BLOB,
                role TEXT DEFAULT 'member'
            );
            INSERT INTO users VALUES (1, 'Alice', 'alice@new.example', X'0304', 'admin');
            INSERT INTO users VALUES (3, 'O''Brien', 'obrien@example.com', X'AABB', 'member');
            INSERT INTO users VALUES (4, 'Carol', NULL, NULL, 'editor');

            CREATE TABLE tags (id INTEGER PRIMARY KEY, label TEXT NOT NULL);
            INSERT INTO tags VALUES (1, 'alpha');
            INSERT INTO tags VALUES (2, 'beta');
            """,
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True, limit=0)
        sql = generate_sql(diff)

        shutil.copy2(old_db, migrated_db)
        _apply_sql(migrated_db, sql)

        after = diff_databases(str(migrated_db), str(new_db), include_data=True, limit=0)
        self.assertFalse(after.has_changes, f"Expected identical DB after migration, got: {after.to_dict()}")

    def test_column_type_modification_rebuild_round_trip(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        migrated_db = self.root / "migrated.db"

        _create_db(
            old_db,
            """
            CREATE TABLE metrics (id INTEGER PRIMARY KEY, val INTEGER);
            INSERT INTO metrics VALUES (1, 10);
            INSERT INTO metrics VALUES (2, 20);
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE metrics (id INTEGER PRIMARY KEY, val REAL NOT NULL DEFAULT 0.0);
            INSERT INTO metrics VALUES (1, 10.0);
            INSERT INTO metrics VALUES (2, 20.5);
            """,
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True, limit=0)
        sql = generate_sql(diff)
        self.assertIn('ALTER TABLE "metrics" RENAME TO "__sqlitediff_old_metrics";', sql)

        shutil.copy2(old_db, migrated_db)
        _apply_sql(migrated_db, sql)

        after = diff_databases(str(migrated_db), str(new_db), include_data=True, limit=0)
        self.assertFalse(after.has_changes, f"Expected identical DB after rebuild, got: {after.to_dict()}")


if __name__ == "__main__":
    unittest.main()
