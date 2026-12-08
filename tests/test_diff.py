"""Tests for schema diffing, row-level data diffing, and SQL migration round-trips."""

from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path

from sqlitediff import diff_databases, format_summary, generate_sql


def _create_db(path: Path, statements: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(statements)
        conn.commit()
    finally:
        conn.close()


class _TempDBTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()


class TestSchemaDiff(_TempDBTestCase):
    def test_identical_schemas(self) -> None:
        sql = """
        CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL);
        CREATE INDEX idx_users_email ON users(email);
        CREATE VIEW v_users AS SELECT id, email FROM users;
        """
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(old_db, sql)
        _create_db(new_db, sql)

        diff = diff_databases(str(old_db), str(new_db))
        self.assertFalse(diff.has_changes)
        self.assertFalse(diff.schema.has_changes)

    def test_tables_and_columns_diff(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE legacy (id INTEGER PRIMARY KEY);
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, bio TEXT, score INTEGER DEFAULT 0);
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
        self.assertEqual(users_diff.columns_modified[0].changed_attributes, ["notnull"])
        self.assertEqual(users_diff.columns_modified[1].changed_attributes, ["type", "default"])

    def test_indexes_views_and_triggers_diff(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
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

        s = diff_databases(str(old_db), str(new_db)).schema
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
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(old_db, "CREATE TABLE a (id INTEGER PRIMARY KEY); CREATE TABLE b (id INTEGER PRIMARY KEY);")
        _create_db(
            new_db,
            "CREATE TABLE a (id INTEGER PRIMARY KEY); CREATE TABLE b (id INTEGER PRIMARY KEY, extra TEXT);",
        )

        self.assertFalse(diff_databases(str(old_db), str(new_db), tables=["a"]).has_changes)
        diff_b = diff_databases(str(old_db), str(new_db), tables=["b"])
        self.assertTrue(diff_b.has_changes)
        self.assertEqual([t.name for t in diff_b.schema.tables_modified], ["b"])

    def test_exclude_tables_filter(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE sessions (id INTEGER PRIMARY KEY, token TEXT);
            CREATE INDEX idx_sessions_token ON sessions(token);
            CREATE TRIGGER trg_sessions AFTER INSERT ON sessions BEGIN SELECT 1; END;
            INSERT INTO users VALUES (1, 'alice');
            INSERT INTO sessions VALUES (1, 'old-tok');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE sessions (id INTEGER PRIMARY KEY, token TEXT, expires_at INTEGER);
            CREATE TABLE audit_log (id INTEGER PRIMARY KEY, event TEXT);
            CREATE INDEX idx_sessions_exp ON sessions(expires_at);
            CREATE TRIGGER trg_sessions AFTER DELETE ON sessions BEGIN SELECT 1; END;
            INSERT INTO users VALUES (1, 'alice');
            INSERT INTO sessions VALUES (1, 'new-tok', 999);
            INSERT INTO audit_log VALUES (1, 'login');
            """,
        )

        diff = diff_databases(
            str(old_db),
            str(new_db),
            include_data=True,
            exclude_tables=["sessions", "audit_log"],
        )
        self.assertFalse(diff.has_changes)

        partial = diff_databases(str(old_db), str(new_db), exclude_tables=["sessions"])
        self.assertTrue(partial.has_changes)
        self.assertEqual([t.name for t in partial.schema.tables_added], ["audit_log"])
        self.assertEqual(partial.schema.tables_modified, [])
        self.assertEqual(partial.schema.indexes_added, [])
        self.assertEqual(partial.schema.triggers_modified, [])

        combined = diff_databases(
            str(old_db),
            str(new_db),
            tables=["users", "audit_log"],
            exclude_tables=["audit_log"],
        )
        self.assertFalse(combined.has_changes)

    def test_format_summary_schema_and_data(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE legacy (id INTEGER PRIMARY KEY);
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, bio TEXT);
            INSERT INTO users VALUES (1, 'alice', 'old'), (2, 'bob', 'bye');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE sessions (id INTEGER PRIMARY KEY, token TEXT);
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT DEFAULT 'member');
            CREATE INDEX idx_sessions_token ON sessions(token);
            INSERT INTO users VALUES (1, 'alice', 'admin'), (3, 'carol', 'member'), (4, 'dave', 'member');
            """,
        )

        same = diff_databases(str(old_db), str(old_db))
        self.assertEqual(format_summary(same), "No differences found.\n")

        diff = diff_databases(str(old_db), str(new_db), include_data=True, limit=2)
        summary = format_summary(diff, color=False)
        self.assertIn("Summary:", summary)
        self.assertIn("Tables:", summary)
        self.assertIn("+1 / ~1 / -1", summary)
        self.assertIn("Columns:", summary)
        self.assertIn("Indexes:", summary)
        self.assertIn("Data:", summary)
        self.assertIn("users:", summary)
        self.assertIn("truncated", summary)

        colored = format_summary(diff, color=True)
        self.assertIn("\033[", colored)

    def test_readonly_mode_opens_chmod_0444_file(self) -> None:
        old_db, new_db = self.root / "ro_old.db", self.root / "ro_new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")

        ro_mode = stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH
        os.chmod(old_db, ro_mode)
        os.chmod(new_db, ro_mode)
        try:
            self.assertFalse(diff_databases(str(old_db), str(new_db)).has_changes)
        finally:
            os.chmod(old_db, stat.S_IRUSR | stat.S_IWUSR)
            os.chmod(new_db, stat.S_IRUSR | stat.S_IWUSR)


class TestDataDiff(_TempDBTestCase):
    def test_single_pk_inserts_updates_deletes(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
            INSERT INTO users VALUES (1, 'alice', 'alice@old.example');
            INSERT INTO users VALUES (2, 'bob', 'bob@example.com');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
            INSERT INTO users VALUES (1, 'alice', 'alice@new.example');
            INSERT INTO users VALUES (3, 'carol', 'carol@example.com');
            """,
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        self.assertFalse(diff.schema.has_changes)
        self.assertTrue(diff.has_changes)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertEqual((t.table, t.key_columns), ("users", ["id"]))
        self.assertEqual([r["name"] for r in t.inserts], ["carol"])
        self.assertEqual([r["name"] for r in t.deletes], ["bob"])
        self.assertEqual(t.updates[0].key, {"id": 1})
        self.assertEqual(t.updates[0].changes, {"email": ("alice@old.example", "alice@new.example")})

    def test_composite_primary_key(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        schema = "CREATE TABLE memberships (org_id INTEGER, user_id INTEGER, role TEXT, PRIMARY KEY (org_id, user_id));"
        _create_db(old_db, f"{schema} INSERT INTO memberships VALUES (1, 10, 'viewer'), (1, 20, 'admin');")
        _create_db(new_db, f"{schema} INSERT INTO memberships VALUES (1, 10, 'editor'), (1, 20, 'admin');")

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertEqual(t.key_columns, ["org_id", "user_id"])
        self.assertEqual(t.updates[0].key, {"org_id": 1, "user_id": 10})
        self.assertEqual(t.updates[0].changes, {"role": ("viewer", "editor")})

    def test_rowid_fallback_without_pk(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(old_db, "CREATE TABLE logs (msg TEXT, level TEXT); INSERT INTO logs VALUES ('started', 'INFO'), ('done', 'INFO');")
        _create_db(new_db, "CREATE TABLE logs (msg TEXT, level TEXT); INSERT INTO logs VALUES ('started', 'DEBUG'), ('done', 'INFO');")

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertTrue(t.use_rowid)
        self.assertEqual(t.key_columns, ["rowid"])
        self.assertEqual(t.updates[0].key, {"rowid": 1})
        self.assertEqual(t.updates[0].changes, {"level": ("INFO", "DEBUG")})

    def test_limit_truncates_row_changes(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(old_db, "CREATE TABLE nums (id INTEGER PRIMARY KEY, val INTEGER);")
        inserts = "\n".join(f"INSERT INTO nums VALUES ({i}, {i * 10});" for i in range(1, 11))
        _create_db(new_db, f"CREATE TABLE nums (id INTEGER PRIMARY KEY, val INTEGER);\n{inserts}")

        diff = diff_databases(str(old_db), str(new_db), include_data=True, limit=3)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertTrue(t.truncated)
        self.assertEqual(len(t.inserts), 3)
        self.assertEqual(t.total_changes, 10)

    def test_blob_and_null_values(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            "CREATE TABLE blobs (id INTEGER PRIMARY KEY, payload BLOB); INSERT INTO blobs VALUES (1, X'DEADBEEF'), (2, NULL);",
        )
        _create_db(
            new_db,
            "CREATE TABLE blobs (id INTEGER PRIMARY KEY, payload BLOB); INSERT INTO blobs VALUES (1, X'CAFEBABE'), (2, X'0102');",
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertEqual(t.updates[0].changes["payload"], (b"\xde\xad\xbe\xef", b"\xca\xfe\xba\xbe"))
        self.assertEqual(t.updates[1].changes["payload"], (None, b"\x01\x02"))


class TestSqlMigrationRoundTrip(_TempDBTestCase):
    def _migrate_and_verify(self, old_db: Path, new_db: Path, *, include_data: bool = False) -> str:
        migrated_db = self.root / "migrated.db"
        diff = diff_databases(str(old_db), str(new_db), include_data=include_data, limit=0)
        sql = generate_sql(diff)
        shutil.copy2(old_db, migrated_db)
        _create_db(migrated_db, sql)
        after = diff_databases(str(migrated_db), str(new_db), include_data=include_data, limit=0)
        self.assertFalse(after.has_changes, f"Expected identical DB after migration, got: {after.to_dict()}")
        return sql

    def test_schema_migration_round_trip(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE legacy (id INTEGER PRIMARY KEY);
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, bio TEXT);
            CREATE INDEX idx_legacy ON legacy(id);
            CREATE INDEX idx_users_name ON users(name);
            CREATE VIEW v_users AS SELECT id FROM users;
            CREATE TRIGGER trg_old AFTER INSERT ON users BEGIN SELECT 1; END;
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE sessions (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, token TEXT NOT NULL);
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'member');
            CREATE UNIQUE INDEX idx_users_name ON users(name);
            CREATE INDEX idx_sessions_token ON sessions(token);
            CREATE VIEW v_users AS SELECT id, name, role FROM users;
            CREATE TRIGGER trg_new AFTER UPDATE ON users BEGIN SELECT 1; END;
            """,
        )

        sql = self._migrate_and_verify(old_db, new_db)
        self.assertIn("BEGIN TRANSACTION;", sql)
        self.assertIn("COMMIT;", sql)
        self.assertIn('ALTER TABLE "users" ADD COLUMN "role" TEXT NOT NULL DEFAULT \'member\';', sql)
        self.assertIn('DROP TABLE IF EXISTS "legacy";', sql)
        self.assertIn("CREATE TABLE sessions", sql)

    def test_schema_and_data_migration_round_trip(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT, avatar BLOB);
            INSERT INTO users VALUES (1, 'Alice', 'alice@old.example', X'0102');
            INSERT INTO users VALUES (2, 'Bob', 'bob@example.com', NULL);
            INSERT INTO users VALUES (3, 'O''Brien', 'obrien@example.com', X'AABB');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT, avatar BLOB, role TEXT DEFAULT 'member');
            INSERT INTO users VALUES (1, 'Alice', 'alice@new.example', X'0304', 'admin');
            INSERT INTO users VALUES (3, 'O''Brien', 'obrien@example.com', X'AABB', 'member');
            INSERT INTO users VALUES (4, 'Carol', NULL, NULL, 'editor');
            CREATE TABLE tags (id INTEGER PRIMARY KEY, label TEXT NOT NULL);
            INSERT INTO tags VALUES (1, 'alpha'), (2, 'beta');
            """,
        )
        self._migrate_and_verify(old_db, new_db, include_data=True)

    def test_column_type_modification_rebuild_round_trip(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(
            old_db,
            "CREATE TABLE metrics (id INTEGER PRIMARY KEY, val INTEGER); INSERT INTO metrics VALUES (1, 10), (2, 20);",
        )
        _create_db(
            new_db,
            "CREATE TABLE metrics (id INTEGER PRIMARY KEY, val REAL NOT NULL DEFAULT 0.0); INSERT INTO metrics VALUES (1, 10.0), (2, 20.5);",
        )

        sql = self._migrate_and_verify(old_db, new_db, include_data=True)
        self.assertIn('ALTER TABLE "metrics" RENAME TO "__sqlitediff_old_metrics";', sql)


if __name__ == "__main__":
    unittest.main()
