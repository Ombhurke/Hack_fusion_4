"""HackFusion backend application package."""

import importlib.util
import sys
from pathlib import Path

# Shared v4 contracts live at hackfusion-grievance-platform/contracts/, one level above backend/.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if (
    (_PROJECT_ROOT / "contracts").is_dir()
    and importlib.util.find_spec("contracts") is None
    and str(_PROJECT_ROOT) not in sys.path
):
    sys.path.append(str(_PROJECT_ROOT))
