"""Run pgdumpstat as a module."""

from __future__ import annotations

import sys

from pgdumpstat.cli import main

if __name__ == "__main__":
    sys.exit(main())
