"""CloudBase ordinary event-function actions, shared Core, and sanitized errors."""
import json
import logging
import os
import re
import time
from pathlib import Path

from server.app.cloudbase_storage import (
    CloudBaseStorageAdapter,
    build_output_object_path,
)
from server.app.config import Settings
from server.app.conversion_service import analyze_path, convert_path
from server.app.errors import APIError, ErrorCode
from server.app.files import (
    create_workspace,
    cover_suffix,
    safe_epub_download_name,
    safe_txt_name,
    validate_cover_file,
)
from server.app.storage import (
    StorageError,
    StorageObjectNotFound,
    StorageObjectTooLarge,
)
from server.app.storage_auth import (
    BearerApiKeyAuthorizationProvider,
    TencentV3AuthorizationProvider,
)
from server.app.storage_identity import validate_storage_owner_id


logger = logging.getLogger("txt2epub.function")
# The CloudBase Python runtime captures the process streams but leaves the root
# logger at its WARNING default and attaches no handler to ours, so every
# logger.info() call was silently dropped and never reached the console log view.
# Attach an explicit stream handler at INFO so the timing probes and the session
# diagnostics are actually visible. Guarded so repeated imports cannot stack
# duplicate handlers. No business behaviour is affected: only log emission.
if not any(isinstance(_h, logging.StreamHandler) for _h in logger.handlers):
    _log_handler = logging.StreamHandler()
    _log_handler.setLevel(logging.INFO)
    _log_handler.setFormatter(
        logging.Formatter("%(levelname)s %(name)s %(message)s")
    )
    logger.addHandler(_log_handler)
logger.setLevel(logging.INFO)
_PREVIEW_LIMIT = 100
_TASK_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_TASK_RECORD_BYTES = 256 * 1024
_SAFE_PROVIDER_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_SUPPORTED_ENCODINGS = {
    "auto": "auto",
    "utf-8": "utf-8",
    "utf8": "utf-8",
    "utf-8-sig": "utf-8-sig",
    "gbk": "gbk",
    "gb2312": "gb18030",
    "gb18030": "gb18030",
    "big5": "big5",
    "utf-16": "utf-16",
    "utf-32": "utf-32",
}


def function_settings(work_root=None):
    """Return the shared service limits with the event-function /tmp root."""
    root = Path(work_root) if work_root is not None else Path("/tmp/txt2epub")
    return Settings(work_root=root)


def build_task_object_path(owner_id, task_id):
    """Return the storage object path of one asynchronous task record.

    The path stays inside the caller's own ``outputs`` scope so the storage
    adapter's ownership guard accepts it unchanged.
    """
    validate_storage_owner_id(owner_id)
    if not isinstance(task_id, str) or not _TASK_ID_RE.fullmatch(task_id):
        raise ValueError("task id must be a client-generated UUID hex value")
    return "users/{}/outputs/{}.task.json".format(owner_id, task_id)


def _runtime_env_id(environ=None):
    environ = os.environ if environ is None else environ
    env_id = (environ.get("TCB_ENV") or "").strip()
    if not env_id:
        env_id = (environ.get("TXT2EPUB_CLOUDBASE_ENV_ID") or "").strip()
    if not env_id:
        raise APIError(ErrorCode.STORAGE_NOT_CONFIGURED, "云存储服务尚未配置", 503)
    return env_id


def build_task_file_id(object_path):
    """Return the CloudBase file ID of an object in the current environment.

    A bare ``cloud://<env-id>/<object-path>`` is accepted by the adapter's file ID
    parser, so the bucket name never has to be known here.
    """
    if not isinstance(object_path, str) or not object_path:
        raise ValueError("object path is required")
    return "cloud://{}/{}".format(_runtime_env_id(), object_path)


def _error(code, message):
    value = code.value if isinstance(code, ErrorCode) else str(code)
    return {"success": False, "error": {"code": value, "message": message}}


def _require_open_id(event):
    user_info = event.get("userInfo")
    if not isinstance(user_info, dict):
        raise APIError(ErrorCode.AUTH_REQUIRED, "请通过微信小程序完成身份认证", 401)
    open_id = user_info.get("openId")
    try:
        validate_storage_owner_id(open_id)
    except (TypeError, ValueError):
        raise APIError(ErrorCode.AUTH_REQUIRED, "请通过微信小程序完成身份认证", 401)
    return open_id


def _normalize_encoding(value):
    if value is None:
        value = "auto"
    if not isinstance(value, str):
        raise APIError(ErrorCode.INVALID_REQUEST, "TXT 编码选项无效", 400)
    normalized = value.strip().lower().replace("_", "-")
    if normalized not in _SUPPORTED_ENCODINGS:
        raise APIError(ErrorCode.INVALID_REQUEST, "不支持该 TXT 编码选项", 400)
    return _SUPPORTED_ENCODINGS[normalized]


