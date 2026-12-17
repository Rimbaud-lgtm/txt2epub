"""Build, lock, ZIP, and verify the Linux/Python 3.11 CloudBase function package."""
import argparse
import ast
import fnmatch
import hashlib
from importlib import metadata
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[2]
FUNCTION_SOURCE = Path(__file__).resolve().parent
BUILD_ROOT = ROOT / "build"
DEFAULT_OUTPUT = BUILD_ROOT / "txt2epub-function"
DEFAULT_ZIP = BUILD_ROOT / "txt2epub-function.zip"
DEFAULT_SHA256 = BUILD_ROOT / "txt2epub-function.zip.sha256"
# The large-file path lives in its own function because SCF locks the
# "异步执行" option at creation time. It shares handler.py, core/ and server/
# with the synchronous function; only its entry point and task shell differ.
ASYNC_FUNCTION_SOURCE = ROOT / "cloudfunctions" / "txt2epub-async"
ASYNC_DEFAULT_OUTPUT = BUILD_ROOT / "txt2epub-async-function"
ASYNC_DEFAULT_ZIP = BUILD_ROOT / "txt2epub-async-function.zip"
SERVER_FILES = (
    "__init__.py",
    "app/__init__.py",
    "app/config.py",
    "app/errors.py",
    "app/storage.py",
    "app/storage_identity.py",
    "app/storage_auth.py",
    "app/cloudbase_storage.py",
    "app/conversion_service.py",
    "app/epub_validation.py",
    "app/files.py",
)
REQUIRED_FILES = (
    "index.py",
    "handler.py",
    "requirements.txt",
    "requirements-lock.txt",
)
REQUIRED_DIRECTORIES = ("core", "server", "vendor")
FORBIDDEN_IMPORTS = {"fastapi", "uvicorn", "pydantic", "multipart", "python-multipart"}
ZIP_TIMESTAMP = (2020, 1, 1, 0, 0, 0)
# Optional Pillow codecs this function never uses. Cover images are limited to
# .jpg/.jpeg/.png, and PIL Image.init() wraps each plugin import in
# try/except ImportError, so an unused extension is skipped rather than
# breaking "import PIL.Image". Keeping the package small matters because the
# function runs against a 3 second timeout on the free tier.
EXCLUDED_PACKAGE_PATTERNS = (
    "vendor/PIL/_avif.*",
    "vendor/pillow.libs/libavif-*",
)


class BuildError(RuntimeError):
    pass


def _is_excluded(relative_path):
    return any(
        fnmatch.fnmatch(relative_path, pattern)
        for pattern in EXCLUDED_PACKAGE_PATTERNS
    )


def _expected_bytecode_path(relative_path):
    """Return the __pycache__ entry CPython 3.11 uses for this source file."""
    directory, _, base = relative_path.rpartition("/")
    prefix = directory + "/" if directory else ""
    return "{}__pycache__/{}.cpython-311.pyc".format(prefix, base[:-3])


