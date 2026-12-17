"""Make the shared core importable while preferring installed chardet."""
import os
import sys
from pathlib import Path


def prepare_core_import_path():
    project_root = Path(__file__).resolve().parents[2]
    kept = []
    for entry in sys.path:
        try:
            candidate = Path(entry or os.getcwd()).resolve()
        except (OSError, RuntimeError):
            candidate = None
        if candidate == project_root:
            continue
        kept.append(entry)
    sys.path[:] = kept
    sys.path.append(str(project_root))
    return project_root


def require_installed_chardet(project_root):
    """Fail if Python resolves the app's vendored chardet directory."""
    import chardet

    installed_path = Path(chardet.__file__).resolve()
    vendored_path = (Path(project_root) / "chardet").resolve()
    if installed_path == vendored_path or vendored_path in installed_path.parents:
        raise RuntimeError(
            "FastAPI must import installed chardet, not APP/chardet"
        )
    return chardet