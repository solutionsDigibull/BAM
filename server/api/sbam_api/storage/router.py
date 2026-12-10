"""`GET /api/v1/files/{key}?exp=&sig=`: download through a signed URL (E1.6).

The signature is the authorisation: `signed_url` issues it only to a caller in the key's tenant.
"""

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sbam_contracts.api import ErrorCode

from sbam_api.core.auth import CurrentUser, authenticated
from sbam_api.core.conventions import ApiError, content_disposition, not_found
from sbam_api.core.settings import Settings
from sbam_api.storage.base import CHUNK, InvalidStorageKey, StorageBackend, parse_key
from sbam_api.storage.factory import make_backend
from sbam_api.storage.signing import link_holder, verify

# A signed URL alone is no longer a credential (A-04): the caller needs a current session, and the
# link only verifies for the account and session it was issued to. Policy: any signed-in user.
router = APIRouter(tags=["storage"])


def backend(request: Request) -> StorageBackend:
    """One backend per app, built on first use from its settings."""
    state = request.app.state
    if getattr(state, "storage", None) is None:
        state.storage = make_backend(state.settings)
    result: StorageBackend = state.storage
    return result


@router.get("/files/{key:path}", response_class=StreamingResponse)
def download(
    key: str,
    exp: int,
    sig: str,
    request: Request,
    user: Annotated[CurrentUser, Depends(authenticated)],
    name: str | None = None,
    content_type: Annotated[str | None, Query(alias="type")] = None,
) -> StreamingResponse:
    """`name` and `type` (both or neither) are signed with the link: the file is saved and served
    as that, else as a plain attachment named after the key (#402)."""
    settings: Settings = request.app.state.settings
    secret = settings.storage_signing_key
    # The link is no credential on its own: tenant must match and the holder must STILL hold the
    # project grant now (an FDE removed from the project loses previously issued links at once).
    try:
        key_tenant, _ = parse_key(key)
        key_project = uuid.UUID(key.split("/")[1])
    except (ValueError, InvalidStorageKey):
        raise not_found() from None
    if user.tenant_id != key_tenant or (
        key_project not in user.assigned_project_ids
        and not user.roles & {"sbam-admin", "super-admin"}
    ):
        raise ApiError(403, ErrorCode.FORBIDDEN, "Download link is invalid or has expired")
    verify(
        secret.get_secret_value() if secret else None,
        key,
        exp,
        sig,
        holder=link_holder(user.user_id, user.session_id),
        filename=name,
        content_type=content_type,
    )
    try:
        stream = backend(request).open(key)
    except FileNotFoundError:
        raise not_found() from None

    def body() -> Iterator[bytes]:
        with stream:
            yield from iter(lambda: stream.read(CHUNK), b"")

    headers = {
        "Content-Disposition": content_disposition(name) if name else "attachment",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(
        body(), media_type=content_type or "application/octet-stream", headers=headers
    )
