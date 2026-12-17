import io
import logging
from pathlib import Path
import sys
import zipfile

import pytest
from PIL import Image

FUNCTION_DIR = Path(__file__).resolve().parents[1]
if str(FUNCTION_DIR) not in sys.path:
    sys.path.insert(0, str(FUNCTION_DIR))

from handler import _storage_from_environment, function_settings, handle_event
from server.app.cloudbase_storage import CloudBaseStorageAdapter
from server.app.storage import (
    StorageObjectNotFound,
    StorageObjectTooLarge,
    StorageOwnershipError,
    StorageUnavailable,
)


OWNER = "openid_alice"
PRIVATE_BODY = "PRIVATE_NOVEL_BODY_MUST_NOT_LEAVE_FUNCTION"


class FakeStorage:
    def __init__(self):
        self.objects = {}
        self.download_calls = []
        self.upload_calls = []
        self.delete_calls = []
        self.close_calls = 0
        self.fail_upload = False
        self.fail_download = None

    def add_upload(self, owner_id, filename, content):
        path = "users/{}/uploads/{}".format(owner_id, filename)
        file_id = "cloud://fake-env.bucket/{}".format(path)
        self.objects[file_id] = {
            "owner": owner_id,
            "path": path,
            "filename": filename,
            "content": bytes(content),
        }
        return file_id

    def download_to_path(self, file_id, destination, *, owner_id, max_bytes):
        self.download_calls.append((file_id, owner_id, max_bytes))
        if self.fail_download is not None:
            raise self.fail_download
        item = self.objects.get(file_id)
        if item is None:
            raise StorageObjectNotFound("missing")
        if item["owner"] != owner_id:
            raise StorageOwnershipError("cross owner")
        if len(item["content"]) > max_bytes:
            raise StorageObjectTooLarge("too large")
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item["content"])
        return type(
            "Stored",
            (),
            {"file_id": file_id, "filename": item["filename"], "size_bytes": len(item["content"])},
        )()

    def upload_from_path(
        self,
        source_path,
        *,
        owner_id,
        object_path,
        content_type,
    ):
        self.upload_calls.append((owner_id, object_path, content_type))
        if self.fail_upload:
            raise StorageUnavailable("API_KEY_SECRET PRIVATE_NOVEL_BODY")
        expected = "users/{}/outputs/".format(owner_id)
        if not object_path.startswith(expected):
            raise StorageOwnershipError("wrong output owner")
        file_id = "cloud://fake-env.bucket/{}".format(object_path)
        self.objects[file_id] = {
            "owner": owner_id,
            "path": object_path,
            "filename": Path(object_path).name,
            "content": Path(source_path).read_bytes(),
            "content_type": content_type,
        }
        return file_id

    def delete_object(self, file_id, *, owner_id):
        self.delete_calls.append((file_id, owner_id))

    def close(self):
        self.close_calls += 1


def event(action, **payload):
    return {
        "action": action,
        "userInfo": {"openId": OWNER},
        **payload,
    }


def settings(tmp_path):
    return function_settings(tmp_path / "work")


def assert_workspace_empty(root):
    assert root.exists()
    assert list(root.iterdir()) == []


def test_session_uses_only_injected_user_info_openid(tmp_path):
    result = handle_event(
        {
            "action": "session",
            "userInfo": {"openId": OWNER},
            "openid": "forged-top-level",
            "ownerId": "forged-owner",
            "userId": "forged-user",
        },
        storage_factory=lambda: pytest.fail("session must not create Storage"),
        settings=settings(tmp_path),
    )
    assert result == {"success": True, "ownerId": OWNER}


@pytest.mark.parametrize(
    "payload",
    [
        {"openid": OWNER},
        {"ownerId": OWNER},
        {"userId": OWNER},
        {"userInfo": {"openid": OWNER}},
        {"userInfo": {"openId": "../alice"}},
    ],
)
def test_missing_or_invalid_platform_openid_is_auth_required(payload, tmp_path):
    result = handle_event(
        {"action": "session", **payload},
        storage_factory=lambda: pytest.fail("unauthenticated call must not create Storage"),
        settings=settings(tmp_path),
    )
    assert result["success"] is False
    assert result["error"]["code"] == "AUTH_REQUIRED"


def test_same_owner_analyze_returns_only_summary_and_cleans_workspace(tmp_path):
    storage = FakeStorage()
    file_id = storage.add_upload(
        OWNER,
        "book.txt",
        ("第一章 开始\n" + PRIVATE_BODY + "\n第二章 继续\n正文").encode("utf-8"),
    )
    current_settings = settings(tmp_path)
    result = handle_event(
        event("analyze", txtFileID=file_id),
        storage=storage,
        settings=current_settings,
    )
    assert result["success"] is True
    assert result["chapterCount"] == 2
    assert len(result["chapterTitles"]) <= 100
    assert "chapters" not in result
    assert PRIVATE_BODY not in repr(result)
    assert result["chapterTitles"] == ["第一章 开始", "第二章 继续"]
    assert_workspace_empty(current_settings.work_root)


