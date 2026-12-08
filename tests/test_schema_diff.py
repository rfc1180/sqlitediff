"""Tests for schema diffing (tables, columns, indexes, triggers, views)."""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path

from sqlitediff import diff_databases


def _create_db(path: Path, statements: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(statements)
        conn.commit()
    finally:
        conn.close()


class TestSchemaDiff(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_identical_schemas(self) -> None:
        sql = """
        CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL);
        CREATE INDEX idx_users_email ON users(email);
        CREATE VIEW v_users AS SELECT id, email FROM users;
        """
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(old_db, sql)
        _create_db(new_db, sql)

        diff = diff_databases(str(old_db), str(new_db))
        self.assertFalse(diff.has_changes)
        self.assertFalse(diff.schema.has_changes)

    def test_tables_and_columns_diff(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE legacy (id INTEGER PRIMARY KEY);
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT,
                bio TEXT,
                score INTEGER DEFAULT 0
            );
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE sessions (id INTEGER PRIMARY KEY, token TEXT NOT NULL);
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                score REAL DEFAULT 1.5,
                role TEXT NOT NULL DEFAULT 'member'
            );
            """,
        )

        diff = diff_databases(str(old_db), str(new_db))
        self.assertTrue(diff.has_changes)
        self.assertEqual([t.name for t in diff.schema.tables_added], ["sessions"])
        self.assertEqual([t.name for t in diff.schema.tables_dropped], ["legacy"])
        self.assertEqual(len(diff.schema.tables_modified), 1)

        users_diff = diff.schema.tables_modified[0]
        self.assertEqual(users_diff.name, "users")
        self.assertEqual([c.name for c in users_diff.columns_added], ["role"])
        self.assertEqual([c.name for c in users_diff.columns_dropped], ["bio"])
        self.assertEqual([c.name for c in users_diff.columns_modified], ["name", "score"])

        name_chg = users_diff.columns_modified[0]
        self.assertEqual(name_chg.changed_attributes, ["notnull"])
        score_chg = users_diff.columns_modified[1]
        self.assertEqual(score_chg.changed_attributes, ["type", "default"])

    def test_indexes_views_and_triggers_diff(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, active INTEGER DEFAULT 1);
            CREATE INDEX idx_items_name ON items(name);
            CREATE INDEX idx_old ON items(active);
            CREATE VIEW active_items AS SELECT id FROM items WHERE active = 1;
            CREATE VIEW old_view AS SELECT count(*) FROM items;
            CREATE TRIGGER trg_old AFTER INSERT ON items BEGIN SELECT 1; END;
            CREATE TRIGGER trg_mod AFTER DELETE ON items BEGIN SELECT 1; END;
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, active INTEGER DEFAULT 1);
            CREATE UNIQUE INDEX idx_items_name ON items(name);
            CREATE INDEX idx_new ON items(name, active);
            CREATE VIEW active_items AS SELECT id, name FROM items WHERE active = 1;
            CREATE VIEW new_view AS SELECT name FROM items;
            CREATE TRIGGER trg_new AFTER UPDATE ON items BEGIN SELECT 1; END;
            CREATE TRIGGER trg_mod AFTER DELETE ON items BEGIN SELECT 2; END;
            """,
        )

        diff = diff_databases(str(old_db), str(new_db))
        s = diff.schema
        self.assertEqual([i.name for i in s.indexes_added], ["idx_new"])
        self.assertEqual([i.name for i in s.indexes_dropped], ["idx_old"])
        self.assertEqual([i.name for i in s.indexes_modified], ["idx_items_name"])

        self.assertEqual([v.name for v in s.views_added], ["new_view"])
        self.assertEqual([v.name for v in s.views_dropped], ["old_view"])
        self.assertEqual([v.name for v in s.views_modified], ["active_items"])

        self.assertEqual([t.name for t in s.triggers_added], ["trg_new"])
        self.assertEqual([t.name for t in s.triggers_dropped], ["trg_old"])
        self.assertEqual([t.name for t in s.triggers_modified], ["trg_mod"])

    def test_tables_filter(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE a (id INTEGER PRIMARY KEY);
            CREATE TABLE b (id INTEGER PRIMARY KEY);
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE a (id INTEGER PRIMARY KEY);
            CREATE TABLE b (id INTEGER PRIMARY KEY, extra TEXT);
            """,
        )

        diff_a = diff_databases(str(old_db), str(new_db), tables=["a"])
        self.assertFalse(diff_a.has_changes)

        diff_b = diff_databases(str(old_db), str(new_db), tables=["b"])
        self.assertTrue(diff_b.has_changes)
        self.assertEqual([t.name for t in diff_b.schema.tables_modified], ["b"])

    def test_readonly_mode_opens_chmod_0444_file(self) -> None:
        old_db = self.root / "ro_old.db"
        new_db = self.root / "ro_new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")

        os.chmod(old_db, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.chmod(new_db, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        try:
            diff = diff_databases(str(old_db), str(new_db))
            self.assertFalse(diff.has_changes)
        finally:
            os.chmod(old_db, stat.S_IRUSR | stat.S_IWUSR)
            os.chmod(new_db, stat.S_IRUSR | stat.S_IWUSR)


if __name__ == "__main__":
    unittest.main()
