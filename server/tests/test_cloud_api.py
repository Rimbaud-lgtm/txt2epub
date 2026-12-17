import asyncio
from pathlib import Path
import uuid
import threading
import zipfile

import httpx

from app.config import Settings
from app.main import create_app
from app.security import Principal
from app.storage import (
    StorageObjectNotFound,
    StorageObjectTooLarge,
    StorageOwnershipError,
    StorageUnavailable,
    StoredObject,
)


class SyncASGITestClient:
    def __init__(self, app):
        self.app = app

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def post(self, url, **kwargs):
        async def send():
            transport = httpx.ASGITransport(
                app=self.app,
                raise_app_exceptions=False,
            )
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.post(url, **kwargs)
        return asyncio.run(send())


class FakeStorageAdapter:
    def __init__(self):
        self.objects = {}
        self.download_calls = []
        self.upload_calls = []
        self.delete_calls = []
        self.delete_thread_ids = []
        self.fail_upload = False
        self.fail_delete = False

    def add_upload(self, owner_id, filename, content):
        path = "users/{}/uploads/{}-{}".format(
            owner_id,
            uuid.uuid4().hex,
            filename,
        )
        file_id = "cloud://fake-env.bucket/{}".format(path)
        self.objects[file_id] = {
            "owner_id": owner_id,
            "filename": filename,
            "content": bytes(content),
            "path": path,
        }
        return file_id

    def download_to_path(self, file_id, destination, *, owner_id, max_bytes):
        self.download_calls.append((file_id, owner_id, max_bytes))
        item = self.objects.get(file_id)
        if item is None:
            raise StorageObjectNotFound()
        if item["owner_id"] != owner_id:
            raise StorageOwnershipError()
        if len(item["content"]) > max_bytes:
            raise StorageObjectTooLarge()
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(item["content"])
        return StoredObject(
            file_id=file_id,
            filename=item["filename"],
            size_bytes=len(item["content"]),
        )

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
            raise StorageUnavailable()
        expected_prefix = "users/{}/outputs/".format(owner_id)
        if not object_path.startswith(expected_prefix):
            raise StorageOwnershipError()
        content = Path(source_path).read_bytes()
        file_id = "cloud://fake-env.bucket/{}".format(object_path)
        self.objects[file_id] = {
            "owner_id": owner_id,
            "filename": Path(object_path).name,
            "content": content,
            "path": object_path,
            "content_type": content_type,
        }
        return file_id

    def delete_object(self, file_id, *, owner_id):
        self.delete_calls.append((file_id, owner_id))
        self.delete_thread_ids.append(threading.get_ident())
        if self.fail_delete:
            raise StorageUnavailable()
        item = self.objects.get(file_id)
        if item is None:
            raise StorageObjectNotFound()
        if item["owner_id"] != owner_id:
            raise StorageOwnershipError()
        del self.objects[file_id]
    def close(self):
        pass


def make_cloud_client(tmp_path, storage=None, principal=None, **settings_overrides):
    settings = Settings(work_root=tmp_path / "work")
    if settings_overrides:
        from dataclasses import replace
        settings = replace(settings, **settings_overrides)
    resolver = None
    if principal is not None:
        resolver = lambda _request: principal
    app = create_app(
        settings=settings,
        storage_adapter=storage,
        principal_resolver=resolver,
    )
    return SyncASGITestClient(app), settings.work_root


def assert_no_job_directories(root):
    if root.exists():
        assert list(root.iterdir()) == []


def test_cloud_routes_fail_closed_without_trusted_principal(tmp_path):
    storage = FakeStorageAdapter()
    file_id = storage.add_upload(
        "alice",
        "Book-Author.txt",
        "第一章 标题\n正文".encode("utf-8"),
    )
    client, _ = make_cloud_client(tmp_path, storage=storage)
    with client:
        response = client.post(
            "/api/cloud/analyze",
            json={"txtFileID": file_id},
            headers={"X-User-ID": "alice"},
        )
    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"
    assert storage.download_calls == []


