"""Asynchronous task shell around the synchronous conversion handler.

The caller never sees this function's return value: in async execution mode the
platform replies with a RequestId and discards whatever the code returns. Every
task therefore persists its outcome to cloud storage as a small JSON record under
``users/{owner}/outputs/{taskId}.task.json``, and the client reads that record
back through the synchronous function's read-only ``task_status`` action.

No conversion behaviour is reimplemented here. The whole job is delegated to the
existing ``handle_event`` entry point, so the two functions cannot drift apart.
"""
import json
import os
import tempfile
from pathlib import Path

from handler import (
    APIError,
    ErrorCode,
    _error,
    _require_open_id,
    _storage_from_environment,
    build_task_object_path,
    function_settings,
    handle_event,
    logger,
)

_INTERNAL_ERROR_MESSAGE = "服务器处理失败，请稍后重试"


def write_task_record(storage, owner_id, task_id, payload):
    """Persist one task record and return its CloudBase file ID."""
    handle, temporary = tempfile.mkstemp(suffix=".json")
    os.close(handle)
    path = Path(temporary)
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return storage.upload_from_path(
            path,
            owner_id=owner_id,
            object_path=build_task_object_path(owner_id, task_id),
            content_type="application/json",
        )
    finally:
        path.unlink(missing_ok=True)


def _record_running(storage, owner_id, task_id):
    """Best effort: a missing "running" marker must not abort the conversion."""
    try:
        write_task_record(storage, owner_id, task_id, {"status": "running"})
    except Exception as exc:
        logger.warning(
            "async_task_running_marker_failed exception_type=%s",
            type(exc).__name__,
        )


def _record_failure(storage, owner_id, task_id, code, message):
    """Best effort: the instance is already failing, so never raise from here."""
    try:
        write_task_record(
            storage,
            owner_id,
            task_id,
            {"status": "failed", "error": {"code": code, "message": message}},
        )
    except Exception as exc:
        logger.warning(
            "async_task_failure_record_failed exception_type=%s",
            type(exc).__name__,
        )


def run_task(event, context=None, *, storage=None, storage_factory=None, settings=None):
    """Execute one asynchronous task and persist its outcome.

    Returns the persisted payload so tests can assert on it directly; the platform
    ignores the value.
    """
    if not isinstance(event, dict):
        return _error(ErrorCode.INVALID_REQUEST, "请求参数无效")

    try:
        owner_id = _require_open_id(event)
    except APIError as exc:
        return _error(exc.code, exc.message)

    task_id = event.get("taskId")
    try:
        build_task_object_path(owner_id, task_id)
    except (TypeError, ValueError):
        return _error(ErrorCode.INVALID_REQUEST, "任务标识无效")

    owned_storage = False
    if storage is None:
        factory = storage_factory or _storage_from_environment
        try:
            storage = factory()
        except (TypeError, ValueError):
            return _error(ErrorCode.STORAGE_NOT_CONFIGURED, "云存储服务尚未配置")
        owned_storage = True

    try:
        _record_running(storage, owner_id, task_id)
        result = handle_event(
            event,
            context,
            storage=storage,
            settings=settings or function_settings(),
        )
        if isinstance(result, dict) and result.get("success"):
            payload = {"status": "success", "result": result}
        else:
            error = result.get("error") if isinstance(result, dict) else None
            payload = {"status": "failed", "error": error}
        write_task_record(storage, owner_id, task_id, payload)
        return payload
    except Exception as exc:
        logger.error("async_task_failed exception_type=%s", type(exc).__name__)
        _record_failure(
            storage,
            owner_id,
            task_id,
            ErrorCode.INTERNAL_ERROR.value,
            _INTERNAL_ERROR_MESSAGE,
        )
        return {"status": "failed"}
    finally:
        if owned_storage:
            try:
                storage.close()
            except Exception as exc:
                logger.warning(
                    "async_task_storage_close_failed exception_type=%s",
                    type(exc).__name__,
                )
