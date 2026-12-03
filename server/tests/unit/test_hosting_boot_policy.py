"""#1382: pure synthetic boot-plan validation; no services or credentials."""

import importlib
import sys
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
policy = importlib.import_module("boot_policy")
BootPolicyError = policy.BootPolicyError
consumer_plan = policy.consumer_plan
release_plan = policy.release_plan

GEN = Path("/run/sbam/v3-" + "a" * 32)
IMAGE = "registry.test:5000/sbam/api@sha256:" + "a" * 64
MANIFEST = "SBAM_API_IMAGE=" + IMAGE


def receipt() -> dict[str, Any]:
    return {
        "release": "r1",
        "env": "dev",
        "result": "deployed",
        "images": {"SBAM_API_IMAGE": IMAGE},
    }


def model() -> dict[str, Any]:
    return {
        "services": {
            "api": {
                "image": IMAGE,
                "profiles": ["core"],
                "restart": "on-failure:3",
                "secrets": [{"source": "db_password"}],
                "group_add": ["41000"],
                "mem_limit": 1024,
                "memswap_limit": 1024,
                "volumes": [{"type": "volume", "source": "data", "target": "/data"}],
            },
            "optional": {"image": IMAGE, "profiles": ["other"]},
            "proxy": {"image": IMAGE, "restart": "no"},
        },
        "secrets": {"db_password": {"file": str(GEN / "db_password")}},
        "volumes": {"data": {}},
    }


def plan(final: Any, baseline: dict[str, Any] | None = None) -> Any:
    return consumer_plan(baseline or model(), final, ("core",), GEN, {"db_password"})


def test_bootpol_t01_order_receipt_and_immutable_release() -> None:
    result = release_plan("r1", "dev", ("sandbox-local",), {"sandbox-local"}, MANIFEST, receipt())
    assert result.profiles == ("core", "sandbox-local")
    assert result.files == (
        "compose/compose.yaml",
        "compose/compose.deploy.yaml",
        "compose/compose.sandbox-local.yaml",
        "compose/compose.deploy.sandbox-local.yaml",
        "compose/compose.dev.yaml",
    )
    with pytest.raises(TypeError):
        cast(Any, result.images)["changed"] = "unsafe"
    approved = receipt() | {"result": "approved-bootstrap"}
    with pytest.raises(BootPolicyError, match="unverified_release"):
        release_plan("r1", "dev", (), set(), MANIFEST, approved)
    assert release_plan("r1", "dev", (), set(), MANIFEST, approved, bootstrap=True)


@pytest.mark.parametrize(
    "manifest",
    [
        "",
        MANIFEST + "\n" + MANIFEST,
        "TOKEN=synthetic-sensitive",
        MANIFEST.replace("a" * 64, "0" * 64),
        MANIFEST.replace("@sha256:" + "a" * 64, ":latest"),
        MANIFEST + "\nexport SBAM_WEB_IMAGE=x",
        "\ud800",
        "x" * 65537,
    ],
)
def test_bootpol_t01_invalid_manifest_masked(manifest: str) -> None:
    with pytest.raises(BootPolicyError, match=r"^invalid_manifest$"):
        release_plan("r1", "dev", (), set(), manifest, receipt())


@pytest.mark.parametrize(
    "release,env,profiles",
    [
        ("../r1", "dev", ()),
        ("r1", "unknown", ()),
        ("r1", "dev", ("core",)),
        ("r1", "dev", ("unknown",)),
        ("r1", "dev", ("sandbox-local", "sandbox-local")),
        ("r1", "prod", ("sandbox-local",)),
        ("r1", "dev", ("../escape",)),
    ],
)
def test_bootpol_t01_selection_rejected(release: str, env: str, profiles: tuple[str, ...]) -> None:
    with pytest.raises(BootPolicyError, match="invalid_release_selection"):
        release_plan(release, env, profiles, {"sandbox-local"}, MANIFEST, receipt())


