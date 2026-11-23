"""#795 phase D1, items 14 and 15: the `keycloak` database is backed up and restored, and Keycloak
serves health and metrics on its management port, which stays internal."""

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
COMPOSE = REPO / "compose"


def databases(script: str) -> list[str]:
    found = re.search(r"^DATABASES=\(([^)]*)\)", (REPO / script).read_text("utf-8"), re.M)
    assert found, f"{script} has no DATABASES list"
    return found[1].split()


def test_795_d_t01_the_keycloak_database_is_in_the_backup_and_the_restore_drill() -> None:
    backed_up = databases("scripts/backup.sh")
    assert "keycloak" in backed_up
    assert databases("scripts/restore-drill.sh") == backed_up  # every dump is restored
    drill = (REPO / "docs/runbooks/restore-drill.md").read_text("utf-8")
    assert "## Check the Keycloak realm" in drill
    assert "kcadm.sh get users/count -r bullm" in drill  # the realm restore check is written down


def keycloak() -> dict:  # type: ignore[type-arg]
    service: dict = yaml.safe_load((COMPOSE / "compose.yaml").read_text("utf-8"))["services"][  # type: ignore[type-arg]
        "keycloak"
    ]
    return service


def test_795_d_t02_health_and_metrics_are_on_and_the_healthcheck_asks_ready_on_9000() -> None:
    service = keycloak()
    env = service["environment"]
    assert env["KC_HEALTH_ENABLED"] == "true"
    assert env["KC_METRICS_ENABLED"] == "true"
    check = " ".join(service["healthcheck"]["test"])
    assert "/dev/tcp/127.0.0.1/9000" in check and "/health/ready" in check


def test_795_d_t03_the_management_port_is_never_published() -> None:
    assert not any("9000" in str(p) for p in keycloak().get("ports", []))
    deploy = (COMPOSE / "compose.deploy.yaml").read_text("utf-8")
    block = deploy.split("\n  keycloak:\n", 1)[1].split("\n  # ---", 1)[0]
    assert ":9000" not in block  # deploy publishes 8080 on the Netbird address only
    assert "KC_METRICS_ENABLED" not in block  # inherited from compose.yaml, not reset
    assert "KC_HEALTH_ENABLED" not in block