def _normalize_distribution_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _locked_packages(lock_path):
    packages = {}
    for line_number, raw_line in enumerate(
        Path(lock_path).read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, version = line.partition("==")
        if not separator or not name or not version or any(ch.isspace() for ch in line):
            raise BuildError("Invalid pinned dependency at line {}".format(line_number))
        normalized_name = _normalize_distribution_name(name)
        if normalized_name in packages:
            raise BuildError("Duplicate dependency in requirements-lock.txt")
        packages[normalized_name] = version
    if not packages:
        raise BuildError("requirements-lock.txt is empty")
    if set(packages) & FORBIDDEN_IMPORTS:
        raise BuildError("requirements-lock.txt contains a forbidden web dependency")
    return packages


def _copy_sources(package_root, function_source=None, handler_source=None):
    function_source = Path(function_source or FUNCTION_SOURCE)
    handler_source = Path(handler_source or function_source)
    shutil.copy2(function_source / "index.py", package_root / "index.py")
    shutil.copy2(handler_source / "handler.py", package_root / "handler.py")
    for name in ("requirements.txt", "requirements-lock.txt"):
        shutil.copy2(handler_source / name, package_root / name)
    # Any further top-level module the function owns (the async task shell).
    for extra in sorted(function_source.glob("*.py")):
        if extra.name in {"index.py", "handler.py", "build_function.py"}:
            continue
        shutil.copy2(extra, package_root / extra.name)

    shutil.copytree(
        ROOT / "core",
        package_root / "core",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    server_root = package_root / "server"
    for relative in SERVER_FILES:
        source = ROOT / "server" / relative
        if not source.is_file():
            raise BuildError("Required pure-Python server module is missing: {}".format(relative))
        target = server_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def _scan_source_imports(package_root):
    found = set()
    for source in package_root.rglob("*.py"):
        relative_parts = source.relative_to(package_root).parts
        if relative_parts and relative_parts[0] == "vendor":
            continue
        try:
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        except (OSError, SyntaxError) as exc:
            raise BuildError("Could not parse packaged Python source") from exc
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(alias.name.split(".", 1)[0].lower() for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split(".", 1)[0].lower())
    forbidden = sorted(found & FORBIDDEN_IMPORTS)
    if forbidden:
        raise BuildError("Forbidden function imports: {}".format(", ".join(forbidden)))


def _verify_package_layout(package_root, *, require_vendor):
    for relative in REQUIRED_FILES:
        if not (package_root / relative).is_file():
            raise BuildError("Required function package file is missing: {}".format(relative))
    for relative in ("core", "server"):
        if not (package_root / relative).is_dir():
            raise BuildError("Required function package directory is missing: {}/".format(relative))
    if require_vendor and not (package_root / "vendor").is_dir():
        raise BuildError("Required function package directory is missing: vendor/")
    if not (package_root / "server" / "app" / "conversion_service.py").is_file():
        raise BuildError("Shared conversion service is missing from function package")


def _install_dependencies(package_root, python_executable):
    if platform.system() != "Linux" or sys.version_info[:2] != (3, 11):
        raise BuildError(
            "Full function packaging requires Linux/Python 3.11; use --source-only "
            "for a source-layout check on another host."
        )
    vendor = package_root / "vendor"
    vendor.mkdir()
    command = [
        python_executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--target",
        str(vendor),
        "-r",
        str(package_root / "requirements-lock.txt"),
    ]
    subprocess.run(command, check=True)


def _verify_locked_installation(vendor, lock_path):
    expected = _locked_packages(lock_path)
    actual = {}
    for distribution in metadata.distributions(path=[str(vendor)]):
        name = distribution.metadata.get("Name")
        if name:
            actual[_normalize_distribution_name(name)] = distribution.version
    if actual != expected:
        missing = sorted(set(expected) - set(actual))
        unexpected = sorted(set(actual) - set(expected))
        wrong_versions = sorted(
            name for name in set(actual) & set(expected)
            if actual[name] != expected[name]
        )
        raise BuildError(
            "Installed package set does not match lock "
            "(missing={}, unexpected={}, wrong_versions={})".format(
                missing,
                unexpected,
                wrong_versions,
            )
        )
    return sorted("{}=={}".format(name, version) for name, version in actual.items())


def _smoke_import(package_root):
    smoke_code = r"""
import importlib
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
importlib.import_module("index")
importlib.import_module("core")
importlib.import_module("server.app.conversion_service")
importlib.import_module("server.app.cloudbase_storage")
loaded = {name.split(".", 1)[0] for name in sys.modules}
for forbidden in ("fastapi", "uvicorn", "pydantic", "multipart"):
    assert forbidden not in loaded, forbidden
import chardet
vendor = (root / "vendor").resolve()
module_path = Path(chardet.__file__).resolve()
assert vendor in module_path.parents, str(module_path)
assert chardet.__version__ == "5.2.0", chardet.__version__
"""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            smoke_code,
            str(package_root),
        ],
        check=True,
        cwd=tempfile.gettempdir(),
        env=env,
    )


