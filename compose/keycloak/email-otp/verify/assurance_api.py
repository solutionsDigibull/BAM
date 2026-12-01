"""FastAPI rehearsal of the signed portal token assurance boundary."""

from collections.abc import Callable
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


def app_for(
    issuer: str, jwks: dict, live_admin: Callable[[UUID, UUID], bool]
) -> FastAPI:
    app = FastAPI()
    verifier = jwt.PyJWKSet.from_dict(jwks)
    bearer = HTTPBearer()

    def require_admin(
        credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)],
    ) -> str:
        token = credentials.credentials
        try:
            key = verifier[jwt.get_unverified_header(token)["kid"]].key
            claims = jwt.decode(
                token,
                key,
                issuer=issuer,
                audience="sbam-api",
                algorithms=["RS256"],
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except (jwt.PyJWTError, KeyError, TypeError) as exc:
            raise HTTPException(401, "Invalid access token") from exc
        tenants = claims.get("tenant_id")
        try:
            if not isinstance(tenants, list) or len(tenants) != 1:
                raise ValueError("Expected one tenant identifier")
            tenant = UUID(tenants[0])
            subject = UUID(claims["sub"])
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(403, "Tenant assurance is required") from exc
        access = claims.get("realm_access")
        roles = access.get("roles", []) if isinstance(access, dict) else []
        if (
            claims.get("typ") != "Bearer"
            or claims.get("azp") != "sbam-admin"
            or claims.get("acr") != "2"
            or not isinstance(roles, list)
            or "sbam-admin" not in roles
            or not live_admin(subject, tenant)
        ):
            raise HTTPException(403, "Admin assurance is required")
        return claims["sub"]

    @app.get("/admin/verification")
    def verification(subject: Annotated[str, Depends(require_admin)]) -> dict[str, str]:
        return {"subject": subject}

    return app