@pytest.mark.parametrize(
    "field,value",
    [("release", "other"), ("env", "prod"), ("images", {}), ("result", "failed")],
)
def test_bootpol_t01_receipt_binding(field: str, value: Any) -> None:
    with pytest.raises(BootPolicyError, match="unverified_release"):
        release_plan("r1", "dev", (), set(), MANIFEST, receipt() | {field: value})


def test_bootpol_t02_inventory_and_plan_do_not_alias_inputs() -> None:
    final = model()
    result = plan(final)
    assert result.services == ("api", "proxy")
    assert result.readers == ("api",)
    assert result.memory == {"api": 1024}
    final["services"]["api"]["image"] = "changed"
    assert result.images["api"] == IMAGE
    with pytest.raises(TypeError):
        result.memory["api"] = 0


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("image", "changed", "release_image_changed"),
        ("group_add", [], "reader_group_mismatch"),
        ("restart", "always", "unsafe_restart"),
        ("restart", "unless-stopped", "unsafe_restart"),
        ("restart", "on-failure:0", "unsafe_restart"),
        ("mem_limit", 0, "unsafe_reader_memory"),
        ("mem_limit", True, "unsafe_reader_memory"),
        ("memswap_limit", -1, "unsafe_reader_memory"),
        ("memswap_limit", 2048, "unsafe_reader_memory"),
        ("deploy", {"resources": {"limits": {"memory": True}}}, "unsafe_reader_memory"),
        ("privileged", True, "reader_escape"),
        ("cap_add", ["SYS_ADMIN"], "reader_escape"),
        ("pid", "service:other", "reader_escape"),
        ("ipc", "container:abc", "reader_escape"),
        ("network_mode", {"bad": "synthetic-sensitive"}, "reader_escape"),
        ("cgroup", "host", "reader_escape"),
        ("volumes_from", ["other"], "reader_escape"),
        ("devices", ["/dev/mem"], "reader_escape"),
        ("use_api_socket", True, "reader_escape"),
    ],
)
def test_bootpol_t02_t03_consumer_faults(field: str, value: Any, error: str) -> None:
    final = model()
    final["services"]["api"][field] = value
    with pytest.raises(BootPolicyError, match="^" + error + "$"):
        plan(final)


@pytest.mark.parametrize(
    "source",
    [
        "/",
        "/run/sbam",
        str(GEN),
        "/run",
        "/safe/../run/sbam",
        "/proc",
        "/sys/fs/cgroup",
        "/dev/mem",
        "/etc/sbam",
        "/etc",
        "/var/run",
        "/var/run/docker.sock",
        "relative",
    ],
)
def test_bootpol_t02_reader_binds_rejected(source: str) -> None:
    baseline = model()
    baseline["services"]["api"]["volumes"] = [{"type": "bind", "source": source}]
    with pytest.raises(BootPolicyError, match="unsafe_reader_bind"):
        plan(deepcopy(baseline), baseline)


@pytest.mark.parametrize(
    "definition",
    [
        {"external": True},
        {"driver_opts": {"device": "/run/sbam"}},
        {"driver": "foreign"},
    ],
)
def test_bootpol_t02_named_volume_cannot_hide_bind(definition: dict[str, Any]) -> None:
    final = model()
    final["volumes"]["data"] = definition
    with pytest.raises(BootPolicyError, match="unsafe_reader_volume"):
        plan(final)


def test_bootpol_t02_exact_bindings_generation_and_inventory() -> None:
    mutations: list[tuple[Callable[[dict[str, Any]], Any], str]] = [
        (lambda m: m["services"].pop("proxy"), "service_inventory_changed"),
        (lambda m: m["services"]["api"].update(secrets=[]), "consumer_mounts_changed"),
        (
            lambda m: m["secrets"]["db_password"].update(file="/run/sbam/current/db_password"),
            "unpinned_secret_mount",
        ),
        (
            lambda m: m["services"]["proxy"].update(group_add=[41000]),
            "reader_group_mismatch",
        ),
    ]
    for mutation, error in mutations:
        final = model()
        mutation(final)
        with pytest.raises(BootPolicyError, match=error):
            plan(final)


