"""A realm created before the `email` scope's `email verified` mapper landed must still get it.

`--import-realm` only imports a realm that does not already exist (`seed.sh`'s own header), so any
Keycloak container whose `bullm` realm predates the mapper never receives it on restart: every
access token for that realm keeps missing `email_verified`, and
`invitations/service.py::accept_membership` (`ok = bool(email) and account.email_verified`) then
always takes the `ok=False` branch and answers 404, for every account, no matter how correct the
token/tenant/invited-address actually are -- confirmed against a REAL, already-provisioned local
Keycloak (a fresh `admin-a` login's access token had no `email_verified` claim at all until the
seed's reconciliation step below ran once; a fake JWKS/IdP can't show this, which is why it was
missed, and why `server/tests/api/test_membership_invitations.py` already passes -- its fake
harness injects `email_verified` into the claims directly).

`seed.sh`'s `ensure_email_verified_mapper` is the fix: idempotent, Admin-REST-only reconciliation of
an EXISTING realm, the same pattern `ensure_auth_time_mapper` (AUTH-01) and
`compose/keycloak/harden_realm.py` already use for this class of drift.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SEED = REPO / "compose/keycloak/seed.sh"
needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None or shutil.which("sha256sum") is None,
    reason="needs bash and sha256sum on a Linux host",
)

# A kcadm double that knows only the few endpoints `ensure_email_verified_mapper` touches; every
# other call (users, organizations, the other ensure_* steps) is logged and answered with nothing,
# exactly like test_828_keycloak_seed_skip.py's fake_kcadm, so the rest of the seed runs and exits
# cleanly.
FAKE_KCADM = """#!/bin/bash
echo "$*" >> '{log}'
[ "$1" = get ] || exit 0  # create/update: log only, always succeed (the GET below answers state)
case "$2" in
  realms/bullm) ;; # SEED_FORCE=1 skips the fingerprint read; nothing to answer
  client-scopes)
    echo "scope-1,email"
    ;;
  client-scopes/scope-1/protocol-mappers/models)
    if [ -n "{mapper}" ]; then echo "email verified"; fi
    ;;
  clients)
    for a in "$@"; do
      case "$a" in
        clientId=sbam-admin) echo "cid-admin" ;;
        clientId=sbam-fde) echo "cid-fde" ;;
      esac
    done
    ;;
  clients/cid-admin/default-client-scopes)
    if [ -n "{admin_scopes}" ]; then echo "{admin_scopes}"; fi
    ;;
  clients/cid-fde/default-client-scopes)
    if [ -n "{fde_scopes}" ]; then echo "{fde_scopes}"; fi
    ;;
esac
exit 0
"""


def fake_kcadm(
    tmp_path: Path,
    *,
    mapper_present: bool,
    admin_has_email: bool,
    fde_has_email: bool,
) -> tuple[Path, Path]:
    log = tmp_path / "calls.log"
    script = tmp_path / "kcadm.sh"
    script.write_text(
        FAKE_KCADM.format(
            log=log,
            mapper="x" if mapper_present else "",
            admin_scopes="email" if admin_has_email else "profile",
            fde_scopes="email" if fde_has_email else "profile",
        ),
        "utf-8",
    )
    script.chmod(0o755)
    return script, log


def run_seed(tmp_path: Path, **kw: bool) -> list[str]:
    kcadm, log = fake_kcadm(tmp_path, **kw)
    env = {
        "KEYCLOAK_ADMIN_PASSWORD": "admin",
        "SEED_USER_PASSWORD": "pw",
        "SEED_FORCE": "1",  # run the full seed regardless of the (unsimulated) fingerprint
        "KCADM": str(kcadm),
        "PATH": "/usr/bin:/bin",
    }
    done = subprocess.run(  # noqa: S603 - fixed argv
        ["bash", str(SEED)],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return log.read_text("utf-8").splitlines() if log.exists() else []


@needs_bash
def test_a_realm_from_before_the_mapper_gets_it_added_and_both_portals_rebound(
    tmp_path: Path,
) -> None:
    """The exact scenario this was found in: an existing realm whose `email` scope never had
    `email verified`, and whose portal clients (made before `email` existed) never defaulted to
    it."""
    calls = run_seed(tmp_path, mapper_present=False, admin_has_email=False, fde_has_email=False)
    creates = [c for c in calls if c.startswith("create client-scopes/scope-1/protocol-mappers")]
    assert len(creates) == 1
    binds = {c for c in calls if c.startswith("update clients/") and "default-client-scopes" in c}
    assert "update clients/cid-admin/default-client-scopes/scope-1 -r bullm -n" in binds
    assert "update clients/cid-fde/default-client-scopes/scope-1 -r bullm -n" in binds


@needs_bash
def test_an_already_reconciled_realm_is_untouched_idempotent(tmp_path: Path) -> None:
    """A realm imported fresh (or already reconciled by a previous seed run) already has the
    mapper and the binding: a second run changes nothing, same as every other `ensure_*` step."""
    calls = run_seed(tmp_path, mapper_present=True, admin_has_email=True, fde_has_email=True)
    assert not any("protocol-mappers" in c and c.startswith("create") for c in calls)
    assert not any("default-client-scopes/scope-1" in c for c in calls)


@needs_bash
def test_only_the_client_still_missing_email_is_rebound(tmp_path: Path) -> None:
    """Drift can be partial (one portal client edited by hand): only the client that actually
    lacks `email` is rebound, the other is left alone."""
    calls = run_seed(tmp_path, mapper_present=True, admin_has_email=False, fde_has_email=True)
    assert any(
        c == "update clients/cid-admin/default-client-scopes/scope-1 -r bullm -n" for c in calls
    )
    assert not any(c.startswith("update clients/cid-fde/default-client-scopes") for c in calls)


@needs_bash
def test_a_realm_with_no_email_scope_at_all_warns_and_is_skipped_not_crashed(
    tmp_path: Path,
) -> None:
    """Defensive: an unrecognizable realm (scope renamed/removed) must not abort the rest of the
    seed (users still need creating); it is reported, not silently ignored or fatal."""
    kcadm, _log = fake_kcadm(
        tmp_path, mapper_present=False, admin_has_email=False, fde_has_email=False
    )
    kcadm.write_text(
        kcadm.read_text().replace('echo "scope-1,email"', ": # no 'email' scope"), "utf-8"
    )
    env = {
        "KEYCLOAK_ADMIN_PASSWORD": "admin",
        "SEED_USER_PASSWORD": "pw",
        "SEED_FORCE": "1",
        "KCADM": str(kcadm),
        "PATH": "/usr/bin:/bin",
    }
    done = subprocess.run(  # noqa: S603
        ["bash", str(SEED)],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "email_verified mapper reconciliation" in done.stderr
    assert "seed complete" in done.stdout
