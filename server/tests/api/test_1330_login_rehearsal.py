"""The disposable rehearsal uses real BAM verifier/assurance and refuses unsafe execution."""

import importlib.util
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sbam_api.core.auth import TokenVerifier
from test_auth import ISSUER, Realm

VERIFY = Path(__file__).parents[3] / "compose/keycloak/email-otp/verify"


@pytest.fixture
def helper() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "rehearsal_assurance_api", VERIFY / "assurance_api.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def signed(realm: Realm, **overrides: Any) -> str:
    return realm.token(
        **{
            "azp": "sbam-admin",
            "realm_access": {"roles": ["sbam-admin"]},
            "acr": "2",
            "auth_time": int(time.time()),
            "email_verified": True,
            "email": "fixture@example.test",
            "sid": "fixture-session",
            **overrides,
        }
    )


def test_realm_t06_uses_actual_verifier_and_live_authorization(
    helper: ModuleType,
) -> None:
    realm = Realm()
    assert isinstance(helper.token_verifier(ISSUER, realm.jwks()), TokenVerifier)
    allowed = [True]
    with TestClient(helper.app_for(ISSUER, realm.jwks(), lambda *_: allowed[0])) as client:
        headers = {"Authorization": f"Bearer {signed(realm)}"}
        assert client.get("/admin/verification", headers=headers).status_code == 200
        allowed[0] = False
        assert client.get("/admin/verification", headers=headers).status_code == 403


@pytest.mark.parametrize(
    "changes",
    [
        {"email_verified": False},
        {"auth_time": None},
        {"acr": "1"},
        {"auth_time": int(time.time()) - 301},
        {"aud": "sbam-admin"},
    ],
)
def test_realm_t06_real_policy_rejects_unproven_or_old_claims(
    helper: ModuleType, changes: dict[str, Any]
) -> None:
    realm = Realm()
    with TestClient(helper.app_for(ISSUER, realm.jwks(), lambda *_: True)) as client:
        response = client.get(
            "/admin/verification",
            headers={"Authorization": f"Bearer {signed(realm, **changes)}"},
        )
        assert response.status_code == 401


def test_realm_t07_refresh_does_not_extend_authentication_age(helper: ModuleType) -> None:
    realm = Realm()
    now = int(time.time())
    original = signed(realm, iat=now - 2, auth_time=now - 20)
    refreshed = signed(realm, iat=now - 1, auth_time=now - 20)
    helper.check_refreshed_authentication(ISSUER, realm.jwks(), original, refreshed)
    with pytest.raises(RuntimeError, match="preserve"):
        helper.check_refreshed_authentication(
            ISSUER, realm.jwks(), original, signed(realm, iat=now - 1, auth_time=now - 10)
        )


@pytest.mark.parametrize("same_token", [False, True])
def test_realm_t07_same_or_nonadvancing_issuance_is_not_refresh_proof(
    helper: ModuleType, same_token: bool
) -> None:
    realm = Realm()
    now = int(time.time())
    original = signed(realm, iat=now - 2, auth_time=now - 20)
    after = (
        original if same_token else signed(realm, iat=now - 2, auth_time=now - 20, jti="distinct")
    )
    with pytest.raises(RuntimeError, match="issuance"):
        helper.check_refreshed_authentication(ISSUER, realm.jwks(), original, after)


def test_realm_t08_optimized_python_is_refused_before_writing(tmp_path: Path) -> None:
    output = tmp_path / "realm.json"
    result = subprocess.run(  # noqa: S603 - fixed script and synthetic output path
        [
            sys.executable,
            "-O",
            str(VERIFY / "login-rehearsal.py"),
            "realm",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0 and not output.exists()
    assert "requires Python assertions enabled" in result.stderr


@pytest.mark.parametrize("verification_exit", [0, 1])
@pytest.mark.parametrize("ownership_conflict", [False, True])
def test_realm_t08_cleanup_continues_after_one_container_removal_fails(
    tmp_path: Path,
    verification_exit: int,
    ownership_conflict: bool,
) -> None:
    import os

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    folder, log = tmp_path / "fixture", tmp_path / "calls"
    scripts = {
        "docker": """#!/bin/bash
printf '%s\\n' "$*" >> "$HARNESS_LOG"
for arg in "$@"; do
  case "$arg" in sbam.rehearsal=*) echo "${arg#*=}" > "$HARNESS_LABEL";; esac
done
case "$1 $2" in
  'network create') echo synthetic-network;;
  'network inspect') cat "$HARNESS_LABEL";;
  'inspect --type')
    if [[ "${!#}" = *-kc && "$HARNESS_CONFLICT" = 1 ]]; then echo unowned;
    else cat "$HARNESS_LABEL"; fi;;
  'network rm') exit 0;;
  'run -d') n=$(cat "$HARNESS_COUNT" 2>/dev/null || echo 0); n=$((n+1))
    echo "$n" > "$HARNESS_COUNT"; echo "container$n";;
  'port '*) echo 127.0.0.1:55555;;
  'rm -f') case "$3" in *-kc) exit 1;; *) exit 0;; esac;;
  *) exit 0;;
esac
""",
        "mktemp": '#!/bin/bash\nmkdir -p "$HARNESS_TEMP"\nprintf "%s\\n" "$HARNESS_TEMP"\n',
        "openssl": '#!/bin/bash\ntouch "$HARNESS_TEMP/key.pem" "$HARNESS_TEMP/cert.pem"\n',
        "fixture-python": """#!/bin/bash
if [ "$1" = -c ]; then exit 0; fi
if [ "$2" = realm ]; then echo '{}' > "$3"; exit 0; fi
exit "$HARNESS_VERIFY_EXIT"
""",
    }
    for name, content in scripts.items():
        path = bin_dir / name
        path.write_text(content)
        path.chmod(0o755)
    result = subprocess.run(  # noqa: S603 - fixed runner, synthetic executable fixtures
        [
            "/bin/bash",
            str(VERIFY / "run-login-rehearsal.sh"),
            str(bin_dir / "fixture-python"),
        ],
        env={
            **os.environ,
            "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
            "HARNESS_TEMP": str(folder),
            "HARNESS_LOG": str(log),
            "HARNESS_COUNT": str(tmp_path / "count"),
            "HARNESS_LABEL": str(tmp_path / "label"),
            "HARNESS_VERIFY_EXIT": str(verification_exit),
            "HARNESS_CONFLICT": str(int(ownership_conflict)),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    calls = log.read_text().splitlines()
    assert result.returncode != 0
    tag = (tmp_path / "label").read_text().strip()
    expected = [f"rm -f {tag}-pg", f"rm -f {tag}-mail"]
    if not ownership_conflict:
        expected.insert(0, f"rm -f {tag}-kc")
    assert [line for line in calls if line.startswith("rm -f")] == expected
    assert f"network rm {tag}" in calls
    assert not folder.exists()
