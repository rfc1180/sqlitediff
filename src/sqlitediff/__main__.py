"""Entry point for `python -m sqlitediff`."""

from __future__ import annotations

import sys

from sqlitediff.cli import main

if __name__ == "__main__":
    sys.exit(main())
