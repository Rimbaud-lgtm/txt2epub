"""task_status is the client's polling entry point and must stay read-only."""
import json
from pathlib import Path

import pytest

import handler

TASK_ID = "0123456789abcdef0123456789abcdef"
OWNER = "openid0001"


class FakeStorage:
    """Read-only stand-in: deliberately has no upload method."""

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.downloads = []

    def download_to_path(self, file_id, destination, *, owner_id, max_bytes):
        self.downloads.append(file_id)
        if file_id not in self.objects:
            raise handler.StorageObjectNotFound("missing")
        Path(destination).write_bytes(self.objects[file_id])
        return file_id


def _record_file_id(body):
    return handler.build_task_file_id(
        handler.build_task_object_path(OWNER, TASK_ID)
    )


def _run(storage, tmp_path, **extra):
    event = {"action": "task_status", "taskId": TASK_ID,
             "userInfo": {"openId": OWNER}}
    event.update(extra)
    return handler.handle_event(
        event,
        None,
        storage=storage,
        settings=handler.function_settings(work_root=tmp_path),
    )


def test_object_path_stays_inside_the_callers_outputs_scope():
    path = handler.build_task_object_path(OWNER, TASK_ID)
    assert path == "users/{}/outputs/{}.task.json".format(OWNER, TASK_ID)


def test_invalid_task_id_is_rejected(tmp_path):
    result = _run(FakeStorage(), tmp_path, taskId="../../etc/passwd")
    assert result["success"] is False
    assert result["error"]["code"] == handler.ErrorCode.INVALID_REQUEST.value


def test_missing_record_reads_as_pending(monkeypatch, tmp_path):
    monkeypatch.setenv("TCB_ENV", "test-env")
    result = _run(FakeStorage(), tmp_path)
    assert result == {"success": True, "task": {"status": "pending"}}


def test_success_record_is_returned_verbatim(monkeypatch, tmp_path):
    monkeypatch.setenv("TCB_ENV", "test-env")
    body = json.dumps(
        {"status": "success", "result": {"success": True, "jobId": "job-1"}}
    ).encode("utf-8")
    storage = FakeStorage({_record_file_id(body): body})
    result = _run(storage, tmp_path)
    assert result["task"]["status"] == "success"
    assert result["task"]["result"]["jobId"] == "job-1"
    assert storage.downloads == [_record_file_id(body)]


def test_failed_record_is_returned_verbatim(monkeypatch, tmp_path):
    monkeypatch.setenv("TCB_ENV", "test-env")
    body = json.dumps(
        {"status": "failed", "error": {"code": "TXT_EMPTY", "message": "x"}}
    ).encode("utf-8")
    storage = FakeStorage({_record_file_id(body): body})
    result = _run(storage, tmp_path)
    assert result["task"]["status"] == "failed"
    assert result["task"]["error"]["code"] == "TXT_EMPTY"


def test_empty_record_reads_as_pending(monkeypatch, tmp_path):
    """A zero-byte record is what a partially written upload looks like, and the
    adapter reports it through the same not-found path, so polling continues."""
    monkeypatch.setenv("TCB_ENV", "test-env")
    storage = FakeStorage({_record_file_id(b""): b""})
    assert _run(storage, tmp_path) == {"success": True, "task": {"status": "pending"}}


def test_corrupt_record_is_reported_as_internal_error(monkeypatch, tmp_path):
    monkeypatch.setenv("TCB_ENV", "test-env")
    body = b"{not json"
    storage = FakeStorage({_record_file_id(body): body})
    result = _run(storage, tmp_path)
    assert result["success"] is False
    assert result["error"]["code"] == handler.ErrorCode.INTERNAL_ERROR.value


def test_non_object_record_is_reported_as_internal_error(monkeypatch, tmp_path):
    monkeypatch.setenv("TCB_ENV", "test-env")
    body = b"[1, 2, 3]"
    storage = FakeStorage({_record_file_id(body): body})
    result = _run(storage, tmp_path)
    assert result["success"] is False
    assert result["error"]["code"] == handler.ErrorCode.INTERNAL_ERROR.value


def test_unexpected_storage_failure_is_not_swallowed(monkeypatch, tmp_path):
    monkeypatch.setenv("TCB_ENV", "test-env")

    class Broken(FakeStorage):
        def download_to_path(self, file_id, destination, *, owner_id, max_bytes):
            raise handler.StorageError("boom")

    result = _run(Broken(), tmp_path)
    assert result["success"] is False
    assert result["error"]["code"] == handler.ErrorCode.CLOUD_DOWNLOAD_FAILED.value
