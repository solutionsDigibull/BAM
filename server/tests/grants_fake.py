"""A fake `SuperAdminGrants` for tests that act as a super-admin (ADR 0049).

`Auth` refuses every super-admin by default (no allow-list: fail closed), so a test that uses a
super-admin token passes `super_admins=GrantEveryone()`, or `GrantOnly({sub})` to test the
allow-list.
"""


class GrantEveryone:
    def is_granted(self, keycloak_sub: str) -> bool:
        return True


class GrantOnly:
    """A mutable allow-list: `grants.remove(sub)` revokes between two requests."""

    def __init__(self, subs: set[str]) -> None:
        self.subs = set(subs)

    def is_granted(self, keycloak_sub: str) -> bool:
        return keycloak_sub in self.subs

    def remove(self, keycloak_sub: str) -> None:
        self.subs.discard(keycloak_sub)
