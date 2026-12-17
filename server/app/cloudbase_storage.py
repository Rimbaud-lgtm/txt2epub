"""CloudBase classic Storage HTTP API adapter with owner-scoped object paths."""
import json
import re
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import httpx

from .storage_auth import BearerApiKeyAuthorizationProvider
from .storage_identity import validate_storage_owner_id
from .storage import (
    StorageObjectNotFound,
    StorageObjectTooLarge,
    StorageOwnershipError,
    StorageUnavailable,
    StoredObject,
)


_ENV_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$")
_PROVIDER_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _safe_provider_code(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if _PROVIDER_CODE_RE.fullmatch(value) else "UNRECOGNIZED"


def _safe_request_id(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if _REQUEST_ID_RE.fullmatch(value) else None


def _response_request_id(response, body=None):
    candidates = [
        response.headers.get("x-request-id"),
        response.headers.get("x-tcb-request-id"),
    ]
    payload = body
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        payload = payload[0]
    if isinstance(payload, dict):
        candidates.extend((
            payload.get("requestId"),
            payload.get("request_id"),
            payload.get("RequestId"),
        ))
    for candidate in candidates:
        request_id = _safe_request_id(candidate)
        if request_id:
            return request_id
    return None

def _validate_owner_id(owner_id):
    try:
        validate_storage_owner_id(owner_id)
    except (TypeError, ValueError) as exc:
        raise StorageOwnershipError("invalid owner scope") from exc

def _parse_cloud_file_id(file_id, env_id):
    if not isinstance(file_id, str) or not file_id or len(file_id) > 2048:
        raise StorageOwnershipError("invalid CloudBase file ID")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in file_id):
        raise StorageOwnershipError("invalid CloudBase file ID")
    parsed = urlsplit(file_id)
    if (
        parsed.scheme.lower() != "cloud"
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        raise StorageOwnershipError("invalid CloudBase file ID")
    host = parsed.netloc.lower()
    expected = env_id.lower()
    if host != expected and not host.startswith(expected + "."):
        raise StorageOwnershipError("CloudBase file ID belongs to another environment")
    decoded_path = unquote(parsed.path).lstrip("/")
    if "\\" in decoded_path:
        raise StorageOwnershipError("invalid CloudBase object path")
    parts = decoded_path.split("/")
    if (
        len(parts) < 4
        or any(part in {"", ".", ".."} for part in parts)
        or any(any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in part) for part in parts)
    ):
        raise StorageOwnershipError("invalid CloudBase object path")
    return decoded_path


def _assert_owned_upload(file_id, env_id, owner_id):
    _validate_owner_id(owner_id)
    object_path = _parse_cloud_file_id(file_id, env_id)
    parts = object_path.split("/")
    if parts[0] != "users" or parts[1] != owner_id or parts[2] != "uploads":
        raise StorageOwnershipError("CloudBase object is outside the caller's upload scope")
    return object_path


def _assert_owned_output_path(object_path, owner_id):
    _validate_owner_id(owner_id)
    if (
        not isinstance(object_path, str)
        or len(object_path) > 1024
        or "\\" in object_path
        or object_path.startswith("/")
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in object_path)
    ):
        raise StorageOwnershipError("invalid output object path")
    parts = object_path.split("/")
    if (
        len(parts) < 4
        or parts[0] != "users"
        or parts[1] != owner_id
        or parts[2] != "outputs"
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise StorageOwnershipError("output object path is outside the caller's scope")
    return object_path


def build_output_object_path(owner_id, job_id):
    _validate_owner_id(owner_id)
    if not re.fullmatch(r"[0-9a-f]{32}", job_id or ""):
        raise ValueError("job id must be a server-generated UUID hex value")
    return "users/{}/outputs/{}.epub".format(owner_id, job_id)


def _validate_transfer_url(value):
    if not isinstance(value, str) or len(value) > 8192:
        raise StorageUnavailable("CloudBase returned an invalid transfer URL")
    parsed = urlsplit(value)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise StorageUnavailable("CloudBase returned an invalid transfer URL")
    return value


class CloudBaseStorageAdapter:
    """CloudBase classic Storage adapter using the documented HTTP API."""

    def __init__(
        self,
        env_id,
        api_key=None,
        timeout_seconds=120,
        download_chunk_bytes=64 * 1024,
        api_transport=None,
        transfer_transport=None,
        authorization_provider=None,
    ):
        if not isinstance(env_id, str) or not _ENV_ID_RE.fullmatch(env_id):
            raise ValueError("CloudBase environment ID is invalid")
        if authorization_provider is None:
            if not isinstance(api_key, str) or not api_key.strip():
                raise ValueError("CloudBase server API key is required")
            authorization_provider = BearerApiKeyAuthorizationProvider(api_key)
        elif api_key is not None:
            raise ValueError("Choose an API key or an authorization provider, not both")
        if timeout_seconds <= 0 or download_chunk_bytes <= 0:
            raise ValueError("CloudBase timeout and chunk size must be positive")

        self._env_id = env_id
        self._timeout_seconds = float(timeout_seconds)
        self._download_chunk_bytes = int(download_chunk_bytes)
        self._authorization_provider = authorization_provider
        self._api_client = httpx.Client(
            base_url="https://{}.api.tcloudbasegateway.com".format(env_id),
            headers={"Accept": "application/json"},
            timeout=httpx.Timeout(self._timeout_seconds),
            transport=api_transport,
        )
        # Never attach privileged credentials to signed COS transfer URLs.
        self._transfer_client = httpx.Client(
            headers={"Accept-Encoding": "identity"},
            timeout=httpx.Timeout(self._timeout_seconds),
            follow_redirects=False,
            transport=transfer_transport,
        )

    def _post_json(self, endpoint, payload):
        body = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        host = self._api_client.base_url.host
        headers = {"Content-Type": "application/json"}
        headers.update(
            self._authorization_provider.headers_for_request(
                method="POST",
                host=host,
                path=endpoint,
                body=body,
                content_type="application/json",
            )
        )
        return self._api_client.post(endpoint, content=body, headers=headers)

    def _request_first_item(self, endpoint, payload):
        try:
            response = self._post_json(endpoint, payload)
        except httpx.HTTPError as exc:
            raise StorageUnavailable("CloudBase storage API is unavailable") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise StorageUnavailable(
                "CloudBase storage API returned invalid data",
                request_id=_response_request_id(response),
            ) from exc

        request_id = _response_request_id(response, body)
        if isinstance(body, list) and body and isinstance(body[0], dict):
            item = body[0]
        elif isinstance(body, dict):
            item = body
        else:
            item = {}
        raw_code = item.get("code")
        provider_code = _safe_provider_code(raw_code)

        if response.status_code == 404:
            raise StorageObjectNotFound(
                "CloudBase object was not found",
                provider_code=provider_code,
                request_id=request_id,
            )
        if not 200 <= response.status_code < 300:
            raise StorageUnavailable(
                "CloudBase storage API returned an error",
                provider_code=provider_code,
                request_id=request_id,
            )
        if not isinstance(body, list) or not body or not isinstance(body[0], dict):
            raise StorageUnavailable(
                "CloudBase storage API returned invalid data",
                request_id=request_id,
            )

        item = body[0]
        raw_code = item.get("code")
        if raw_code:
            code = str(raw_code).upper()
            if code in {"OBJECT_NOT_EXIST", "FILE_NOT_FOUND"}:
                raise StorageObjectNotFound(
                    "CloudBase object was not found",
                    provider_code=provider_code,
                    request_id=request_id,
                )
            raise StorageUnavailable(
                "CloudBase storage operation failed",
                provider_code=provider_code,
                request_id=request_id,
            )
        return item
    def download_to_path(self, file_id, destination, *, owner_id, max_bytes):
        object_path = _assert_owned_upload(file_id, self._env_id, owner_id)
        item = self._request_first_item(
            "/v1/storages/get-objects-download-info",
            [{"cloudObjectId": file_id}],
        )
        download_url = _validate_transfer_url(item.get("downloadUrl"))
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        try:
            with self._transfer_client.stream("GET", download_url) as response:
                if response.status_code == 404:
                    raise StorageObjectNotFound("CloudBase object was not found")
                if not 200 <= response.status_code < 300:
                    raise StorageUnavailable("CloudBase download failed")
                content_length = response.headers.get("content-length")
                if content_length:
                    try:
                        if int(content_length) > max_bytes:
                            raise StorageObjectTooLarge(
                                "CloudBase object exceeds the configured limit"
                            )
                    except ValueError:
                        pass
                with target.open("wb") as output:
                    for chunk in response.iter_bytes(self._download_chunk_bytes):
                        if not chunk:
                            continue
                        written += len(chunk)
                        if written > max_bytes:
                            raise StorageObjectTooLarge(
                                "CloudBase object exceeds the configured limit"
                            )
                        output.write(chunk)
        except (StorageObjectNotFound, StorageObjectTooLarge, StorageUnavailable):
            target.unlink(missing_ok=True)
            raise
        except httpx.HTTPError as exc:
            target.unlink(missing_ok=True)
            raise StorageUnavailable("CloudBase download failed") from exc
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return StoredObject(
            file_id=file_id,
            filename=PurePosixPath(object_path).name,
            size_bytes=written,
        )

    def upload_from_path(
        self,
        source_path,
        *,
        owner_id,
        object_path,
        content_type,
    ):
        object_path = _assert_owned_output_path(object_path, owner_id)
        source = Path(source_path)
        size_bytes = source.stat().st_size
        if size_bytes <= 0:
            raise StorageUnavailable("EPUB output is empty")
        item = self._request_first_item(
            "/v1/storages/get-objects-upload-info",
            [{"objectId": object_path}],
        )
        upload_url = _validate_transfer_url(item.get("uploadUrl"))
        authorization = item.get("authorization")
        token = item.get("token")
        cloud_object_meta = item.get("cloudObjectMeta")
        file_id = item.get("cloudObjectId")
        if not all(isinstance(value, str) and value for value in (
            authorization, token, cloud_object_meta, file_id
        )):
            raise StorageUnavailable("CloudBase upload information is incomplete")
        returned_path = _parse_cloud_file_id(file_id, self._env_id)
        if returned_path != object_path:
            raise StorageUnavailable("CloudBase returned an unexpected output object")
        headers = {
            "Authorization": authorization,
            "X-Cos-Security-Token": token,
            "X-Cos-Meta-Fileid": cloud_object_meta,
        }
        try:
            with source.open("rb") as body:
                response = self._transfer_client.put(
                    upload_url,
                    headers=headers,
                    content=body,
                )
        except httpx.HTTPError as exc:
            raise StorageUnavailable("CloudBase upload failed") from exc
        if not 200 <= response.status_code < 300:
            raise StorageUnavailable("CloudBase upload failed")
        return file_id

    def delete_object(self, file_id, *, owner_id):
        _assert_owned_upload(file_id, self._env_id, owner_id)
        try:
            response = self._post_json(
                "/v1/storages/delete-objects",
                [{"cloudObjectId": file_id}],
            )
        except httpx.HTTPError as exc:
            raise StorageUnavailable("CloudBase storage delete failed") from exc
        if not 200 <= response.status_code < 300:
            if response.status_code == 404:
                return
            raise StorageUnavailable("CloudBase storage delete failed")
        try:
            body = response.json()
        except ValueError:
            return
        if isinstance(body, list) and body and isinstance(body[0], dict):
            code = str(body[0].get("code", "")).upper()
            if code in {"OBJECT_NOT_EXIST", "FILE_NOT_FOUND", "SUCCESS"}:
                return
            if code:
                raise StorageUnavailable("CloudBase storage delete failed")
    def close(self):
        self._api_client.close()
        self._transfer_client.close()