def _package_bytes(package_root):
    total = 0
    for path in package_root.rglob("*"):
        if not path.is_file():
            continue
        if _is_excluded(path.relative_to(package_root).as_posix()):
            continue
        total += path.stat().st_size
    return total


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_function_zip(zip_path):
    zip_path = Path(zip_path).absolute()
    required = {
        "index.py",
        "handler.py",
        "core/",
        "server/",
        "vendor/",
        "requirements.txt",
        "requirements-lock.txt",
    }
    try:
        with zipfile.ZipFile(zip_path, "r") as archive:
            entries = archive.namelist()
            names = set(entries)
            missing = sorted(required - names)
            if missing:
                raise BuildError("Function ZIP is missing root entries: {}".format(missing))
            if any(name.startswith("txt2epub-function/") for name in entries):
                raise BuildError("Function ZIP contains an unwanted parent directory")
            excluded_present = sorted(name for name in entries if _is_excluded(name))
            if excluded_present:
                raise BuildError(
                    "Function ZIP still contains excluded entries: {}".format(excluded_present)
                )
            # Sources shipped without their precompiled bytecode force CPython to
            # compile them on every cold start. Measured cost locally: ~1.2 s for the
            # ~296 modules in this package, against a 3 s function timeout. Fail the
            # build rather than silently giving that time back.
            missing_bytecode = sorted(
                name
                for name in entries
                if name.endswith(".py") and _expected_bytecode_path(name) not in names
            )
            if missing_bytecode:
                raise BuildError(
                    "Function ZIP ships sources without precompiled bytecode: {}".format(
                        missing_bytecode[:10]
                    )
                )
            for directory in ("core/", "server/", "vendor/"):
                if not any(name.startswith(directory) and name != directory for name in entries):
                    raise BuildError("Function ZIP has an empty {} directory".format(directory))
            corrupt_entry = archive.testzip()
            if corrupt_entry is not None:
                raise BuildError("Function ZIP CRC check failed: {}".format(corrupt_entry))
    except (OSError, zipfile.BadZipFile) as exc:
        raise BuildError("Function ZIP cannot be opened") from exc
    return {
        "path": zip_path,
        "size_bytes": zip_path.stat().st_size,
        "sha256": _sha256(zip_path),
        "entry_count": len(entries),
    }


def write_function_zip(package_root, zip_path):
    package_root = Path(package_root).resolve()
    requested_zip = Path(zip_path).absolute()
    if requested_zip.is_symlink():
        raise BuildError("Refusing to replace a symlink ZIP target")
    if requested_zip.parent.is_symlink():
        raise BuildError("Refusing to write into a symlink ZIP directory")
    zip_path = requested_zip
    _verify_package_layout(package_root, require_vendor=True)
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    temporary_zip = zip_path.with_name(zip_path.name + ".tmp")
    if temporary_zip.is_symlink():
        raise BuildError("Refusing to replace a symlink temporary ZIP")
    if temporary_zip.exists():
        if not temporary_zip.is_file():
            raise BuildError("Temporary ZIP target is not a file")
        temporary_zip.unlink()

    try:
        with zipfile.ZipFile(
            temporary_zip,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
            strict_timestamps=True,
        ) as archive:
            for directory in REQUIRED_DIRECTORIES:
                directory_info = zipfile.ZipInfo(directory + "/", ZIP_TIMESTAMP)
                directory_info.create_system = 3
                directory_info.external_attr = (0o40755 << 16) | 0x10
                directory_info.compress_type = zipfile.ZIP_STORED
                archive.writestr(directory_info, b"")

            for source in sorted(package_root.rglob("*")):
                if source.is_symlink():
                    raise BuildError("Symlinks are not allowed in the function package")
                if not source.is_file():
                    continue
                relative = source.relative_to(package_root).as_posix()
                if relative.startswith("/") or ".." in Path(relative).parts:
                    raise BuildError("Unsafe path in function package")
                if _is_excluded(relative):
                    continue
                info = zipfile.ZipInfo(relative, ZIP_TIMESTAMP)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(
                    info,
                    source.read_bytes(),
                    compress_type=zipfile.ZIP_DEFLATED,
                    compresslevel=9,
                )
        verify_function_zip(temporary_zip)
        os.replace(temporary_zip, zip_path)
    except Exception:
        if temporary_zip.exists():
            temporary_zip.unlink()
        raise
    return verify_function_zip(zip_path)


def _write_sha256_sidecar(zip_path, sha256):
    sidecar = Path(str(zip_path) + ".sha256")
    if sidecar.is_symlink():
        raise BuildError("Refusing to replace a symlink SHA256 sidecar")
    sidecar.write_text("{}  {}\n".format(sha256, Path(zip_path).name), encoding="ascii")
    return sidecar


def verify_zip_sidecar(zip_path):
    zip_path = Path(zip_path).absolute()
    result = verify_function_zip(zip_path)
    sidecar = Path(str(zip_path) + ".sha256")
    if not sidecar.is_file():
        raise BuildError("Function ZIP SHA256 sidecar is missing")
    expected = sidecar.read_text(encoding="ascii").strip().split()[0]
    if expected != result["sha256"]:
        raise BuildError("Function ZIP SHA256 does not match its sidecar")
    return result