def _require_bool(value, name, default):
    if value is None:
        return default
    if not isinstance(value, bool):
        raise APIError(ErrorCode.INVALID_REQUEST, "{} 参数无效".format(name), 400)
    return value


def _required_file_id(event, key, required=True):
    value = event.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value:
        raise APIError(ErrorCode.INVALID_REQUEST, "云存储文件 ID 无效", 400)
    return value


def _log_storage_api_diagnostic(operation, exc):
    raw_code = getattr(exc, "provider_code", None)
    raw_request_id = getattr(exc, "request_id", None)
    provider_code = (
        raw_code
        if isinstance(raw_code, str) and _SAFE_PROVIDER_CODE_RE.fullmatch(raw_code)
        else None
    )
    request_id = (
        raw_request_id
        if isinstance(raw_request_id, str) and _SAFE_REQUEST_ID_RE.fullmatch(raw_request_id)
        else None
    )
    if provider_code or request_id:
        logger.warning(
            "storage_api_failure operation=%s provider_code=%s request_id=%s",
            operation,
            provider_code or "unknown",
            request_id or "unknown",
        )

def _map_download_error(exc):
    if isinstance(exc, StorageObjectTooLarge):
        return APIError(ErrorCode.FILE_TOO_LARGE, "云存储文件超过允许大小", 413)
    if isinstance(exc, StorageObjectNotFound):
        return APIError(ErrorCode.STORAGE_NOT_FOUND, "云存储文件不存在", 404)
    if isinstance(exc, StorageError):
        return APIError(ErrorCode.CLOUD_DOWNLOAD_FAILED, "云存储文件读取失败", 502)
    raise exc


def _download(storage, file_id, destination, owner_id, max_bytes, empty_code=ErrorCode.TXT_EMPTY):
    try:
        stored = storage.download_to_path(
            file_id,
            destination,
            owner_id=owner_id,
            max_bytes=max_bytes,
        )
    except StorageError as exc:
        _log_storage_api_diagnostic("download", exc)
        raise _map_download_error(exc) from exc
    path = Path(destination)
    try:
        size_bytes = path.stat().st_size
    except OSError as exc:
        raise APIError(ErrorCode.CLOUD_DOWNLOAD_FAILED, "云存储文件读取失败", 502) from exc
    if size_bytes > max_bytes:
        path.unlink(missing_ok=True)
        raise APIError(ErrorCode.FILE_TOO_LARGE, "云存储文件超过允许大小", 413)
    if size_bytes == 0:
        raise APIError(empty_code, "上传文件为空或已损坏", 422)
    return stored, size_bytes


def _upload(storage, source_path, owner_id, object_path):
    try:
        return storage.upload_from_path(
            source_path,
            owner_id=owner_id,
            object_path=object_path,
            content_type="application/epub+zip",
        )
    except StorageError as exc:
        _log_storage_api_diagnostic("upload", exc)
        raise APIError(ErrorCode.CLOUD_UPLOAD_FAILED, "EPUB 上传云存储失败", 502) from exc


_PHASE_TIMINGS = {}


def _timings_requested(event):
    return isinstance(event, dict) and event.get("timings") is True


def _analyze(event, owner_id, storage, settings):
    file_id = _required_file_id(event, "txtFileID")
    encoding = _normalize_encoding(event.get("encoding", "auto"))
    purify = _require_bool(event.get("purify"), "purify", True)
    workspace = create_workspace(settings)
    try:
        source_name = safe_txt_name(file_id.rsplit("/", 1)[-1])
        source_path = workspace.path / source_name
        _phase_start = time.perf_counter()
        _download(storage, file_id, source_path, owner_id, settings.max_txt_bytes)
        _downloaded_at = time.perf_counter()
        result = analyze_path(
            source_path,
            settings,
            purify=purify,
            encoding=encoding,
            preview_limit=min(_PREVIEW_LIMIT, settings.max_preview_chapters),
        )
        _parsed_at = time.perf_counter()
        _PHASE_TIMINGS.update(
            downloadMs=round((_downloaded_at - _phase_start) * 1000.0, 1),
            parseMs=round((_parsed_at - _downloaded_at) * 1000.0, 1),
            actionTotalMs=round((_parsed_at - _phase_start) * 1000.0, 1),
            txtBytes=source_path.stat().st_size if source_path.exists() else -1,
        )
        # Timing probes only: these exist to show which phase consumes the 3 second
        # budget. The function is killed at the limit, so each phase logs as soon as
        # it finishes and whatever completed before the kill stays in the log stream.
        logger.info(
            "function_analyze_timing download_ms=%.1f parse_ms=%.1f total_ms=%.1f "
            "txt_bytes=%s chapter_count=%s",
            (_downloaded_at - _phase_start) * 1000.0,
            (_parsed_at - _downloaded_at) * 1000.0,
            (_parsed_at - _phase_start) * 1000.0,
            source_path.stat().st_size if source_path.exists() else -1,
            result.chapter_count,
        )
        return {
            "success": True,
            "title": result.title,
            "author": result.author,
            "encoding": result.encoding,
            "chapterCount": result.chapter_count,
            "statistics": {
                "totalLines": result.total_lines,
                "totalWords": result.total_words,
            },
            "chapterTitles": list(result.chapter_titles[:_PREVIEW_LIMIT]),
        }
    finally:
        workspace.cleanup()


