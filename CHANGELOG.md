# Changelog

All notable changes to `sqlitediff` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `--summary` output mode for compact table, schema, and row drift counts ideal for CI logs and PR comments.
- `--exclude-tables` flag (and MCP `exclude_tables` argument) to skip noisy tables such as `sessions` or `audit_log`.
- Runnable end-to-end migration demo script in `examples/demo.sh`.
- Unit and CLI tests covering `--summary`, `--exclude-tables`, and `NO_COLOR`.

### Changed
- Follow the [no-color.org](https://no-color.org/) specification strictly: only non-empty `NO_COLOR` disables ANSI color output, while explicit `--color` overrides it.

## [0.2.0]

### Added
- Zero-dependency MCP stdio server mode (`sqlitediff --mcp`) exposing `sqlitediff_compare` and `sqlitediff_migration_sql`.
- Release workflow, instant `uvx` install instructions, and CI/license badges.

### Changed
- Simplified internal module layout (`diff.py`, `render.py`, `cli.py`) and deduplicated helpers.

## [0.1.0]

### Added
- Initial release of `sqlitediff`: read-only SQLite schema diffing, optional row-level `--data` diffing, `--json` output, and transaction-wrapped `--sql` migration generation.