def build_package(
    output_dir=None,
    *,
    include_dependencies=True,
    python_executable=None,
    function_source=None,
    handler_source=None,
    zip_path=None,
):
    zip_target = Path(zip_path or DEFAULT_ZIP).absolute()
    requested_output = Path(output_dir or DEFAULT_OUTPUT).absolute()
    if requested_output.is_symlink():
        raise BuildError("Refusing to replace a symlink build target")
    output_dir = requested_output.resolve()
    build_root = BUILD_ROOT.resolve()
    if output_dir.parent != build_root:
        raise BuildError("Output must be a direct child of the repository build/ directory")
    if output_dir.is_symlink():
        raise BuildError("Refusing to replace a symlink build target")
    build_root.mkdir(parents=True, exist_ok=True)
    python_executable = python_executable or sys.executable

    staging = Path(tempfile.mkdtemp(prefix="txt2epub-function-", dir=build_root))
    try:
        _copy_sources(staging, function_source, handler_source)
        _scan_source_imports(staging)
        if include_dependencies:
            _install_dependencies(staging, python_executable)
            _verify_package_layout(staging, require_vendor=True)
            resolved = _verify_locked_installation(
                staging / "vendor",
                staging / "requirements-lock.txt",
            )
            for name in FORBIDDEN_IMPORTS:
                if (staging / "vendor" / name).exists():
                    raise BuildError("Forbidden dependency is present in function vendor/")
            _smoke_import(staging)
        else:
            _verify_package_layout(staging, require_vendor=False)
            resolved = []

        if output_dir.exists():
            if output_dir.is_dir():
                shutil.rmtree(output_dir)
            else:
                output_dir.unlink()
        staging.rename(output_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    size_bytes = _package_bytes(output_dir)
    zip_result = None
    if include_dependencies:
        zip_result = write_function_zip(output_dir, zip_target)
        _write_sha256_sidecar(zip_target, zip_result["sha256"])
        zip_result = verify_zip_sidecar(zip_target)

    print("function_package={}".format(output_dir))
    print("function_package_bytes={}".format(size_bytes))
    target = "3.11-linux-x86_64" if include_dependencies else "source-only (no ZIP)"
    print("python_target={}".format(target))
    print("resolved_dependencies={}".format(", ".join(resolved) if resolved else "source-only"))
    if zip_result is not None:
        print("function_zip={}".format(zip_target))
        print("function_zip_bytes={}".format(zip_result["size_bytes"]))
        print("function_zip_sha256={}".format(zip_result["sha256"]))
        print("function_zip_entries={}".format(zip_result["entry_count"]))
    return {
        "path": output_dir,
        "size_bytes": size_bytes,
        "dependencies": resolved,
        "zip": zip_result,
    }


def _targets(async_function):
    """Resolve the source directory and output paths for one function."""
    if async_function:
        return {
            "source": ASYNC_FUNCTION_SOURCE,
            "output": ASYNC_DEFAULT_OUTPUT,
            "zip": ASYNC_DEFAULT_ZIP,
        }
    return {
        "source": FUNCTION_SOURCE,
        "output": DEFAULT_OUTPUT,
        "zip": DEFAULT_ZIP,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--source-only", action="store_true")
    modes.add_argument("--verify-zip", action="store_true")
    parser.add_argument("--async-function", action="store_true", dest="async_function")
    args = parser.parse_args(argv)
    targets = _targets(args.async_function)
    try:
        if args.verify_zip:
            result = verify_zip_sidecar(targets["zip"])
            print("function_zip={}".format(targets["zip"]))
            print("function_zip_bytes={}".format(result["size_bytes"]))
            print("function_zip_sha256={}".format(result["sha256"]))
            print("function_zip_entries={}".format(result["entry_count"]))
            return 0
        build_package(
            output_dir=targets["output"],
            include_dependencies=not args.source_only,
            function_source=targets["source"],
            handler_source=FUNCTION_SOURCE,
            zip_path=targets["zip"],
        )
    except (BuildError, subprocess.CalledProcessError) as exc:
        print("function_build_failed={}".format(type(exc).__name__), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
