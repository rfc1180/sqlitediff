"""Tests for CLI behavior, flags, output formats, and exit codes."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlitediff import __version__
from sqlitediff.cli import main


def _create_db(path: Path, statements: str) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(statements)
        conn.commit()
    finally:
        conn.close()


class TestCLI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_main(self, argv: list[str]) -> tuple[int, str, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_exit_code_0_when_identical(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")

        code, out, err = self._run_main([str(old_db), str(new_db), "--no-color"])
        self.assertEqual(code, 0)
        self.assertIn("No differences found.", out)
        self.assertEqual(err, "")

    def test_exit_code_1_when_different_human_and_json_and_sql(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);")

        code, out, _ = self._run_main([str(old_db), str(new_db), "--no-color"])
        self.assertEqual(code, 1)
        self.assertIn("Tables:", out)
        self.assertIn("+ name TEXT", out)

        code_json, out_json, _ = self._run_main([str(old_db), str(new_db), "--json"])
        self.assertEqual(code_json, 1)
        payload = json.loads(out_json)
        self.assertTrue(payload["has_changes"])
        self.assertEqual(payload["schema"]["tables"]["modified"][0]["name"], "t")

        code_sql, out_sql, _ = self._run_main([str(old_db), str(new_db), "--sql"])
        self.assertEqual(code_sql, 1)
        self.assertIn('ALTER TABLE "t" ADD COLUMN "name" TEXT;', out_sql)

    def test_exit_code_2_on_missing_or_invalid_file(self) -> None:
        missing = self.root / "does_not_exist.db"
        valid = self.root / "valid.db"
        corrupt = self.root / "corrupt.db"
        _create_db(valid, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        corrupt.write_text("not a sqlite database", encoding="utf-8")

        code, _, err = self._run_main([str(missing), str(valid)])
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

        code2, _, err2 = self._run_main([str(corrupt), str(valid)])
        self.assertEqual(code2, 2)
        self.assertIn("Invalid or unreadable SQLite database", err2)

    def test_exit_code_2_on_negative_limit(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")

        code, _, err = self._run_main([str(old_db), str(new_db), "--data", "--limit", "-1"])
        self.assertEqual(code, 2)
        self.assertIn("--limit must be >= 0", err)

    def test_color_flag(self) -> None:
        old_db = self.root / "old.db"
        new_db = self.root / "new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT);")

        code, out, _ = self._run_main([str(old_db), str(new_db), "--color"])
        self.assertEqual(code, 1)
        self.assertIn("\033[", out)

    def test_python_m_sqlitediff_version(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "sqlitediff", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn(__version__, proc.stdout)


if __name__ == "__main__":
    unittest.main()
