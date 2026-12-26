from __future__ import annotations

import os
import sys
from pathlib import Path

# Split layout: the program lives in the sibling repository src_ArchIsoBuilder (env AIC_SRC_DIR).
REPO = Path(os.environ.get("AIC_SRC_DIR") or Path(__file__).resolve().parents[2] / "src_ArchIsoBuilder")
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
