"""Trusted identity boundary for CloudBase-backed routes."""
from dataclasses import dataclass
from typing import Callable

from fastapi import Request

from .errors import APIError, ErrorCode
from .storage_identity import validate_storage_owner_id


@dataclass(frozen=True)
class Principal:
    """Identity produced by a trusted authentication verifier.

    storage_owner_id must come from the verified identity (for example,
    the CloudBase OpenID/UID claim), never from request JSON or a user header.
    """

    subject: str
    storage_owner_id: str

    def __post_init__(self):
        if not isinstance(self.subject, str) or not self.subject.strip():
            raise ValueError("principal subject is required")
        if len(self.subject) > 256 or any(ord(ch) < 0x20 for ch in self.subject):
            raise ValueError("principal subject is invalid")
        validate_storage_owner_id(self.storage_owner_id)


PrincipalResolver = Callable[[Request], Principal]


def require_trusted_principal(request: Request) -> Principal:
    """Default fail-closed resolver for trusted upstream auth middleware.

    A deployment must install middleware that verifies its credential and puts
    a Principal on request.state.principal. This function intentionally
    ignores caller-controlled headers and request fields.
    """
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise APIError(
            ErrorCode.AUTH_REQUIRED,
            "请先完成身份认证",
            401,
        )
    return principal


def get_authenticated_principal(request: Request) -> Principal:
    resolver = request.app.state.principal_resolver
    principal = resolver(request)
    if not isinstance(principal, Principal):
        raise RuntimeError("principal resolver returned an invalid identity")
    return principal
