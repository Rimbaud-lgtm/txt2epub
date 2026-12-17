from contextlib import asynccontextmanager, suppress
import logging
from pathlib import Path
import threading
import time
import uuid
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException

from .cloudbase_storage import CloudBaseStorageAdapter, build_output_object_path
from .config import Settings
from .core_runtime import prepare_core_import_path, require_installed_chardet
from .errors import APIError, ErrorCode
from .files import (
    create_workspace,
    cover_suffix,
    safe_epub_download_name,
    safe_txt_name,
    stage_upload,
    validate_cover_file,
)
from .schemas import (
    AnalyzeResponse,
    AnalyzeStatistics,
    CloudAnalyzeRequest,
    CloudAnalyzeResponse,
    CloudConvertRequest,
    CloudConvertResponse,
    ErrorResponse,
    HealthResponse,
)
from .security import (
    Principal,
    get_authenticated_principal,
    require_trusted_principal,
)
from .storage import (
    StorageError,
    StorageObjectNotFound,
    StorageObjectTooLarge,
    StorageOwnershipError,
)

PROJECT_ROOT = prepare_core_import_path()
CHARDET_MODULE = require_installed_chardet(PROJECT_ROOT)

from .conversion_service import analyze_path, convert_path


logger = logging.getLogger("txt2epub.server")
SUPPORTED_ENCODINGS = {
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


def _error_payload(code, message):
    value = code.value if isinstance(code, ErrorCode) else str(code)
    model = ErrorResponse(code=value, message=message)
    return model.model_dump(mode="json", by_alias=True)


def _json_error(status_code, code, message):
    return JSONResponse(
        status_code=status_code,
        content=_error_payload(code, message),
    )


def _normalize_encoding(encoding):
    normalized = (encoding or "auto").strip().lower().replace("_", "-")
    if normalized not in SUPPORTED_ENCODINGS:
        raise APIError(
            ErrorCode.INVALID_REQUEST,
            "不支持该 TXT 编码选项",
            400,
        )
    return SUPPORTED_ENCODINGS[normalized]


class _JobLease:
    """Idempotent holder for one complete analyze/convert job slot."""

    def __init__(self, semaphore):
        self._semaphore = semaphore
        self._lock = threading.Lock()
        self._released = False

    def release(self):
        with self._lock:
            if self._released:
                return
            self._released = True
        self._semaphore.release()


class _ResponseFinalizer:
    """Cleanup a streamed response workspace and release its job slot once."""

    def __init__(self, workspace, lease):
        self._workspace = workspace
        self._lease = lease
        self._lock = threading.Lock()
        self._finished = False

    def __call__(self):
        with self._lock:
            if self._finished:
                return
            self._finished = True
        try:
            self._workspace.cleanup()
        finally:
            self._lease.release()


def _acquire_job_lease(semaphore):
    if not semaphore.acquire(blocking=False):
        raise APIError(
            ErrorCode.SERVICE_BUSY,
            "服务正在处理其他任务，请稍后重试",
            503,
        )
    return _JobLease(semaphore)


async def _close_uploads(file, cover=None):
    try:
        await file.close()
    finally:
        if cover is not None:
            await cover.close()


def _stream_epub(path, finalizer, chunk_bytes):
    try:
        with Path(path).open("rb") as source:
            while True:
                chunk = source.read(chunk_bytes)
                if not chunk:
                    break
                yield chunk
    finally:
        finalizer()


def _analyze_response(result, settings):
    return AnalyzeResponse(
        title=result.title,
        author=result.author,
        encoding=result.encoding,
        chapter_count=result.chapter_count,
        statistics=AnalyzeStatistics(
            total_lines=result.total_lines,
            total_words=result.total_words,
        ),
        chapter_titles=result.chapter_titles[
            : settings.max_preview_chapters
        ],
    )


def _require_storage_adapter(request):
    storage = request.app.state.storage_adapter
    if storage is None:
        raise APIError(
            ErrorCode.STORAGE_NOT_CONFIGURED,
            "云存储服务尚未配置",
            503,
        )
    return storage


def _download_cloud_object(storage, file_id, destination, owner_id, max_bytes):
    try:
        return storage.download_to_path(
            file_id,
            Path(destination),
            owner_id=owner_id,
            max_bytes=max_bytes,
        )
    except StorageOwnershipError as exc:
        raise APIError(
            ErrorCode.STORAGE_NOT_FOUND,
            "云存储文件不存在",
            404,
        ) from exc
    except StorageObjectTooLarge as exc:
        raise APIError(
            ErrorCode.FILE_TOO_LARGE,
            "云存储文件超过允许大小",
            413,
        ) from exc
    except StorageObjectNotFound as exc:
        raise APIError(
            ErrorCode.STORAGE_NOT_FOUND,
            "云存储文件不存在",
            404,
        ) from exc
    except StorageError as exc:
        raise APIError(
            ErrorCode.CLOUD_DOWNLOAD_FAILED,
            "云存储文件读取失败",
            502,
        ) from exc


def _upload_cloud_object(storage, source_path, owner_id, object_path):
    try:
        return storage.upload_from_path(
            Path(source_path),
            owner_id=owner_id,
            object_path=object_path,
            content_type="application/epub+zip",
        )
    except StorageError as exc:
        raise APIError(
            ErrorCode.CLOUD_UPLOAD_FAILED,
            "EPUB 上传云存储失败",
            502,
        ) from exc

def _cleanup_cloud_input(storage, file_id, owner_id, job_id, file_role):
    try:
        storage.delete_object(file_id, owner_id=owner_id)
    except StorageError as exc:
        logger.warning(
            "cloud_input_cleanup_failed job_id=%s file_role=%s error_type=%s",
            job_id,
            file_role,
            type(exc).__name__,
        )

def create_app(settings=None, storage_adapter=None, principal_resolver=None):
    active_settings = settings or Settings.from_env()
    if storage_adapter is None and active_settings.cloudbase_enabled:
        storage_adapter = CloudBaseStorageAdapter(
            env_id=active_settings.cloudbase_env_id,
            api_key=active_settings.cloudbase_api_key,
            timeout_seconds=active_settings.storage_timeout_seconds,
            download_chunk_bytes=active_settings.upload_chunk_bytes,
        )

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if storage_adapter is not None and hasattr(storage_adapter, "close"):
                storage_adapter.close()

    app = FastAPI(
        title="TXT2EPUB Local API",
        version="0.1.0",
        description="Local multipart and CloudBase storage adapters over the shared TXT2EPUB core.",
        lifespan=lifespan,
    )
    app.state.settings = active_settings
    app.state.storage_adapter = storage_adapter
    app.state.principal_resolver = principal_resolver or require_trusted_principal
    app.state.job_slots = threading.BoundedSemaphore(
        active_settings.max_concurrent_jobs
    )
    @app.middleware("http")
    async def request_metadata_and_body_limit(request: Request, call_next):
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        settings_for_request = request.app.state.settings
        local_api_path = request.url.path.rstrip("/") or "/"
        if (
            not settings_for_request.enable_local_multipart
            and local_api_path in {"/api/analyze", "/api/convert"}
        ):
            response = _json_error(
                404,
                ErrorCode.LOCAL_API_DISABLED,
                "本地 multipart 接口已关闭",
            )
            response.headers["X-Request-ID"] = request_id
            return response
        content_length = request.headers.get("content-length")
        if content_length is not None:
            with suppress(ValueError):
                if int(content_length) > settings_for_request.max_request_body_bytes:
                    response = _json_error(
                        413,
                        ErrorCode.FILE_TOO_LARGE,
                        "请求内容超过允许大小",
                    )
                    response.headers["X-Request-ID"] = request_id
                    return response
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError):
        logger.warning(
            "request_failed request_id=%s code=%s",
            getattr(request.state, "request_id", "unknown"),
            exc.code.value,
        )
        return _json_error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(request: Request, exc: RequestValidationError):
        logger.warning(
            "request_rejected request_id=%s code=%s",
            getattr(request.state, "request_id", "unknown"),
            ErrorCode.INVALID_REQUEST.value,
        )
        return _json_error(422, ErrorCode.INVALID_REQUEST, "请求参数无效")

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        message = "接口不存在" if exc.status_code == 404 else "请求无效"
        return _json_error(exc.status_code, ErrorCode.INVALID_REQUEST, message)

    @app.exception_handler(Exception)
    async def internal_error_handler(request: Request, exc: Exception):
        logger.error(
            "unhandled_request_error request_id=%s exception_type=%s",
            getattr(request.state, "request_id", "unknown"),
            type(exc).__name__,
        )
        return _json_error(
            500,
            ErrorCode.INTERNAL_ERROR,
            "服务器处理失败，请稍后重试",
        )

    @app.get("/health", response_model=HealthResponse)
    async def health():
        return HealthResponse()

    @app.post(
        "/api/analyze",
        response_model=AnalyzeResponse,
        responses={
            400: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            413: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def analyze_endpoint(
        request: Request,
        file: UploadFile = File(...),
        encoding: str = Form("auto"),
        purify: bool = Form(True),
    ):
        settings_for_request = request.app.state.settings
        lease = _acquire_job_lease(request.app.state.job_slots)
        workspace = None
        started = time.perf_counter()
        try:
            normalized_encoding = _normalize_encoding(encoding)
            workspace = create_workspace(settings_for_request)
            request.state.job_id = workspace.job_id
            source_name = safe_txt_name(file.filename)
            source_path = workspace.path / source_name
            file_size = await stage_upload(
                file,
                source_path,
                settings_for_request.max_txt_bytes,
                settings_for_request,
                ErrorCode.FILE_TOO_LARGE,
            )
            if file_size == 0:
                raise APIError(ErrorCode.TXT_EMPTY, "TXT 文件为空", 422)

            result = await run_in_threadpool(
                analyze_path,
                source_path,
                settings_for_request,
                purify=purify,
                encoding=normalized_encoding,
                preview_limit=settings_for_request.max_preview_chapters,
            )
            logger.info(
                "analyze_complete job_id=%s input_bytes=%s chapter_count=%s elapsed_ms=%s",
                workspace.job_id,
                file_size,
                result.chapter_count,
                int((time.perf_counter() - started) * 1000),
            )
            return _analyze_response(result, settings_for_request)
        except APIError:
            raise
        except OSError as exc:
            raise APIError(
                ErrorCode.INTERNAL_ERROR,
                "无法读取上传文件",
                500,
            ) from exc
        finally:
            try:
                await file.close()
            finally:
                if workspace is not None:
                    workspace.cleanup()
                lease.release()
    @app.post(
        "/api/convert",
        response_model=None,
        responses={
            200: {
                "content": {
                    "application/epub+zip": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
                "description": "Validated EPUB binary.",
            },
            400: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            413: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def convert_endpoint(
        request: Request,
        file: UploadFile = File(...),
        cover: UploadFile | None = File(default=None),
        title: str | None = Form(default=None),
        author: str | None = Form(default=None),
        encoding: str = Form("auto"),
        purify: bool = Form(True),
    ):
        settings_for_request = request.app.state.settings
        lease = _acquire_job_lease(request.app.state.job_slots)
        workspace = None
        response_owns_cleanup = False
        uploads_closed = False
        started = time.perf_counter()
        try:
            normalized_encoding = _normalize_encoding(encoding)
            workspace = create_workspace(settings_for_request)
            request.state.job_id = workspace.job_id
            source_name = safe_txt_name(file.filename)
            source_path = workspace.path / source_name
            file_size = await stage_upload(
                file,
                source_path,
                settings_for_request.max_txt_bytes,
                settings_for_request,
                ErrorCode.FILE_TOO_LARGE,
            )
            if file_size == 0:
                raise APIError(ErrorCode.TXT_EMPTY, "TXT 文件为空", 422)

            cover_path = None
            if cover is not None:
                suffix = cover_suffix(cover.filename)
                candidate = workspace.path / ("cover" + suffix)
                cover_size = await stage_upload(
                    cover,
                    candidate,
                    settings_for_request.max_cover_bytes,
                    settings_for_request,
                    ErrorCode.FILE_TOO_LARGE,
                )
                if cover_size == 0:
                    raise APIError(ErrorCode.COVER_INVALID, "封面文件为空", 422)
                await run_in_threadpool(validate_cover_file, candidate, suffix, settings_for_request.max_cover_pixels)
                cover_path = str(candidate)

            output_path = workspace.path / "output.epub"
            conversion = await run_in_threadpool(
                convert_path,
                source_path,
                output_path,
                settings_for_request,
                title=title,
                author=author,
                cover_path=cover_path,
                purify=purify,
                encoding=normalized_encoding,
            )
            result = conversion.result
            output_size = conversion.size_bytes
            output_name = safe_epub_download_name(
                title or result.title,
                source_path.stem,
            )
            logger.info(
                "convert_complete job_id=%s input_bytes=%s epub_bytes=%s chapter_count=%s encoding=%s elapsed_ms=%s",
                workspace.job_id,
                file_size,
                output_size,
                result.chapter_count,
                result.encoding,
                int((time.perf_counter() - started) * 1000),
            )

            await _close_uploads(file, cover)
            uploads_closed = True
            finalizer = _ResponseFinalizer(workspace, lease)
            response = StreamingResponse(
                _stream_epub(
                    output_path,
                    finalizer,
                    settings_for_request.response_chunk_bytes,
                ),
                media_type="application/epub+zip",
                headers={
                    "Content-Disposition": "attachment; filename*=UTF-8''{}".format(
                        quote(output_name)
                    ),
                    "X-Output-File-Size": str(output_size),
                    "X-Chapter-Count": str(result.chapter_count),
                    "X-Text-Encoding": result.encoding,
                },
                background=BackgroundTask(finalizer),
            )
            response_owns_cleanup = True
            return response
        except APIError:
            raise
        except OSError as exc:
            raise APIError(
                ErrorCode.INTERNAL_ERROR,
                "无法处理上传文件",
                500,
            ) from exc
        finally:
            if not response_owns_cleanup:
                try:
                    if not uploads_closed:
                        await _close_uploads(file, cover)
                finally:
                    if workspace is not None:
                        workspace.cleanup()
                    lease.release()


    @app.post(
        "/api/cloud/analyze",
        response_model=CloudAnalyzeResponse,
        responses={
            401: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            413: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
            502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def cloud_analyze_endpoint(
        request: Request,
        body: CloudAnalyzeRequest,
        principal: Principal = Depends(get_authenticated_principal),
    ):
        settings_for_request = request.app.state.settings
        storage = _require_storage_adapter(request)
        lease = _acquire_job_lease(request.app.state.job_slots)
        workspace = None
        started = time.perf_counter()
        try:
            normalized_encoding = _normalize_encoding(body.encoding)
            workspace = create_workspace(settings_for_request)
            request.state.job_id = workspace.job_id
            download_path = workspace.path / "cloud-source.part"
            stored = await run_in_threadpool(
                _download_cloud_object,
                storage,
                body.txt_file_id,
                download_path,
                principal.storage_owner_id,
                settings_for_request.max_txt_bytes,
            )
            if stored.size_bytes == 0:
                raise APIError(ErrorCode.TXT_EMPTY, "TXT 文件为空", 422)
            source_path = workspace.path / safe_txt_name(stored.filename)
            download_path.replace(source_path)

            result = await run_in_threadpool(
                analyze_path,
                source_path,
                settings_for_request,
                purify=body.purify,
                encoding=normalized_encoding,
                preview_limit=settings_for_request.max_preview_chapters,
            )
            logger.info(
                "cloud_analyze_complete job_id=%s input_bytes=%s chapter_count=%s elapsed_ms=%s",
                workspace.job_id,
                stored.size_bytes,
                result.chapter_count,
                int((time.perf_counter() - started) * 1000),
            )
            return CloudAnalyzeResponse(
                job_id=workspace.job_id,
                book=_analyze_response(result, settings_for_request),
            )
        except APIError:
            raise
        except OSError as exc:
            raise APIError(
                ErrorCode.INTERNAL_ERROR,
                "无法处理云存储文件",
                500,
            ) from exc
        finally:
            if workspace is not None:
                workspace.cleanup()
            lease.release()


    @app.post(
        "/api/cloud/convert",
        response_model=CloudConvertResponse,
        responses={
            400: {"model": ErrorResponse},
            401: {"model": ErrorResponse},
            404: {"model": ErrorResponse},
            413: {"model": ErrorResponse},
            422: {"model": ErrorResponse},
            500: {"model": ErrorResponse},
            502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def cloud_convert_endpoint(
        request: Request,
        body: CloudConvertRequest,
        principal: Principal = Depends(get_authenticated_principal),
    ):
        settings_for_request = request.app.state.settings
        storage = _require_storage_adapter(request)
        lease = _acquire_job_lease(request.app.state.job_slots)
        workspace = None
        started = time.perf_counter()
        try:
            normalized_encoding = _normalize_encoding(body.encoding)
            workspace = create_workspace(settings_for_request)
            request.state.job_id = workspace.job_id

            txt_download_path = workspace.path / "cloud-source.part"
            stored_txt = await run_in_threadpool(
                _download_cloud_object,
                storage,
                body.txt_file_id,
                txt_download_path,
                principal.storage_owner_id,
                settings_for_request.max_txt_bytes,
            )
            if stored_txt.size_bytes == 0:
                raise APIError(ErrorCode.TXT_EMPTY, "TXT 文件为空", 422)
            source_path = workspace.path / safe_txt_name(stored_txt.filename)
            txt_download_path.replace(source_path)

            cover_path = None
            if body.cover_file_id:
                cover_download_path = workspace.path / "cloud-cover.part"
                stored_cover = await run_in_threadpool(
                    _download_cloud_object,
                    storage,
                    body.cover_file_id,
                    cover_download_path,
                    principal.storage_owner_id,
                    settings_for_request.max_cover_bytes,
                )
                if stored_cover.size_bytes == 0:
                    raise APIError(ErrorCode.COVER_INVALID, "封面文件为空", 422)
                suffix = cover_suffix(stored_cover.filename)
                cover_path_object = workspace.path / ("cover" + suffix)
                cover_download_path.replace(cover_path_object)
                await run_in_threadpool(validate_cover_file, cover_path_object, suffix, settings_for_request.max_cover_pixels)
                cover_path = str(cover_path_object)

            output_path = workspace.path / "output.epub"
            conversion = await run_in_threadpool(
                convert_path,
                source_path,
                output_path,
                settings_for_request,
                title=body.title,
                author=body.author,
                cover_path=cover_path,
                purify=body.purify,
                encoding=normalized_encoding,
            )
            result = conversion.result
            output_name = safe_epub_download_name(
                body.title or result.title,
                source_path.stem,
            )
            object_path = build_output_object_path(
                principal.storage_owner_id,
                workspace.job_id,
            )
            output_file_id = await run_in_threadpool(
                _upload_cloud_object,
                storage,
                output_path,
                principal.storage_owner_id,
                object_path,
            )
            if settings_for_request.delete_inputs_after_success:
                await run_in_threadpool(
                    _cleanup_cloud_input,
                    storage,
                    body.txt_file_id,
                    principal.storage_owner_id,
                    workspace.job_id,
                    "txt",
                )
                if body.cover_file_id:
                    await run_in_threadpool(
                        _cleanup_cloud_input,
                        storage,
                        body.cover_file_id,
                        principal.storage_owner_id,
                        workspace.job_id,
                        "cover",
                    )
            logger.info(
                "cloud_convert_complete job_id=%s input_bytes=%s epub_bytes=%s chapter_count=%s encoding=%s elapsed_ms=%s",
                workspace.job_id,
                stored_txt.size_bytes,
                conversion.size_bytes,
                result.chapter_count,
                result.encoding,
                int((time.perf_counter() - started) * 1000),
            )
            return CloudConvertResponse(
                job_id=workspace.job_id,
                output_file_id=output_file_id,
                output_file_name=output_name,
                output_file_size=conversion.size_bytes,
                chapter_count=result.chapter_count,
                encoding=result.encoding,
            )
        except APIError:
            raise
        except OSError as exc:
            raise APIError(
                ErrorCode.INTERNAL_ERROR,
                "无法处理云存储文件",
                500,
            ) from exc
        finally:
            if workspace is not None:
                workspace.cleanup()
            lease.release()
    return app


app = create_app()