def _convert(event, owner_id, storage, settings):
    txt_file_id = _required_file_id(event, "txtFileID")
    cover_file_id = _required_file_id(event, "coverFileID", required=False)
    title = event.get("title")
    author = event.get("author")
    if title is not None and not isinstance(title, str):
        raise APIError(ErrorCode.INVALID_REQUEST, "书名参数无效", 400)
    if author is not None and not isinstance(author, str):
        raise APIError(ErrorCode.INVALID_REQUEST, "作者参数无效", 400)
    encoding = _normalize_encoding(event.get("encoding", "auto"))
    purify = _require_bool(event.get("purify"), "purify", True)

    workspace = create_workspace(settings)
    try:
        source_name = safe_txt_name(txt_file_id.rsplit("/", 1)[-1])
        source_path = workspace.path / source_name
        _phase_start = time.perf_counter()
        _stored_txt, _txt_size = _download(
            storage,
            txt_file_id,
            source_path,
            owner_id,
            settings.max_txt_bytes,
        )
        _downloaded_at = time.perf_counter()

        cover_path = None
        if cover_file_id is not None:
            cover_name = cover_file_id.rsplit("/", 1)[-1]
            suffix = cover_suffix(cover_name)
            local_cover = workspace.path / ("cover" + suffix)
            _download(
                storage,
                cover_file_id,
                local_cover,
                owner_id,
                settings.max_cover_bytes,
                empty_code=ErrorCode.COVER_INVALID,
            )
            validate_cover_file(
                local_cover,
                suffix,
                settings.max_cover_pixels,
            )
            cover_path = local_cover
        _cover_at = time.perf_counter()

        output_path = workspace.path / "output.epub"
        conversion = convert_path(
            source_path,
            output_path,
            settings,
            title=title,
            author=author,
            cover_path=cover_path,
            purify=purify,
            encoding=encoding,
        )
        _converted_at = time.perf_counter()
        output_name = safe_epub_download_name(
            conversion.result.title,
            Path(source_name).stem,
        )
        object_path = build_output_object_path(owner_id, workspace.job_id)
        output_file_id = _upload(storage, output_path, owner_id, object_path)
        _PHASE_TIMINGS.update(
            downloadMs=round((_downloaded_at - _phase_start) * 1000.0, 1),
            coverMs=round((_cover_at - _downloaded_at) * 1000.0, 1),
            convertMs=round((_converted_at - _cover_at) * 1000.0, 1),
            uploadMs=round((time.perf_counter() - _converted_at) * 1000.0, 1),
            actionTotalMs=round((time.perf_counter() - _phase_start) * 1000.0, 1),
            txtBytes=_txt_size,
            epubBytes=conversion.size_bytes,
        )
        return {
            "success": True,
            "jobId": workspace.job_id,
            "outputFileID": output_file_id,
            "outputFileName": output_name,
            "outputFileSize": conversion.size_bytes,
            "chapterCount": conversion.result.chapter_count,
            "encoding": conversion.result.encoding,
        }
    finally:
        workspace.cleanup()


def _task_status(event, owner_id, storage, settings):
    """Read back one asynchronous task record.

    Read-only by design: it never writes, so it cannot interfere with the
    asynchronous function that owns the record. A missing record means the task
    has not been picked up yet and the client should keep polling.
    """
    task_id = event.get("taskId")
    try:
        object_path = build_task_object_path(owner_id, task_id)
    except (TypeError, ValueError):
        raise APIError(ErrorCode.INVALID_REQUEST, "任务标识无效", 400)

    workspace = create_workspace(settings)
    try:
        target = workspace.path / "task.json"
        try:
            _download(
                storage,
                build_task_file_id(object_path),
                target,
                owner_id,
                _TASK_RECORD_BYTES,
                empty_code=ErrorCode.STORAGE_NOT_FOUND,
            )
        except APIError as exc:
            code = exc.code.value if isinstance(exc.code, ErrorCode) else str(exc.code)
            if code == ErrorCode.STORAGE_NOT_FOUND.value:
                return {"success": True, "task": {"status": "pending"}}
            raise
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise APIError(ErrorCode.INTERNAL_ERROR, "任务状态读取失败", 500)
        if not isinstance(payload, dict):
            raise APIError(ErrorCode.INTERNAL_ERROR, "任务状态读取失败", 500)
        return {"success": True, "task": payload}
    finally:
        workspace.cleanup()


