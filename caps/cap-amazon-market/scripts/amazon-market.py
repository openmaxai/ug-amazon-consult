#!/usr/bin/env python3
"""The pack's command: amazonmarket/cli.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from amazonmarket.cli import main  # noqa: E402

sys.exit(main())
