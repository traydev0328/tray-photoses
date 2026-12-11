import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT / "tray-caption-agent", ROOT / "tray-caption-server", ROOT / "tests"):
    sys.path.insert(0, str(p))
