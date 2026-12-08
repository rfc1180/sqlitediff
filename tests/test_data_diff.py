"""Tests for row-level data diffing (--data, --limit, --tables, rowid, composite PKs, BLOBs)."""

from __future__ import annotations

import sqlite3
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


class TestDataDiff(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_single_pk_inserts_updates_deletes(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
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
        self.assertEqual(len(diff.data.tables), 1)

        t = diff.data.tables[0]
        self.assertEqual(t.table, "users")
        self.assertEqual(t.key_columns, ["id"])
        self.assertEqual(len(t.inserts), 1)
        self.assertEqual(t.inserts[0]["name"], "carol")
        self.assertEqual(len(t.deletes), 1)
        self.assertEqual(t.deletes[0]["name"], "bob")
        self.assertEqual(len(t.updates), 1)
        self.assertEqual(t.updates[0].key, {"id": 1})
        self.assertEqual(t.updates[0].changes, {"email": ("alice@old.example", "alice@new.example")})

    def test_composite_primary_key(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE memberships (
                org_id INTEGER,
                user_id INTEGER,
                role TEXT,
                PRIMARY KEY (org_id, user_id)
            );
            INSERT INTO memberships VALUES (1, 10, 'viewer');
            INSERT INTO memberships VALUES (1, 20, 'admin');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE memberships (
                org_id INTEGER,
                user_id INTEGER,
                role TEXT,
                PRIMARY KEY (org_id, user_id)
            );
            INSERT INTO memberships VALUES (1, 10, 'editor');
            INSERT INTO memberships VALUES (1, 20, 'admin');
            """,
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertEqual(t.key_columns, ["org_id", "user_id"])
        self.assertEqual(len(t.updates), 1)
        self.assertEqual(t.updates[0].key, {"org_id": 1, "user_id": 10})
        self.assertEqual(t.updates[0].changes, {"role": ("viewer", "editor")})

    def test_rowid_fallback_without_pk(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE logs (msg TEXT, level TEXT);
            INSERT INTO logs VALUES ('started', 'INFO');
            INSERT INTO logs VALUES ('done', 'INFO');
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE logs (msg TEXT, level TEXT);
            INSERT INTO logs VALUES ('started', 'DEBUG');
            INSERT INTO logs VALUES ('done', 'INFO');
            """,
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertTrue(t.use_rowid)
        self.assertEqual(t.key_columns, ["rowid"])
        self.assertEqual(len(t.updates), 1)
        self.assertEqual(t.updates[0].key, {"rowid": 1})
        self.assertEqual(t.updates[0].changes, {"level": ("INFO", "DEBUG")})

    def test_limit_truncates_row_changes(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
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
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(
            old_db,
            """
            CREATE TABLE blobs (id INTEGER PRIMARY KEY, payload BLOB);
            INSERT INTO blobs VALUES (1, X'DEADBEEF');
            INSERT INTO blobs VALUES (2, NULL);
            """,
        )
        _create_db(
            new_db,
            """
            CREATE TABLE blobs (id INTEGER PRIMARY KEY, payload BLOB);
            INSERT INTO blobs VALUES (1, X'CAFEBABE');
            INSERT INTO blobs VALUES (2, X'0102');
            """,
        )

        diff = diff_databases(str(old_db), str(new_db), include_data=True)
        assert diff.data is not None
        t = diff.data.tables[0]
        self.assertEqual(len(t.updates), 2)
        self.assertEqual(t.updates[0].changes["payload"], (b"\xde\xad\xbe\xef", b"\xca\xfe\xba\xbe"))
        self.assertEqual(t.updates[1].changes["payload"], (None, b"\x01\x02"))


if __name__ == "__main__":
    unittest.main()
