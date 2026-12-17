import hashlib
import importlib.util
from pathlib import Path
import zipfile

import pytest


FUNCTION_DIR = Path(__file__).resolve().parents[1]
BUILDER_PATH = FUNCTION_DIR / "build_function.py"
SPEC = importlib.util.spec_from_file_location("function_builder", BUILDER_PATH)
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


def test_requirements_lock_matches_the_ci_verified_complete_dependency_set():
    locked = BUILDER._locked_packages(FUNCTION_DIR / "requirements-lock.txt")
    assert locked == {
        "anyio": "4.15.1",
        "certifi": "2026.7.22",
        "chardet": "5.2.0",
        "h11": "0.16.0",
        "httpcore": "1.0.9",
        "httpx": "0.28.1",
        "idna": "3.20",
        "pillow": "12.3.0",
        "typing-extensions": "4.16.0",
    }
    assert not (set(locked) & BUILDER.FORBIDDEN_IMPORTS)


def _make_function_package(root):
    for directory in ("core", "server/app", "vendor/chardet"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    for name in BUILDER.REQUIRED_FILES:
        (root / name).write_text("test\n", encoding="utf-8")
    (root / "core" / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "server" / "__init__.py").write_text("", encoding="utf-8")
    (root / "server" / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "server" / "app" / "conversion_service.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "vendor" / "chardet" / "__init__.py").write_text("__version__ = '5.2.0'\n", encoding="utf-8")
    # write_function_zip refuses to ship sources without precompiled bytecode, so the
    # fixture has to carry the same shape as a real build output.
    for source in sorted(root.rglob("*.py")):
        bytecode = root / BUILDER._expected_bytecode_path(
            source.relative_to(root).as_posix()
        )
        bytecode.parent.mkdir(parents=True, exist_ok=True)
        bytecode.write_bytes(b"\x00")
    return root


def test_zip_has_function_files_at_root_and_required_directories(tmp_path):
    package = _make_function_package(tmp_path / "package")
    output = tmp_path / "txt2epub-function.zip"

    result = BUILDER.write_function_zip(package, output)
    with zipfile.ZipFile(output, "r") as archive:
        names = set(archive.namelist())
        assert {
            "index.py",
            "handler.py",
            "core/",
            "server/",
            "vendor/",
            "requirements.txt",
            "requirements-lock.txt",
        } <= names
        assert "txt2epub-function/index.py" not in names
        assert archive.testzip() is None

    assert result["size_bytes"] == output.stat().st_size
    assert result["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    BUILDER._write_sha256_sidecar(output, result["sha256"])
    assert BUILDER.verify_zip_sidecar(output)["sha256"] == result["sha256"]


def test_zip_smoke_rejects_missing_vendor_directory(tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    for name in BUILDER.REQUIRED_FILES:
        (package / name).write_text("", encoding="utf-8")
    (package / "core").mkdir()
    (package / "server" / "app").mkdir(parents=True)
    (package / "server" / "app" / "conversion_service.py").write_text("", encoding="utf-8")

    with pytest.raises(BUILDER.BuildError, match="vendor/"):
        BUILDER.write_function_zip(package, tmp_path / "bad.zip")
