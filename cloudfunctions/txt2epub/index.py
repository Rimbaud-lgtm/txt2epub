"""CloudBase event-function entry point (handler=index.main)."""
from pathlib import Path
import sys


_FUNCTION_ROOT = Path(__file__).resolve().parent
_VENDOR_ROOT = _FUNCTION_ROOT / "vendor"
if _VENDOR_ROOT.is_dir():
    sys.path.insert(0, str(_VENDOR_ROOT))
if str(_FUNCTION_ROOT) not in sys.path:
    sys.path.insert(1, str(_FUNCTION_ROOT))

from handler import handle_event


def main(event, context):
    return handle_event(event, context)