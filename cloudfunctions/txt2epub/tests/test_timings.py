"""Phase timings are opt-in: the default response body must stay unchanged."""
from pathlib import Path

import handler

OWNER = "openid0001"
TXT_FILE_ID = "cloud://fake-env.bucket/users/{}/uploads/book.txt".format(OWNER)

SAMPLE = (
    "第一章 起点\n"
    "这是第一章的内容。\n"
    "第二章 中途\n"
    "这是第二章的内容。\n"
    "第三章 终点\n"
    "这是第三章的内容。\n"
)


class FakeStorage:
    def __init__(self, payload):
        self.payload = payload

    def download_to_path(self, file_id, destination, *, owner_id, max_bytes):
        Path(destination).write_bytes(self.payload)
        return file_id


def _run(tmp_path, **extra):
    event = {
        "action": "analyze",
        "txtFileID": TXT_FILE_ID,
        "userInfo": {"openId": OWNER},
    }
    event.update(extra)
    return handler.handle_event(
        event,
        None,
        storage=FakeStorage(SAMPLE.encode("utf-8")),
        settings=handler.function_settings(work_root=tmp_path),
    )


def test_timings_absent_by_default(tmp_path):
    result = _run(tmp_path)
    assert result["success"] is True
    assert "timings" not in result


def test_timings_attached_only_when_requested(tmp_path):
    result = _run(tmp_path, timings=True)
    assert result["success"] is True
    timings = result["timings"]
    for key in (
        "downloadMs",
        "parseMs",
        "actionTotalMs",
        "entryMs",
        "functionTotalMs",
    ):
        assert key in timings, key
        assert isinstance(timings[key], float), key
