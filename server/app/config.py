"""Central configuration for service limits and temporary workspaces."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import sys
import tempfile


MIB = 1024 * 1024


def _env_int(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError("{} must be an integer".format(name)) from exc
    if value <= 0:
        raise ValueError("{} must be positive".format(name))
    return value


def _env_float(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError("{} must be a number".format(name)) from exc
    if value <= 0:
        raise ValueError("{} must be positive".format(name))
    return value


def _env_bool(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError("{} must be a boolean".format(name))

def _default_work_root():
    configured = os.getenv("TXT2EPUB_WORK_ROOT")
    if configured:
        return Path(configured).expanduser()
    if sys.platform == "win32":
        return Path(tempfile.gettempdir()) / "txt2epub"
    return Path("/tmp/txt2epub")


@dataclass(frozen=True)
class Settings:
    work_root: Path = _default_work_root()
    max_txt_bytes: int = 30 * MIB
    max_cover_bytes: int = 10 * MIB
    max_cover_pixels: int = 40_000_000
    max_chapters: int = 20_000
    max_epub_bytes: int = 100 * MIB
    max_preview_chapters: int = 100
    max_title_chars: int = 120
    max_author_chars: int = 80
    upload_chunk_bytes: int = 64 * 1024
    response_chunk_bytes: int = 256 * 1024
    multipart_overhead_bytes: int = 256 * 1024
    max_concurrent_jobs: int = 1
    storage_timeout_seconds: float = 120
    cloudbase_env_id: str = ""
    cloudbase_api_key: str = field(default="", repr=False, compare=False)
    enable_local_multipart: bool = False
    delete_inputs_after_success: bool = False

    def __post_init__(self):
        integer_limits = (
            self.max_txt_bytes,
            self.max_cover_bytes,
            self.max_cover_pixels,
            self.max_chapters,
            self.max_epub_bytes,
            self.max_preview_chapters,
            self.max_title_chars,
            self.max_author_chars,
            self.upload_chunk_bytes,
            self.response_chunk_bytes,
            self.multipart_overhead_bytes,
            self.max_concurrent_jobs,
        )
        if any(value <= 0 for value in integer_limits):
            raise ValueError("All server limits must be positive")
        if self.max_preview_chapters > 100:
            raise ValueError("max_preview_chapters cannot exceed 100")
        if not isinstance(self.enable_local_multipart, bool) or not isinstance(self.delete_inputs_after_success, bool):
            raise ValueError("Local multipart and input deletion flags must be booleans")
        if self.storage_timeout_seconds <= 0:
            raise ValueError("storage_timeout_seconds must be positive")
        if bool(self.cloudbase_env_id.strip()) != bool(self.cloudbase_api_key.strip()):
            raise ValueError("CloudBase environment ID and API key must be configured together")

    @property
    def max_request_body_bytes(self):
        return (
            self.max_txt_bytes
            + self.max_cover_bytes
            + self.multipart_overhead_bytes
        )

    @property
    def cloudbase_enabled(self):
        return bool(self.cloudbase_env_id and self.cloudbase_api_key)

    @classmethod
    def from_env(cls):
        return cls(
            work_root=_default_work_root(),
            max_txt_bytes=_env_int("TXT2EPUB_MAX_TXT_BYTES", 30 * MIB),
            max_cover_bytes=_env_int("TXT2EPUB_MAX_COVER_BYTES", 10 * MIB),
            max_cover_pixels=_env_int("TXT2EPUB_MAX_COVER_PIXELS", 40_000_000),
            max_chapters=_env_int("TXT2EPUB_MAX_CHAPTERS", 20_000),
            max_epub_bytes=_env_int("TXT2EPUB_MAX_EPUB_BYTES", 100 * MIB),
            max_preview_chapters=_env_int("TXT2EPUB_MAX_PREVIEW_CHAPTERS", 100),
            max_title_chars=_env_int("TXT2EPUB_MAX_TITLE_CHARS", 120),
            max_author_chars=_env_int("TXT2EPUB_MAX_AUTHOR_CHARS", 80),
            upload_chunk_bytes=_env_int("TXT2EPUB_UPLOAD_CHUNK_BYTES", 64 * 1024),
            response_chunk_bytes=_env_int(
                "TXT2EPUB_RESPONSE_CHUNK_BYTES", 256 * 1024
            ),
            multipart_overhead_bytes=_env_int(
                "TXT2EPUB_MULTIPART_OVERHEAD_BYTES", 256 * 1024
            ),
            max_concurrent_jobs=_env_int(
                "TXT2EPUB_MAX_CONCURRENT_JOBS", 1
            ),
            storage_timeout_seconds=_env_float(
                "TXT2EPUB_STORAGE_TIMEOUT_SECONDS", 120
            ),
            cloudbase_env_id=os.getenv("TXT2EPUB_CLOUDBASE_ENV_ID", "").strip(),
            cloudbase_api_key=os.getenv("TXT2EPUB_CLOUDBASE_API_KEY", "").strip(),
            enable_local_multipart=_env_bool("TXT2EPUB_ENABLE_LOCAL_MULTIPART", False),
            delete_inputs_after_success=_env_bool("TXT2EPUB_DELETE_INPUTS_AFTER_SUCCESS", False),
        )
