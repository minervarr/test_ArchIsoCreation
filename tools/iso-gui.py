#!/usr/bin/env python3
"""Entry point for the Minerva ISO builder GTK front end."""

from __future__ import annotations

import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
import archiso_frontends  # noqa: E402,F401  (puts src_ArchIsoBuilder/src on sys.path)

from archiso_frontends.gui import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
