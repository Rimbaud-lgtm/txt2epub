"""Every asynchronous task must leave exactly one authoritative outcome record."""
import json
from pathlib import Path

import async_task
from handler import ErrorCode

TASK_ID = "0123456789abcdef0123456789abcdef"
EVENT = {
    "action": "convert",
    "taskId": TASK_ID,
    "userInfo": {"openId": "openid0001"},
}


class FakeStorage:
    """Replays uploads in order and can be told to fail on chosen call numbers."""

    def __init__(self, fail_on=()):
        self.uploads = []
        self.closed = False
        self.attempts = 0
        self._fail_on = tuple(fail_on)

    def upload_from_path(self, source_path, *, owner_id, object_path, content_type):
        self.attempts += 1
        if self.attempts in self._fail_on:
            raise RuntimeError("upload failed")
        body = json.loads(Path(source_path).read_text(encoding="utf-8"))
        file_id = "cloud://test-env/{}".format(object_path)
        self.uploads.append(
            {
                "owner_id": owner_id,
                "object_path": object_path,
                "content_type": content_type,
                "body": body,
                "file_id": file_id,
            }
        )
        return file_id

    def close(self):
        self.closed = True


def _stub(monkeypatch, result):
    monkeypatch.setattr(async_task, "handle_event", lambda *a, **k: result)


def test_success_writes_running_then_result(monkeypatch):
    storage = FakeStorage()
    _stub(monkeypatch, {"success": True, "jobId": "job-1"})
    payload = async_task.run_task(EVENT, None, storage=storage)
    assert payload["status"] == "success"
    assert [item["body"]["status"] for item in storage.uploads] == ["running", "success"]
    assert storage.uploads[1]["body"]["result"]["jobId"] == "job-1"
    assert storage.uploads[1]["object_path"].endswith(".task.json")
    assert storage.uploads[1]["content_type"] == "application/json"


def test_handler_error_is_recorded_as_failed(monkeypatch):
    storage = FakeStorage()
    _stub(monkeypatch, {"success": False, "error": {"code": "TXT_EMPTY", "message": "x"}})
    payload = async_task.run_task(EVENT, None, storage=storage)
    assert payload["status"] == "failed"
    assert payload["error"]["code"] == "TXT_EMPTY"
    assert storage.uploads[-1]["body"]["status"] == "failed"


def test_raised_exception_is_recorded_as_failed(monkeypatch):
    storage = FakeStorage()

    def boom(*_args, **_kwargs):
        raise RuntimeError("instance recycled")

    monkeypatch.setattr(async_task, "handle_event", boom)
    payload = async_task.run_task(EVENT, None, storage=storage)
    assert payload["status"] == "failed"
    assert storage.uploads[-1]["body"]["error"]["code"] == ErrorCode.INTERNAL_ERROR.value


def test_running_marker_failure_does_not_abort_the_task(monkeypatch):
    storage = FakeStorage(fail_on=(1,))
    _stub(monkeypatch, {"success": True})
    payload = async_task.run_task(EVENT, None, storage=storage)
    assert payload["status"] == "success"
    assert len(storage.uploads) == 1


def test_invalid_task_id_is_rejected_without_touching_storage():
    storage = FakeStorage()
    payload = async_task.run_task(dict(EVENT, taskId="not-a-uuid"), None, storage=storage)
    assert payload["success"] is False
    assert storage.uploads == []


def test_missing_openid_is_rejected_without_touching_storage():
    storage = FakeStorage()
    payload = async_task.run_task({"action": "convert", "taskId": TASK_ID}, None, storage=storage)
    assert payload["success"] is False
    assert storage.uploads == []


def test_injected_storage_is_left_open(monkeypatch):
    storage = FakeStorage()
    _stub(monkeypatch, {"success": True})
    async_task.run_task(EVENT, None, storage=storage)
    assert storage.closed is False
