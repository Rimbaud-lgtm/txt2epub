"""CloudBase event-function entry point for the asynchronous converter.

This function must be created with the SCF "异步执行" (async execution) option
enabled. That option can only be chosen while creating the function and is locked
afterwards, which is why the large-file path lives in its own function instead of
being added to the synchronous one.

In async execution mode the platform answers the caller with a RequestId as soon
as the event is scheduled and keeps the instance running until this code returns,
so the 3-second ceiling of the synchronous function does not apply here.
"""
from pathlib import Path
import sys


_FUNCTION_ROOT = Path(__file__).resolve().parent
_VENDOR_ROOT = _FUNCTION_ROOT / "vendor"
if _VENDOR_ROOT.is_dir():
    sys.path.insert(0, str(_VENDOR_ROOT))
if str(_FUNCTION_ROOT) not in sys.path:
    sys.path.insert(1, str(_FUNCTION_ROOT))

from async_task import run_task


def main(event, context):
    return run_task(event, context)