def test_cloud_analyze_returns_summary_and_cleans_workspace(tmp_path):
    storage = FakeStorageAdapter()
    file_id = storage.add_upload(
        "alice",
        "Book-Author.txt",
        "第一章 标题\nSECRET_NOVEL_BODY".encode("utf-8"),
    )
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
    )
    with client:
        response = client.post(
            "/api/cloud/analyze",
            json={"txtFileID": file_id, "encoding": "auto", "purify": True},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["jobId"]
    assert payload["book"]["chapterCount"] == 1
    assert payload["book"]["chapterTitles"] == ["第一章 标题"]
    assert "SECRET_NOVEL_BODY" not in response.text
    assert "chapters" not in payload["book"]
    assert len(storage.download_calls) == 1
    assert_no_job_directories(work_root)


def test_cloud_file_ownership_mismatch_is_hidden_as_not_found(tmp_path):
    storage = FakeStorageAdapter()
    file_id = storage.add_upload(
        "bob",
        "Private.txt",
        "第一章 私有\nBOB_SECRET_BODY".encode("utf-8"),
    )
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
    )
    with client:
        response = client.post(
            "/api/cloud/analyze",
            json={"txtFileID": file_id},
        )
    assert response.status_code == 404
    assert response.json()["code"] == "STORAGE_NOT_FOUND"
    assert "BOB_SECRET_BODY" not in response.text
    assert_no_job_directories(work_root)


def test_cloud_convert_uploads_epub_to_callers_output_scope(tmp_path):
    storage = FakeStorageAdapter()
    file_id = storage.add_upload(
        "alice",
        "Book-Author.txt",
        "第一章 开始\n正文一\n第二章 继续\n正文二".encode("utf-8"),
    )
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
    )
    with client:
        response = client.post(
            "/api/cloud/convert",
            json={
                "txtFileID": file_id,
                "title": "云端书名",
                "author": "作者",
                "encoding": "auto",
            },
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["outputFileID"].startswith("cloud://fake-env.bucket/users/alice/outputs/")
    assert payload["outputFileName"] == "云端书名.epub"
    assert payload["chapterCount"] == 2
    output = storage.objects[payload["outputFileID"]]
    assert output["owner_id"] == "alice"
    # Retain source objects until the Mini Program's real readback is verified.
    assert file_id in storage.objects
    assert storage.delete_calls == []
    assert output["content_type"] == "application/epub+zip"
    with zipfile.ZipFile(__import__("io").BytesIO(output["content"]), "r") as archive:
        assert archive.testzip() is None
        assert archive.read("mimetype") == b"application/epub+zip"
    assert storage.upload_calls[0][0] == "alice"
    assert_no_job_directories(work_root)

def test_cloud_convert_storage_upload_failure_is_sanitized_and_cleans(tmp_path):
    storage = FakeStorageAdapter()
    storage.fail_upload = True
    file_id = storage.add_upload(
        "alice",
        "Book.txt",
        "第一章 标题\n正文".encode("utf-8"),
    )
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
    )
    with client:
        response = client.post(
            "/api/cloud/convert",
            json={"txtFileID": file_id},
        )
    assert response.status_code == 502
    assert response.json()["code"] == "CLOUD_UPLOAD_FAILED"
    assert "StorageUnavailable" not in response.text
    assert_no_job_directories(work_root)


def test_cloud_storage_not_configured_fails_without_workdir(tmp_path):
    client, work_root = make_cloud_client(
        tmp_path,
        principal=Principal("alice-subject", "alice"),
    )
    with client:
        response = client.post(
            "/api/cloud/analyze",
            json={"txtFileID": "cloud://fake-env.bucket/users/alice/uploads/book.txt"},
        )
    assert response.status_code == 503
    assert response.json()["code"] == "STORAGE_NOT_CONFIGURED"
    assert_no_job_directories(work_root)


