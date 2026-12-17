import httpx
import pytest

from app.cloudbase_storage import CloudBaseStorageAdapter
from app.storage import StorageUnavailable
from app.storage_auth import (
    BearerApiKeyAuthorizationProvider,
    TencentV3AuthorizationProvider,
)


def test_bearer_api_key_provider_redacts_repr():
    provider = BearerApiKeyAuthorizationProvider("never-log-this-key")
    assert provider.headers_for_request()["Authorization"] == "Bearer never-log-this-key"
    assert "never-log-this-key" not in repr(provider)


def test_tc3_provider_is_deterministic_and_includes_temporary_token():
    provider = TencentV3AuthorizationProvider(
        "temporary-id",
        "temporary-secret-key",
        "temporary-session-token",
    )
    headers = provider.headers_for_request(
        method="POST",
        host="test-env.api.tcloudbasegateway.com",
        path="/v1/storages/get-objects-upload-info",
        body=b"[]",
        content_type="application/json",
        timestamp=1700000000,
    )
    authorization = headers["Authorization"]
    assert authorization.startswith("TC3-HMAC-SHA256 Credential=temporary-id/2023-11-14/tcb/tc3_request")
    assert "SignedHeaders=content-type;host" in authorization
    assert "Timestamp=1700000000" in authorization
    assert "Signature=c999cbe0a5efd7f825298bfc5982ee77e78b5ce51ea3a0ae8f550bfa394d0f66" in authorization
    assert authorization.endswith("Token=temporary-session-token")
    assert "temporary-secret-key" not in authorization
    assert headers == provider.headers_for_request(
        method="POST",
        host="test-env.api.tcloudbasegateway.com",
        path="/v1/storages/get-objects-upload-info",
        body=b"[]",
        content_type="application/json",
        timestamp=1700000000,
    )
    assert "temporary-secret-key" not in repr(provider)
    assert "temporary-session-token" not in repr(provider)


def test_tc3_provider_rejects_invalid_path_and_header_newline():
    provider = TencentV3AuthorizationProvider("id", "key", "token")
    with pytest.raises(ValueError, match="path is invalid"):
        provider.headers_for_request(
            method="POST",
            host="example.test",
            path="/resource?query=1",
            body=b"",
            timestamp=1,
        )
    with pytest.raises(ValueError, match="SecretKey is invalid"):
        TencentV3AuthorizationProvider("id", "key\nforged", "token")


def test_storage_adapter_uses_injected_authorization_provider():
    requests = []

    def api_handler(request):
        requests.append(request)
        assert request.headers["Authorization"].startswith("TC3-HMAC-SHA256 ")
        assert request.headers["content-type"] == "application/json"
        assert request.read() == b'[{"cloudObjectId":"cloud://test-env.bucket/users/alice/uploads/book.txt"}]'
        return httpx.Response(200, json=[{"fileID": "book", "code": "SUCCESS"}])

    adapter = CloudBaseStorageAdapter(
        "test-env",
        authorization_provider=TencentV3AuthorizationProvider(
            "test-id", "test-secret", "test-token"
        ),
        api_transport=httpx.MockTransport(api_handler),
        transfer_transport=httpx.MockTransport(lambda _request: httpx.Response(500)),
    )
    adapter.delete_object(
        "cloud://test-env.bucket/users/alice/uploads/book.txt",
        owner_id="alice",
    )
    assert len(requests) == 1
    adapter.close()
def test_storage_http_error_keeps_safe_provider_code_and_request_id():
    from app.storage import StorageUnavailable

    def api_handler(_request):
        return httpx.Response(
            200,
            json=[{
                "code": "ACTION_FORBIDDEN",
                "message": "SYNTHETIC_SECRET_PRIVATE_BODY",
            }],
            headers={"X-Request-Id": "request-12345"},
        )

    adapter = CloudBaseStorageAdapter(
        "test-env",
        api_key="test-only-api-key",
        api_transport=httpx.MockTransport(api_handler),
        transfer_transport=httpx.MockTransport(lambda _request: httpx.Response(500)),
    )
    try:
        with pytest.raises(StorageUnavailable) as caught:
            adapter._request_first_item(
                "/v1/storages/get-objects-download-info",
                [{"cloudObjectId": "cloud://test-env.bucket/users/alice/uploads/book.txt"}],
            )
        assert caught.value.provider_code == "ACTION_FORBIDDEN"
        assert caught.value.request_id == "request-12345"
        assert "SYNTHETIC_SECRET_PRIVATE_BODY" not in str(caught.value)
        assert "test-only-api-key" not in str(caught.value)
    finally:
        adapter.close()