def test_analyze_preview_never_exceeds_one_hundred_titles(tmp_path):
    storage = FakeStorage()
    text = "\n".join(
        "第{}章 标题{}\n正文{}".format(index, index, index)
        for index in range(1, 106)
    )
    file_id = storage.add_upload(OWNER, "many.txt", text.encode("utf-8"))
    result = handle_event(
        event("analyze", txtFileID=file_id),
        storage=storage,
        settings=settings(tmp_path),
    )
    assert result["success"] is True
    assert result["chapterCount"] == 105
    assert len(result["chapterTitles"]) == 100


def test_cross_owner_file_is_hidden_as_storage_not_found(tmp_path):
    storage = FakeStorage()
    file_id = storage.add_upload(
        "openid_bob",
        "private.txt",
        ("第一章 标题\n" + PRIVATE_BODY).encode("utf-8"),
    )
    result = handle_event(
        event("analyze", txtFileID=file_id),
        storage=storage,
        settings=settings(tmp_path),
    )
    assert result["success"] is False
    assert result["error"]["code"] == "STORAGE_NOT_FOUND"
    assert PRIVATE_BODY not in repr(result)


def test_convert_creates_valid_epub_in_current_owner_scope_and_retains_input(tmp_path):
    storage = FakeStorage()
    txt_id = storage.add_upload(
        OWNER,
        "book.txt",
        "第一章 开始\n正文一\n第二章 继续\n正文二".encode("utf-8"),
    )
    current_settings = settings(tmp_path)
    result = handle_event(
        event("convert", txtFileID=txt_id, title="测试书", author="作者"),
        storage=storage,
        settings=current_settings,
    )
    assert result["success"] is True
    assert result["chapterCount"] == 2
    assert result["outputFileID"].startswith(
        "cloud://fake-env.bucket/users/{}/outputs/".format(OWNER)
    )
    assert storage.upload_calls[0][0] == OWNER
    assert storage.upload_calls[0][1].startswith("users/{}/outputs/".format(OWNER))
    assert storage.upload_calls[0][2] == "application/epub+zip"
    assert txt_id in storage.objects
    assert storage.delete_calls == []
    output = storage.objects[result["outputFileID"]]["content"]
    with zipfile.ZipFile(io.BytesIO(output), "r") as archive:
        assert archive.testzip() is None
        assert archive.read("mimetype") == b"application/epub+zip"
        assert "META-INF/container.xml" in archive.namelist()
    assert_workspace_empty(current_settings.work_root)


def test_convert_optional_cover_is_decoded_and_workspace_is_cleaned(tmp_path):
    image_bytes = io.BytesIO()
    Image.new("RGB", (8, 8), color=(30, 40, 50)).save(image_bytes, format="PNG")
    storage = FakeStorage()
    txt_id = storage.add_upload(OWNER, "book.txt", "第一章 标题\n正文".encode("utf-8"))
    cover_id = storage.add_upload(OWNER, "cover.png", image_bytes.getvalue())
    current_settings = settings(tmp_path)
    result = handle_event(
        event("convert", txtFileID=txt_id, coverFileID=cover_id),
        storage=storage,
        settings=current_settings,
    )
    assert result["success"] is True
    assert_workspace_empty(current_settings.work_root)
    assert storage.delete_calls == []


def test_failed_upload_is_sanitized_retains_input_and_cleans_workspace(tmp_path, caplog):
    storage = FakeStorage()
    storage.fail_upload = True
    txt_id = storage.add_upload(OWNER, "book.txt", "第一章 标题\n正文".encode("utf-8"))
    current_settings = settings(tmp_path)
    with caplog.at_level(logging.INFO):
        result = handle_event(
            event("convert", txtFileID=txt_id),
            storage=storage,
            settings=current_settings,
        )
    assert result["error"]["code"] == "CLOUD_UPLOAD_FAILED"
    assert "API_KEY_SECRET" not in repr(result) + caplog.text
    assert PRIVATE_BODY not in repr(result) + caplog.text
    assert "Traceback" not in repr(result) + caplog.text
    assert txt_id in storage.objects
    assert storage.delete_calls == []
    assert_workspace_empty(current_settings.work_root)


def test_unexpected_failure_does_not_log_exception_message_or_traceback(tmp_path, caplog):
    storage = FakeStorage()
    storage.fail_download = RuntimeError("TRACEBACK_SECRET " + PRIVATE_BODY)
    current_settings = settings(tmp_path)
    with caplog.at_level(logging.ERROR, logger="txt2epub.function"):
        result = handle_event(
            event("analyze", txtFileID="cloud://fake-env.bucket/users/alice/uploads/book.txt"),
            storage=storage,
            settings=current_settings,
        )
    assert result["error"]["code"] == "INTERNAL_ERROR"
    assert "TRACEBACK_SECRET" not in repr(result) + caplog.text
    assert PRIVATE_BODY not in repr(result) + caplog.text
    assert "Traceback" not in repr(result) + caplog.text
    assert_workspace_empty(current_settings.work_root)


