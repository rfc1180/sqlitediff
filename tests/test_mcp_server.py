import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlitediff.mcp_server import handle_request, serve_stdio


class SqliteDiffMcpServerTests(unittest.TestCase):
    def test_initialize_and_tools_list(self):
        init = handle_request(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
        )
        self.assertEqual(init["result"]["serverInfo"]["name"], "sqlitediff")
        tools = handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in tools["result"]["tools"]}
        self.assertEqual(names, {"sqlitediff_compare", "sqlitediff_migration_sql"})

    def test_compare_and_migration_sql_stdio(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_db = Path(tmp) / "old.db"
            new_db = Path(tmp) / "new.db"

            conn = sqlite3.connect(old_db)
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
            conn.commit()
            conn.close()

            conn = sqlite3.connect(new_db)
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT)")
            conn.commit()
            conn.close()

            reqs = [
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "sqlitediff_compare",
                            "arguments": {"old": str(old_db), "new": str(new_db)},
                        },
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
            code = serve_stdio(io.StringIO("\n".join(reqs) + "\n"), out)
            self.assertEqual(code, 0)
            resps = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(resps), 2)
            self.assertFalse(resps[0]["result"]["isError"])
            self.assertFalse(resps[1]["result"]["isError"])
            self.assertIn("ADD COLUMN", resps[1]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
