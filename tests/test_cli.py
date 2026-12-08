"""Tests for CLI behavior, flags, output formats, exit codes, and MCP stdio server."""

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
from sqlitediff.cli import handle_request, main, serve_stdio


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
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_exit_code_0_when_identical(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")

        code, out, err = self._run_main([str(old_db), str(new_db), "--no-color"])
        self.assertEqual(code, 0)
        self.assertIn("No differences found.", out)
        self.assertEqual(err, "")

    def test_exit_code_1_when_different_human_and_json_and_sql(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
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
        missing, valid, corrupt = self.root / "missing.db", self.root / "valid.db", self.root / "corrupt.db"
        _create_db(valid, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        corrupt.write_text("not a sqlite database", encoding="utf-8")

        code, _, err = self._run_main([str(missing), str(valid)])
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

        code2, _, err2 = self._run_main([str(corrupt), str(valid)])
        self.assertEqual(code2, 2)
        self.assertIn("Invalid or unreadable SQLite database", err2)

    def test_exit_code_2_on_negative_limit(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
        _create_db(old_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")
        _create_db(new_db, "CREATE TABLE t (id INTEGER PRIMARY KEY);")

        code, _, err = self._run_main([str(old_db), str(new_db), "--data", "--limit", "-1"])
        self.assertEqual(code, 2)
        self.assertIn("--limit must be >= 0", err)

    def test_color_flag(self) -> None:
        old_db, new_db = self.root / "old.db", self.root / "new.db"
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


class TestMcpServer(unittest.TestCase):
    def test_initialize_and_tools_list(self) -> None:
        init = handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
        )
        assert init is not None
        self.assertEqual(init["result"]["serverInfo"]["name"], "sqlitediff")
        tools = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert tools is not None
        self.assertEqual({t["name"] for t in tools["result"]["tools"]}, {"sqlitediff_compare", "sqlitediff_migration_sql"})

    def test_compare_and_migration_sql_stdio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_db, new_db = Path(tmp) / "old.db", Path(tmp) / "new.db"
            _create_db(old_db, "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);")
            _create_db(new_db, "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);")

            reqs = [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "sqlitediff_compare", "arguments": {"old": str(old_db), "new": str(new_db)}},
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "sqlitediff_migration_sql",
                            "arguments": {"old": str(old_db), "new": str(new_db)},
                        },
                    }
                ),
            ]
            out = io.StringIO()
            self.assertEqual(serve_stdio(io.StringIO("\n".join(reqs) + "\n"), out), 0)
            resps = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(resps), 2)
            self.assertFalse(resps[0]["result"]["isError"])
            self.assertFalse(resps[1]["result"]["isError"])
            self.assertIn("ADD COLUMN", resps[1]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