def test_cloud_download_size_limit_is_enforced_and_workspace_is_cleaned(tmp_path):
    storage = FakeStorageAdapter()
    file_id = storage.add_upload("alice", "large.txt", b"x" * 33)
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
        max_txt_bytes=32,
    )
    with client:
        response = client.post(
            "/api/cloud/analyze",
            json={"txtFileID": file_id},
        )
    assert response.status_code == 413
    assert response.json()["code"] == "FILE_TOO_LARGE"
    assert_no_job_directories(work_root)



def test_cloud_convert_deletes_txt_and_cover_after_success(tmp_path):
    import io
    import threading
    from PIL import Image

    main_thread_id = threading.get_ident()
    storage = FakeStorageAdapter()
    txt_file_id = storage.add_upload(
        "alice",
        "Book.txt",
        "第一章 标题\n正文".encode("utf-8"),
    )
    image = io.BytesIO()
    Image.new("RGB", (8, 8), color=(30, 40, 50)).save(image, format="PNG")
    cover_file_id = storage.add_upload("alice", "cover.png", image.getvalue())
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
        delete_inputs_after_success=True,
    )
    with client:
        response = client.post(
            "/api/cloud/convert",
            json={
                "txtFileID": txt_file_id,
                "coverFileID": cover_file_id,
                "encoding": "auto",
            },
        )
    assert response.status_code == 200
    assert txt_file_id not in storage.objects
    assert cover_file_id not in storage.objects
    assert storage.delete_calls == [
        (txt_file_id, "alice"),
        (cover_file_id, "alice"),
    ]
    assert all(thread_id != main_thread_id for thread_id in storage.delete_thread_ids)
    assert_no_job_directories(work_root)

def test_cloud_convert_cleanup_failure_is_logged_without_file_or_body(tmp_path, caplog):
    import logging

    storage = FakeStorageAdapter()
    storage.fail_delete = True
    file_id = storage.add_upload(
        "alice",
        "Book.txt",
        "第一章 标题\nPRIVATE_NOVEL_TEXT".encode("utf-8"),
    )
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
        delete_inputs_after_success=True,
    )
    with caplog.at_level(logging.WARNING, logger="txt2epub.server"):
        with client:
            response = client.post(
                "/api/cloud/convert",
                json={"txtFileID": file_id},
            )
    assert response.status_code == 200
    assert "cloud_input_cleanup_failed" in caplog.text
    assert file_id not in caplog.text
    assert "PRIVATE_NOVEL_TEXT" not in caplog.text
    assert_no_job_directories(work_root)






def test_cloud_cover_validation_runs_in_worker_thread(tmp_path, monkeypatch):
    import io
    import threading
    from PIL import Image
    import app.main as main_module

    main_thread_id = threading.get_ident()
    worker_calls = []

    def observe_worker(_path, _suffix, _max_pixels):
        worker_calls.append(threading.get_ident())
        assert worker_calls[-1] != main_thread_id

    monkeypatch.setattr(main_module, "validate_cover_file", observe_worker)
    storage = FakeStorageAdapter()
    txt_file_id = storage.add_upload(
        "alice",
        "Book.txt",
        "第一章 标题\n正文".encode("utf-8"),
    )
    image = io.BytesIO()
    Image.new("RGB", (8, 8), color=(4, 5, 6)).save(image, format="PNG")
    cover_file_id = storage.add_upload("alice", "cover.png", image.getvalue())
    client, work_root = make_cloud_client(
        tmp_path,
        storage=storage,
        principal=Principal("alice-subject", "alice"),
    )
    with client:
        response = client.post(
            "/api/cloud/convert",
            json={
                "txtFileID": txt_file_id,
                "coverFileID": cover_file_id,
            },
        )
    assert response.status_code == 200
    assert worker_calls
    assert_no_job_directories(work_root)
