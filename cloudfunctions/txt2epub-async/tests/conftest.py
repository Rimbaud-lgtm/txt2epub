"""Make the shared handler and the shared service package importable in tests.

At build time build_function.py copies handler.py, core/ and server/ into this
function package. Locally they are not duplicated, so the synchronous function
directory and the project root are added to sys.path instead.
"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SYNC_FUNCTION_ROOT = PROJECT_ROOT / "cloudfunctions" / "txt2epub"
ASYNC_FUNCTION_ROOT = Path(__file__).resolve().parents[1]

for candidate in (str(PROJECT_ROOT), str(SYNC_FUNCTION_ROOT), str(ASYNC_FUNCTION_ROOT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)
