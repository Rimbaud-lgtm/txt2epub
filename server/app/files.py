"""Per-request workspace management, bounded uploads, and input validation."""
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import shutil
import uuid
import warnings

from PIL import Image, UnidentifiedImageError

from .config import Settings
from .errors import APIError, ErrorCode


@dataclass(frozen=True)
class JobWorkspace:
    job_id: str
    path: Path

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


def create_workspace(settings: Settings) -> JobWorkspace:
    settings.work_root.mkdir(parents=True, exist_ok=True)
    job_id = uuid.uuid4().hex
    path = settings.work_root / job_id
    path.mkdir(parents=False, exist_ok=False)
    return JobWorkspace(job_id=job_id, path=path)


def _safe_upload_name(filename, required_suffix):
    raw = (filename or "").replace("\\", "/")
    basename = PurePosixPath(raw).name
    candidate = Path(basename)
    if candidate.suffix.lower() != required_suffix:
        raise APIError(
            ErrorCode.INVALID_REQUEST,
            "请选择有效的 {} 文件".format(required_suffix.upper()),
            400,
        )
    stem = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "_", candidate.stem).strip(" .")
    return (stem[:100] or "source") + required_suffix


def safe_txt_name(filename):
    return _safe_upload_name(filename, ".txt")


def cover_suffix(filename):
    raw = (filename or "").replace("\\", "/")
    suffix = PurePosixPath(raw).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png"}:
        raise APIError(
            ErrorCode.COVER_INVALID,
            "封面仅支持 JPEG 或 PNG 图片",
            422,
        )
    return suffix


async def stage_upload(upload, destination, max_bytes, settings, too_large_code):
    written = 0
    with Path(destination).open("wb") as output:
        while True:
            chunk = await upload.read(settings.upload_chunk_bytes)
            if not chunk:
                break
            written += len(chunk)
            if written > max_bytes:
                raise APIError(
                    too_large_code,
                    "上传文件超过允许大小",
                    413,
                )
            output.write(chunk)
    return written


def validate_cover_file(path, suffix, max_pixels=40_000_000):
    expected_format = "PNG" if suffix.lower() == ".png" else "JPEG"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                if image.format != expected_format:
                    raise ValueError("cover format does not match extension")
                width, height = image.size
                if width <= 0 or height <= 0 or width * height > max_pixels:
                    raise ValueError("cover dimensions exceed the configured limit")
                image.verify()
            # verify() checks the container; load() forces complete pixel decoding.
            with Image.open(path) as image:
                if image.format != expected_format:
                    raise ValueError("cover format changed during decoding")
                image.load()
    except APIError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        ValueError,
    ) as exc:
        raise APIError(
            ErrorCode.COVER_INVALID,
            "封面内容与文件类型不匹配或文件已损坏",
            422,
        ) from exc


def safe_epub_download_name(title, source_stem):
    raw = (title or source_stem or "book").strip()
    safe = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "_", raw).strip(" .")
    return (safe[:100] or "book") + ".epub"
