from pathlib import Path

import httpx
import pytest

from app.cloudbase_storage import CloudBaseStorageAdapter
from app.storage import StorageObjectTooLarge, StorageOwnershipError


ENV_ID = "test-env"
OWNER = "alice"


def make_adapter(api_handler, transfer_handler):
    return CloudBaseStorageAdapter(
        ENV_ID,
        "service-api-key-never-forward",
        timeout_seconds=10,
        download_chunk_bytes=4,
        api_transport=httpx.MockTransport(api_handler),
        transfer_transport=httpx.MockTransport(transfer_handler),
    )


def test_cloudbase_download_checks_owner_before_calling_privileged_api(tmp_path):
    api_requests = []

    def api_handler(request):
        api_requests.append(request)
        return httpx.Response(200, json=[])

    adapter = make_adapter(
        api_handler,
        lambda _request: httpx.Response(500),
    )
    with pytest.raises(StorageOwnershipError):
        adapter.download_to_path(
            "cloud://test-env.bucket/users/bob/uploads/book.txt",
            tmp_path / "book.txt",
            owner_id=OWNER,
            max_bytes=1024,
        )
    assert api_requests == []
    adapter.close()


def test_cloudbase_download_streams_to_file_without_forwarding_admin_key(tmp_path):
    expected_file_id = "cloud://test-env.bucket/users/alice/uploads/book.txt"
    api_requests = []
    transfer_requests = []

    def api_handler(request):
        api_requests.append(request)
        assert request.headers["Authorization"] == "Bearer service-api-key-never-forward"
        assert request.url.path == "/v1/storages/get-objects-download-info"
        assert request.read() == (
            b'[{"cloudObjectId":"cloud://test-env.bucket/users/alice/uploads/book.txt"}]'
        )
        return httpx.Response(
            200,
            json=[{"downloadUrl": "https://storage.example.test/book"}],
        )

    def transfer_handler(request):
        transfer_requests.append(request)
        assert "Authorization" not in request.headers
        return httpx.Response(200, content=b"TXT contents")

    adapter = make_adapter(api_handler, transfer_handler)
    destination = tmp_path / "nested" / "book.txt"
    stored = adapter.download_to_path(
        expected_file_id,
        destination,
        owner_id=OWNER,
        max_bytes=100,
    )
    assert stored.file_id == expected_file_id
    assert stored.filename == "book.txt"
    assert stored.size_bytes == len(b"TXT contents")
    assert destination.read_bytes() == b"TXT contents"
    assert len(api_requests) == len(transfer_requests) == 1
    adapter.close()


def test_cloudbase_download_enforces_streamed_size_and_removes_partial_file(tmp_path):
    api_handler = lambda _request: httpx.Response(
        200,
        json=[{"downloadUrl": "https://storage.example.test/large"}],
    )
    transfer_handler = lambda _request: httpx.Response(200, content=b"123456")
    adapter = make_adapter(api_handler, transfer_handler)
    destination = tmp_path / "large.txt"
    with pytest.raises(StorageObjectTooLarge):
        adapter.download_to_path(
            "cloud://test-env.bucket/users/alice/uploads/large.txt",
            destination,
            owner_id=OWNER,
            max_bytes=4,
        )
    assert not destination.exists()
    adapter.close()


def test_cloudbase_upload_uses_output_owner_scope_and_cos_signature_only(tmp_path):
    object_path = "users/alice/outputs/0123456789abcdef0123456789abcdef.epub"
    file_id = "cloud://test-env.bucket/{}".format(object_path)
    api_requests = []
    transfer_requests = []

    def api_handler(request):
        api_requests.append(request)
        assert request.headers["Authorization"] == "Bearer service-api-key-never-forward"
        assert request.url.path == "/v1/storages/get-objects-upload-info"
        assert request.read() == ('[{"objectId":"' + object_path + '"}]').encode()
        return httpx.Response(
            200,
            json=[{
                "uploadUrl": "https://storage.example.test/put",
                "authorization": "cos-signature",
                "token": "temporary-cos-token",
                "cloudObjectMeta": "file-metadata",
                "cloudObjectId": file_id,
            }],
        )

    def transfer_handler(request):
        transfer_requests.append(request)
        assert request.method == "PUT"
        assert request.headers["Authorization"] == "cos-signature"
        assert request.headers["X-Cos-Security-Token"] == "temporary-cos-token"
        assert request.headers["Authorization"] != "Bearer service-api-key-never-forward"
        assert request.read() == b"EPUB_BYTES"
        return httpx.Response(200)

    adapter = make_adapter(api_handler, transfer_handler)
    source = tmp_path / "output.epub"
    source.write_bytes(b"EPUB_BYTES")
    uploaded_id = adapter.upload_from_path(
        source,
        owner_id=OWNER,
        object_path=object_path,
        content_type="application/epub+zip",
    )
    assert uploaded_id == file_id
    assert len(api_requests) == len(transfer_requests) == 1
    adapter.close()


def test_cloudbase_upload_rejects_path_outside_owner_namespace(tmp_path):
    adapter = make_adapter(
        lambda _request: httpx.Response(500),
        lambda _request: httpx.Response(500),
    )
    source = tmp_path / "output.epub"
    source.write_bytes(b"EPUB")
    with pytest.raises(StorageOwnershipError):
        adapter.upload_from_path(
            source,
            owner_id=OWNER,
            object_path="users/bob/outputs/book.epub",
            content_type="application/epub+zip",
        )
    adapter.close()


def test_settings_repr_does_not_expose_cloudbase_api_key():
    from app.config import Settings

    settings = Settings(
        cloudbase_env_id="test-env",
        cloudbase_api_key="not-for-logs-or-repr",
    )
    assert "not-for-logs-or-repr" not in repr(settings)

def test_cloudbase_delete_checks_owner_and_uses_storage_api(tmp_path):
    file_id = "cloud://test-env.bucket/users/alice/uploads/book.txt"
    requests = []

    def api_handler(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer service-api-key-never-forward"
        assert request.url.path == "/v1/storages/delete-objects"
        return httpx.Response(200, json=[{"fileID": file_id, "code": "SUCCESS"}])

    adapter = make_adapter(api_handler, lambda _request: httpx.Response(500))
    adapter.delete_object(file_id, owner_id=OWNER)
    assert len(requests) == 1
    adapter.close()


def test_cloudbase_delete_rejects_other_owner_without_api_call():
    requests = []
    adapter = make_adapter(
        lambda request: requests.append(request) or httpx.Response(200, json=[]),
        lambda _request: httpx.Response(500),
    )
    with pytest.raises(StorageOwnershipError):
        adapter.delete_object(
            "cloud://test-env.bucket/users/bob/uploads/book.txt",
            owner_id=OWNER,
        )
    assert requests == []
    adapter.close()
