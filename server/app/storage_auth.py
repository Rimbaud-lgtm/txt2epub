"""Pluggable CloudBase HTTP API authorization strategies.

The adapter supports a static Bearer API key for compatibility and Tencent
Cloud TC3 signing for runtime temporary credentials. Secrets are excluded from
reprs and callers must avoid logging generated request headers.
"""
from datetime import datetime, timezone
import hashlib
import hmac
from typing import Mapping, Protocol


class StorageAuthorizationProvider(Protocol):
    def headers_for_request(
        self,
        *,
        method: str,
        host: str,
        path: str,
        body: bytes,
        content_type: str,
    ) -> Mapping[str, str]:
        ...


def _require_header_safe(name, value):
    if not isinstance(value, str) or not value or any(ch in value for ch in "\r\n"):
        raise ValueError("{} is invalid".format(name))
    return value


class BearerApiKeyAuthorizationProvider:
    """Bearer-token strategy for a server-only CloudBase API Key."""

    def __init__(self, api_key):
        self._api_key = _require_header_safe("CloudBase API key", api_key)

    def headers_for_request(self, **_request):
        return {"Authorization": "Bearer {}".format(self._api_key)}

    def __repr__(self):
        return "BearerApiKeyAuthorizationProvider(<redacted>)"


def _hmac_sha256(key, message):
    if isinstance(message, str):
        message = message.encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).digest()


class TencentV3AuthorizationProvider:
    """TC3-HMAC-SHA256 authorization using temporary or long-lived credentials.

    CloudBase HTTP API uses the actual REST path as CanonicalURI. Session
    tokens are included in the Authorization value as the CloudBase TC3 guide
    specifies. Real environment acceptance and runtime role permissions still
    require the separate Storage Auth Gate.
    """

    def __init__(self, secret_id, secret_key, session_token=None):
        self._secret_id = _require_header_safe("SecretId", secret_id)
        self._secret_key = _require_header_safe("SecretKey", secret_key)
        if session_token is not None:
            session_token = _require_header_safe("session token", session_token)
        self._session_token = session_token

    def headers_for_request(
        self,
        *,
        method,
        host,
        path,
        body,
        content_type="application/json",
        timestamp=None,
    ):
        timestamp = int(timestamp if timestamp is not None else datetime.now(timezone.utc).timestamp())
        date = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")
        method = _require_header_safe("HTTP method", method.upper())
        host = _require_header_safe("HTTP host", host.lower())
        path = _require_header_safe("HTTP path", path)
        content_type = _require_header_safe("content type", content_type)
        if not path.startswith("/") or "?" in path or "#" in path:
            raise ValueError("CloudBase HTTP API path is invalid")
        if not isinstance(body, bytes):
            raise TypeError("TC3 request body must be bytes")

        signed_headers = "content-type;host"
        canonical_headers = (
            "content-type:{}\n".format(content_type)
            + "host:{}\n".format(host)
        )
        hashed_payload = hashlib.sha256(body).hexdigest()
        canonical_request = "\n".join(
            (
                method,
                path,
                "",
                canonical_headers,
                signed_headers,
                hashed_payload,
            )
        )
        credential_scope = "{}/tcb/tc3_request".format(date)
        string_to_sign = "\n".join(
            (
                "TC3-HMAC-SHA256",
                str(timestamp),
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            )
        )

        secret_date = _hmac_sha256(
            ("TC3" + self._secret_key).encode("utf-8"),
            date,
        )
        secret_service = _hmac_sha256(secret_date, "tcb")
        secret_signing = _hmac_sha256(secret_service, "tc3_request")
        signature = hmac.new(
            secret_signing,
            string_to_sign.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        authorization = (
            "TC3-HMAC-SHA256 Credential={}/{}, SignedHeaders={}, "
            "Signature={}, Timestamp={}"
        ).format(
            self._secret_id,
            credential_scope,
            signed_headers,
            signature,
            timestamp,
        )
        if self._session_token:
            authorization += ", Token={}".format(self._session_token)
        return {"Authorization": authorization}

    def __repr__(self):
        return "TencentV3AuthorizationProvider(<credentials redacted>)"