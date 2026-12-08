# Contributing to sqlitediff

Thank you for your interest in improving `sqlitediff`.

## Design Principles

- **Zero runtime dependencies** — keep `sqlitediff` strictly on the Python 3.10+ standard library.
- **Strictly read-only** — database inspection must always open files via SQLite URI `mode=ro` with `PRAGMA query_only = ON`.
- **Small, focused changes** — prefer clean, readable code and atomic commits.

## Local Development

Clone the repository and run the test suite without installing any external tools:

```bash
git clone https://github.com/rfc1180/sqlitediff.git
cd sqlitediff
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

You can also run the end-to-end schema migration demo:

```bash
./examples/demo.sh
```

## Pull Request Checklist

1. Add or update unit/CLI tests in `tests/` for any behavioral change.
2. Ensure all tests pass on Python 3.10+ with `PYTHONPATH=src python3 -m unittest discover -s tests -v`.
3. Update `README.md` and `CHANGELOG.md` when adding or changing CLI flags or output formats.
4. Keep commits focused with clear messages (e.g. `feat: ...`, `fix: ...`, `test: ...`, `docs: ...`).
