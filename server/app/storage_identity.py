"""Pure-Python storage-owner identity validation shared by server and function code."""
import re


_OWNER_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_storage_owner_id(owner_id):
    """Validate the stable owner namespace component used in CloudBase paths.

    This preserves the existing Principal/storage adapter rule: non-empty,
    at most 128 characters, and ASCII letters, digits, underscore, or hyphen.
    Returns the validated value for convenient composition.
    """
    if (
        not isinstance(owner_id, str)
        or not owner_id
        or len(owner_id) > 128
        or not _OWNER_ID_RE.fullmatch(owner_id)
    ):
        raise ValueError("principal storage owner is invalid")
    return owner_id