def _storage_from_environment(environ=None):
    environ = os.environ if environ is None else environ
    runtime_env_id = (environ.get("TCB_ENV") or "").strip()
    configured_env_id = (environ.get("TXT2EPUB_CLOUDBASE_ENV_ID") or "").strip()
    if runtime_env_id and configured_env_id and runtime_env_id != configured_env_id:
        raise ValueError("CloudBase environment ID does not match the function runtime")
    env_id = runtime_env_id or configured_env_id
    if not env_id:
        raise ValueError("CloudBase environment is not configured")

    secret_id = environ.get("TENCENTCLOUD_SECRETID")
    secret_key = environ.get("TENCENTCLOUD_SECRETKEY")
    session_token = environ.get("TENCENTCLOUD_SESSIONTOKEN")
    temporary_values = (secret_id, secret_key, session_token)
    if any(temporary_values):
        if not all(temporary_values):
            raise ValueError("CloudBase temporary credentials are incomplete")
        authorization_provider = TencentV3AuthorizationProvider(
            secret_id,
            secret_key,
            session_token,
        )
    else:
        api_key = (
            environ.get("TXT2EPUB_CLOUDBASE_API_KEY")
            or environ.get("CLOUDBASE_APIKEY")
        )
        if not api_key:
            raise ValueError("CloudBase Storage authorization is not configured")
        authorization_provider = BearerApiKeyAuthorizationProvider(api_key)

    return CloudBaseStorageAdapter(
        env_id,
        timeout_seconds=25,
        authorization_provider=authorization_provider,
    )


def _runtime_credential_presence(environ=None):
    environ = os.environ if environ is None else environ
    names = (
        "TCB_ENV",
        "TENCENTCLOUD_SECRETID",
        "TENCENTCLOUD_SECRETKEY",
        "TENCENTCLOUD_SESSIONTOKEN",
    )
    return tuple(
        "present" if (environ.get(name) or "").strip() else "missing"
        for name in names
    )

def handle_event(
    event,
    context=None,
    *,
    storage=None,
    storage_factory=None,
    settings=None,
):
    """Handle a CloudBase event with injectable storage for local tests."""
    owned_storage = False
    workspace_settings = settings or function_settings()
    try:
        if not isinstance(event, dict):
            raise APIError(ErrorCode.INVALID_REQUEST, "请求参数无效", 400)
        entry_at = time.perf_counter()
        _PHASE_TIMINGS.clear()
        action = event.get("action")
        if action not in {"session", "analyze", "convert", "task_status"}:
            raise APIError(ErrorCode.INVALID_REQUEST, "不支持的操作", 400)

        owner_id = _require_open_id(event)
        if action == "session":
            flags = _runtime_credential_presence()
            logger.info(
                "function_session_success openid_present=present "
                "TCB_ENV=%s TENCENTCLOUD_SECRETID=%s "
                "TENCENTCLOUD_SECRETKEY=%s TENCENTCLOUD_SESSIONTOKEN=%s",
                *flags
            )
            return {"success": True, "ownerId": owner_id}

        if storage is None:
            factory = storage_factory or _storage_from_environment
            try:
                storage = factory()
            except (TypeError, ValueError):
                raise APIError(
                    ErrorCode.STORAGE_NOT_CONFIGURED,
                    "云存储服务尚未配置",
                    503,
                )
            owned_storage = True

        dispatch_at = time.perf_counter()
        if action == "analyze":
            payload = _analyze(event, owner_id, storage, workspace_settings)
        elif action == "task_status":
            payload = _task_status(event, owner_id, storage, workspace_settings)
        else:
            payload = _convert(event, owner_id, storage, workspace_settings)
        if (
            _timings_requested(event)
            and isinstance(payload, dict)
            and payload.get("success") is True
            and _PHASE_TIMINGS
        ):
            payload["timings"] = dict(_PHASE_TIMINGS)
            payload["timings"]["entryMs"] = round((dispatch_at - entry_at) * 1000.0, 1)
            payload["timings"]["functionTotalMs"] = round(
                (time.perf_counter() - entry_at) * 1000.0, 1
            )
        return payload
    except APIError as exc:
        return _error(exc.code, exc.message)
    except Exception as exc:
        logger.error(
            "function_unhandled action=%s exception_type=%s",
            event.get("action") if isinstance(event, dict) else "unknown",
            type(exc).__name__,
        )
        return _error(ErrorCode.INTERNAL_ERROR, "服务器处理失败，请稍后重试")
    finally:
        if owned_storage and storage is not None:
            try:
                storage.close()
            except Exception as exc:
                logger.warning(
                    "function_storage_close_failed exception_type=%s",
                    type(exc).__name__,
                )
