"""Developer front ends (CLI and GTK GUI) of the Minerva archiso builder.

The reusable core is the package ``archiso_creation`` of the sibling repository
src_ArchIsoBuilder; these front ends only drive it.
"""

import os
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1]
# src_ArchIsoBuilder: profiles/, assets/ and the core package. Override with AIC_SRC_DIR.
REPO_ROOT = Path(
    os.environ.get("AIC_SRC_DIR") or TOOLS_DIR.parents[1] / "src_ArchIsoBuilder"
).resolve()
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