@pytest.mark.parametrize("limit", [512, 2048, 4096])
def test_bootpol_t03_profile_budget_used_without_hardcoded_value(limit: int) -> None:
    final = model()
    final["services"]["api"].update(mem_limit=limit, memswap_limit=limit)
    assert plan(final).memory["api"] == limit
    del final["services"]["api"]["mem_limit"]
    final["services"]["api"]["deploy"] = {"resources": {"limits": {"memory": limit}}}
    assert plan(final).memory["api"] == limit


def test_bootpol_t04_malformed_and_traversal_fail_closed() -> None:
    malformed: list[Any] = [None, [], {"services": []}, {"services": {"api": []}}]
    for bad in malformed:
        with pytest.raises(BootPolicyError):
            plan(bad)
    final = model()
    final["services"]["api"]["secrets"] = [{"source": "../escape"}]
    with pytest.raises(BootPolicyError, match="invalid_secret_mount"):
        plan(final)
    with pytest.raises(BootPolicyError, match="invalid_generation"):
        consumer_plan(model(), model(), ("core",), Path("/outside/generation"), {"db_password"})


@pytest.mark.parametrize(
    "secrets",
    [
        [{"source": "db_password", "mode": 511}],
        [{"source": "db_password", "target": "../escape"}],
        [
            {"source": "db_password", "target": "same"},
            {"source": "another", "target": "same"},
        ],
    ],
)
def test_bootpol_t02_secret_options_and_target_collisions(
    secrets: list[dict[str, Any]],
) -> None:
    final = model()
    final["services"]["api"]["secrets"] = secrets
    with pytest.raises(BootPolicyError):
        plan(final)


@pytest.mark.parametrize("service", ["api", "proxy"])
@pytest.mark.parametrize("filename", ["db_password", ".compose.env"])
@pytest.mark.parametrize("in_baseline", [False, True])
def test_bootpol_t02_configs_cannot_bypass_reader_policy(
    service: str, filename: str, in_baseline: bool
) -> None:
    baseline = model()
    final = deepcopy(baseline)
    final["configs"] = {"hidden": {"file": str(GEN / filename)}}
    final["services"][service]["configs"] = [{"source": "hidden", "target": "/hidden"}]
    if in_baseline:
        baseline = deepcopy(final)
    with pytest.raises(BootPolicyError, match="unsupported_config_mount"):
        plan(final, baseline)


@pytest.mark.parametrize("configs", [None, {}, "synthetic-sensitive", ["external-config"]])
def test_bootpol_t04_malformed_or_external_configs_rejected(configs: Any) -> None:
    final = model()
    final["services"]["proxy"]["configs"] = configs
    with pytest.raises(BootPolicyError, match="unsupported_config_mount"):
        plan(final)


@pytest.mark.parametrize("hook", ["pre_start", "post_start", "pre_stop"])
@pytest.mark.parametrize(
    "value",
    [
        [{"command": "true", "privileged": True}],
        [{"command": "true", "container": {"privileged": True}}],
        [{"command": "true"}],
        None,
        {},
        "synthetic-sensitive",
    ],
)
def test_bootpol_t02_reader_lifecycle_hooks_rejected(hook: str, value: Any) -> None:
    final = model()
    final["services"]["api"][hook] = value
    with pytest.raises(BootPolicyError, match="reader_escape"):
        plan(final)


@pytest.mark.parametrize("rules", [["a *:* rwm"], ["c 1:3 mr"], None, {}, "synthetic-sensitive"])
def test_bootpol_t02_reader_device_cgroup_rules_rejected(rules: Any) -> None:
    final = model()
    final["services"]["api"]["device_cgroup_rules"] = rules
    with pytest.raises(BootPolicyError, match="reader_escape"):
        plan(final)


def test_bootpol_t02_empty_optional_reader_hooks_permitted() -> None:
    final = model()
    for key in ("pre_start", "post_start", "pre_stop", "device_cgroup_rules"):
        final["services"]["api"][key] = []
    assert plan(final).readers == ("api",)