def test_storage_factory_prefers_runtime_temporary_credentials_and_hides_secrets():
    storage = _storage_from_environment({
        "TCB_ENV": "test-env",
        "TENCENTCLOUD_SECRETID": "temporary-id",
        "TENCENTCLOUD_SECRETKEY": "temporary-key-not-for-logs",
        "TENCENTCLOUD_SESSIONTOKEN": "temporary-session-token",
        "TXT2EPUB_CLOUDBASE_API_KEY": "fallback-key",
    })
    try:
        assert storage._env_id == "test-env"
        assert "temporary-key-not-for-logs" not in repr(storage._authorization_provider)
        assert "temporary-session-token" not in repr(storage._authorization_provider)
        assert type(storage._authorization_provider).__name__ == "TencentV3AuthorizationProvider"
    finally:
        storage.close()


def test_storage_factory_uses_api_key_only_as_fallback():
    storage = _storage_from_environment({
        "TCB_ENV": "test-env",
        "TXT2EPUB_CLOUDBASE_API_KEY": "fallback-key-not-for-logs",
    })
    try:
        assert type(storage._authorization_provider).__name__ == "BearerApiKeyAuthorizationProvider"
        assert "fallback-key-not-for-logs" not in repr(storage._authorization_provider)
    finally:
        storage.close()


def test_storage_factory_rejects_partial_temporary_credentials():
    with pytest.raises(ValueError, match="temporary credentials are incomplete"):
        _storage_from_environment({
            "TCB_ENV": "test-env",
            "TENCENTCLOUD_SECRETID": "temporary-id",
        })


def test_factory_owned_storage_is_closed_after_request(tmp_path):
    storage = FakeStorage()
    file_id = storage.add_upload(OWNER, "book.txt", "第一章 标题\n正文".encode("utf-8"))
    result = handle_event(
        event("analyze", txtFileID=file_id),
        storage_factory=lambda: storage,
        settings=settings(tmp_path),
    )
    assert result["success"] is True
    assert storage.close_calls == 1


def test_build_source_scan_has_no_forbidden_fastapi_imports():
    import importlib.util

    builder_path = FUNCTION_DIR / "build_function.py"
    spec = importlib.util.spec_from_file_location("function_builder", builder_path)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder._scan_source_imports(FUNCTION_DIR)

def test_empty_cover_is_rejected_as_cover_invalid_and_workspace_is_cleaned(tmp_path):
    storage = FakeStorage()
    txt_id = storage.add_upload(OWNER, "book.txt", "第一章 标题\n正文".encode("utf-8"))
    cover_id = storage.add_upload(OWNER, "cover.png", b"")
    current_settings = settings(tmp_path)
    result = handle_event(
        event("convert", txtFileID=txt_id, coverFileID=cover_id),
        storage=storage,
        settings=current_settings,
    )
    assert result["success"] is False
    assert result["error"]["code"] == "COVER_INVALID"
    assert txt_id in storage.objects
    assert cover_id in storage.objects
    assert_workspace_empty(current_settings.work_root)

def test_session_logs_credential_presence_only_not_values(monkeypatch, caplog, tmp_path):
    from handler import handle_event

    fake_values = {
        "TCB_ENV": "synthetic-env",
        "TENCENTCLOUD_SECRETID": "synthetic-secret-id",
        "TENCENTCLOUD_SECRETKEY": "synthetic-secret-key",
        "TENCENTCLOUD_SESSIONTOKEN": "synthetic-session-token",
    }
    for name, value in fake_values.items():
        monkeypatch.setenv(name, value)

    with caplog.at_level(logging.INFO, logger="txt2epub.function"):
        result = handle_event(
            {"action": "session", "userInfo": {"openId": OWNER}},
            settings=function_settings(tmp_path / "work"),
        )

    assert result == {"success": True, "ownerId": OWNER}
    assert "openid_present=present" in caplog.text
    for name in fake_values:
        assert "{}=present".format(name) in caplog.text
    for value in fake_values.values():
        assert value not in caplog.text
def test_storage_auth_failure_logs_code_and_request_id_without_body_or_credentials(tmp_path, caplog):
    storage = FakeStorage()
    storage.fail_download = StorageUnavailable(
        "SYNTHETIC_SECRET novel-body-token",
        provider_code="ACTION_FORBIDDEN",
        request_id="request-12345",
    )
    current_settings = settings(tmp_path)
    with caplog.at_level(logging.WARNING, logger="txt2epub.function"):
        result = handle_event(
            event(
                "analyze",
                txtFileID="cloud://fake-env.bucket/users/{}/uploads/book.txt".format(OWNER),
            ),
            storage=storage,
            settings=current_settings,
        )

    assert result["success"] is False
    assert result["error"]["code"] == "CLOUD_DOWNLOAD_FAILED"
    assert "provider_code=ACTION_FORBIDDEN" in caplog.text
    assert "request_id=request-12345" in caplog.text
    assert "SYNTHETIC_SECRET" not in caplog.text
    assert "novel-body-token" not in caplog.text
    assert "Traceback" not in caplog.text
    assert_workspace_empty(current_settings.work_root)
