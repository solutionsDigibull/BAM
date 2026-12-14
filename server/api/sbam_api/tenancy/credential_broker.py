"""Purpose-restricted local issuer adapter, no network/client/password acquisition.

Trusted startup configuration supplies component grants and an actual delivery provider.
This object is not constructed from browser/request/SQL-role parameters. It does not
replace the live protected mapping or the owning auth service's current actor checks.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalUnavailableError,
)
from sqlalchemy import URL


@dataclass(frozen=True, slots=True)
class ComponentCredentialGrant:
    component_id: UUID
    revision: int
    bindings: frozenset[PrincipalBinding]
    issued_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.component_id, UUID) or not self.component_id.int:
            raise ValueError("nonzero trusted component ID required")
        if type(self.revision) is not int or not 1 <= self.revision < 2**63:
            raise ValueError("positive component grant revision required")
        if (
            not isinstance(self.bindings, frozenset)
            or not self.bindings
            or not all(isinstance(x, PrincipalBinding) for x in self.bindings)
        ):
            raise ValueError("exact immutable component principal allowlist required")
        if (
            any(
                not isinstance(t, datetime) or t.utcoffset() is None
                for t in (self.issued_at, self.expires_at)
            )
            or self.expires_at <= self.issued_at
        ):
            raise ValueError("explicit aware grant lifetime required")


@dataclass(frozen=True, slots=True)
class PrincipalEndpoint:
    binding: PrincipalBinding
    # Contains no password; hide operational endpoints/TLS paths from routine repr too.
    url: URL = field(repr=False)

    def __post_init__(self) -> None:
        url = self.url
        if (
            not isinstance(self.binding, PrincipalBinding)
            or not isinstance(url, URL)
            or url.drivername != "postgresql+psycopg"
            or url.password is not None
            or url.username != self.binding.login
            or url.database != self.binding.database
            or not url.host
            or re.fullmatch(r"[a-zA-Z0-9_.:-]{1,253}", url.host) is None
            or url.port is None
            or not 1 <= url.port <= 65535
            or url.query.get("sslmode") != "verify-full"
            or set(url.query) - {"sslmode", "sslrootcert", "sslcert", "sslkey"}
            or any(not isinstance(value, str) or not value for value in url.query.values())
        ):
            raise ValueError("explicit password-free trusted TLS endpoint required")


class ComponentPrincipalIssuer:
    """Read current component delivery grant before and AFTER potentially blocking issue.

    The real provider/custodian remains an explicitly trusted boundary. A component gets
    an issuer bound to its immutable ID, not a universal callback accepting caller identity.
    No copied grant revision becomes SQL or human authorization. SQL mapping verification
    still follows and is required before any Session is exposed.
    """

    def __init__(
        self,
        *,
        component_id: UUID,
        current_grant: Callable[[], ComponentCredentialGrant],
        endpoint: Callable[[PrincipalBinding], PrincipalEndpoint],
        deliver: Callable[[PrincipalEndpoint], PrincipalCapability],
        clock: Callable[[], datetime],
    ) -> None:
        if not isinstance(component_id, UUID) or not component_id.int:
            raise ValueError("trusted immutable component ID required")
        self._component = component_id
        self._grant, self._endpoint, self._deliver, self._clock = (
            current_grant,
            endpoint,
            deliver,
            clock,
        )

    def _current(self, binding: PrincipalBinding) -> tuple[ComponentCredentialGrant, datetime]:
        grant = self._grant()
        instant = self._clock()
        if (
            not isinstance(binding, PrincipalBinding)
            or not isinstance(grant, ComponentCredentialGrant)
            or grant.component_id != self._component
            or binding not in grant.bindings
            or not isinstance(instant, datetime)
            or instant.utcoffset() is None
            or not grant.issued_at <= instant < grant.expires_at
        ):
            raise PrincipalUnavailableError("database component delivery grant unavailable")
        return grant, instant

    def __call__(self, binding: PrincipalBinding) -> PrincipalCapability:
        try:
            before, instant = self._current(binding)
            endpoint = self._endpoint(binding)
            if not isinstance(endpoint, PrincipalEndpoint) or endpoint.binding != binding:
                raise PrincipalUnavailableError("database credential route unavailable")
            capability = self._deliver(endpoint)
            after, now = self._current(binding)
            # Any change requires a fresh attempt, even if a new grant happens to allow
            # the same binding. Never automatically retry delivery or expose its secret.
            if before != after or now < instant or self._endpoint(binding) != endpoint:
                raise PrincipalUnavailableError("database component grant changed during issuance")
            if (
                not isinstance(capability, PrincipalCapability)
                or capability.binding != binding
                or not isinstance(capability.url, URL)
                or not capability.url.password
                or URL.create(
                    capability.url.drivername,
                    username=capability.url.username,
                    host=capability.url.host,
                    port=capability.url.port,
                    database=capability.url.database,
                    query=capability.url.query,
                )
                != endpoint.url
                or any(
                    not isinstance(t, datetime) or t.utcoffset() is None
                    for t in (capability.issued_at, capability.expires_at)
                )
                or not capability.issued_at <= now < capability.expires_at
                or not timedelta(0)
                < capability.expires_at - capability.issued_at
                <= timedelta(seconds=60)
                or capability.issued_at < after.issued_at
                or capability.expires_at > after.expires_at
            ):
                raise PrincipalUnavailableError("database credential delivery result incompatible")
            return capability
        except Exception:  # noqa: S110 - never log provider exceptions with credential contents
            # Raise after leaving the except block: even __context__ must not retain a
            # provider exception containing credential/endpoint contents.
            pass
        raise PrincipalUnavailableError("database component credential unavailable")
