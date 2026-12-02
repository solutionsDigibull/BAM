"""Disposable API fixture using BAM's production token verifier and assurance guard."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sbam_api.core.auth import ALLOWED_ALGORITHMS, Jwks, TokenVerifier
from sbam_api.core.conventions import ApiError
from sbam_api.identity.assurance import require_assurance


class SnapshotKeys(Jwks):
    """Keys fetched over the fixture's verified HTTPS connection, without a second transport."""

    def __init__(self, keys: dict[str, Any]) -> None:
        super().__init__("https://127.0.0.1/unused-fixture-jwks")
        self.snapshot = jwt.PyJWKSet.from_dict(keys)

    def key_for(self, token: str) -> jwt.PyJWK:
        try:
            return self.snapshot[jwt.get_unverified_header(token)["kid"]]
        except (jwt.PyJWTError, KeyError, TypeError):
            raise HTTPException(401, "Invalid fixture access token") from None


def token_verifier(issuer: str, keys: dict[str, Any]) -> TokenVerifier:
    return TokenVerifier(
        issuer, "sbam-api", SnapshotKeys(keys), frozenset({"sbam-admin", "sbam-fde"})
    )


def app_for(issuer: str, jwks: dict[str, Any], live_admin: Callable[[UUID, UUID], bool]) -> FastAPI:
    app = FastAPI()
    verifier = token_verifier(issuer, jwks)
    bearer = HTTPBearer()

    def require_admin(
        credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)],
    ) -> str:
        try:
            user = verifier.verify(credentials.credentials)
        except ApiError as exc:
            raise HTTPException(
                exc.status, "Fixture authentication refused", headers=exc.headers
            ) from None
        if (
            user.tenant_id is None
            or user.client_id != "sbam-admin"
            or "sbam-admin" not in user.roles
        ):
            raise HTTPException(403, "Fixture portal authorization refused")
        try:
            require_assurance(user, minimum=2, max_age=300)
        except ApiError as exc:
            raise HTTPException(
                exc.status, "Fixture authentication refused", headers=exc.headers
            ) from None
        if not live_admin(user.user_id, user.tenant_id):
            raise HTTPException(403, "Live fixture authorization refused")
        return user.keycloak_sub

    @app.get("/admin/verification")
    def verification(subject: Annotated[str, Depends(require_admin)]) -> dict[str, str]:
        return {"subject": subject}

    return app


def check_refreshed_authentication(
    issuer: str, keys: dict[str, Any], original: str, refreshed: str
) -> None:
    """A later issuance timestamp must not refresh the original authentication age."""
    verifier = token_verifier(issuer, keys)
    before, after = verifier.verify(original), verifier.verify(refreshed)
    if original == refreshed:
        raise RuntimeError("Fixture refresh did not produce a new issuance")
    issued = [
        jwt.decode(
            token,
            verifier.jwks.key_for(token).key,
            algorithms=ALLOWED_ALGORITHMS,
            issuer=verifier.issuer,
            audience=verifier.audience,
        )["iat"]
        for token in (original, refreshed)
    ]
    if any(type(value) is not int for value in issued) or issued[1] <= issued[0]:
        raise RuntimeError("Fixture refresh issuance time did not advance")
    if before.auth_time is None or after.auth_time != before.auth_time:
        raise RuntimeError("Fixture refresh did not preserve authentication time")
    try:
        require_assurance(
            after,
            minimum=2,
            max_age=300,
            now=datetime.fromtimestamp(before.auth_time + 301, UTC),
        )
    except ApiError as exc:
        if exc.status == 401:
            return
        raise
    raise RuntimeError("Refreshed issuance bypassed authentication age")
