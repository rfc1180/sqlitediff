---
name: Bug report
about: Report a bug or unexpected diff/migration result in sqlitediff
title: "[Bug]: "
labels: bug
assignees: ""
---

## Description

A clear and concise description of what happened.

## Steps to Reproduce

Provide the minimal SQL schema/data (or commands) that reproduce the issue:

```bash
sqlitediff old.db new.db --data
```

## Expected Behavior

What you expected `sqlitediff` to output or generate.

## Actual Behavior

What `sqlitediff` actually output (include exit code and traceback if any).

## Environment

- `sqlitediff --version`:
- Python version (`python3 --version`):
- SQLite version (`python3 -c "import sqlite3; print(sqlite3.sqlite_version)"`):
- OS:
