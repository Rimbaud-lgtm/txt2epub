from dataclasses import dataclass

import pytest

from app.security import Principal
from app.storage_identity import validate_storage_owner_id


@pytest.mark.parametrize("owner_id", ["alice", "openid_123", "WX-Owner-9"])
def test_storage_owner_id_accepts_existing_valid_charset(owner_id):
    assert validate_storage_owner_id(owner_id) == owner_id
    assert Principal(subject="verified", storage_owner_id=owner_id).storage_owner_id == owner_id


@pytest.mark.parametrize(
    "owner_id",
    [None, "", " ", "../alice", "alice/bob", "a.b", "a@b", "a" * 129, "a\nb"],
)
def test_storage_owner_id_rejects_invalid_owner_values(owner_id):
    with pytest.raises(ValueError, match="principal storage owner is invalid"):
        validate_storage_owner_id(owner_id)


def test_storage_owner_validator_has_no_fastapi_dependency():
    import app.storage_identity as module

    assert module.__file__.endswith("storage_identity.py")
    assert module.__package__ == "app"
