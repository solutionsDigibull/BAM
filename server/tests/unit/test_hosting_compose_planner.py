"""PLAN-T01..T04: synthetic Compose transport, no Docker or secret access."""

import importlib
import json
import sys
import time
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
planner = importlib.import_module("compose_planner")
GEN = Path("/run/sbam/v1-" + "a" * 32)
API_IMAGE = "registry/api@sha256:" + "b" * 64
PROXY_IMAGE = "registry/proxy@sha256:" + "c" * 64


@pytest.fixture
def setup(tmp_path: Path) -> Any:
    release = planner.ReleasePlan(
        "test-release",
        "staging",
        ("core",),
        ("compose/compose.yaml", "compose/compose.deploy.yaml", "compose/compose.staging.yaml"),
        {"SBAM_API_IMAGE": API_IMAGE},
    )
    baseline = {
        "services": {
            "api": {
                "image": API_IMAGE,
                "profiles": ["core"],
                "mem_limit": 512,
                "secrets": [{"source": "key", "target": "key"}],
                "restart": "always",
            },
            "proxy": {"image": PROXY_IMAGE, "profiles": ["core"], "restart": "always"},
        },
        "secrets": {"key": {"file": "/old/key"}},
    }
    return release, baseline, tmp_path


def invoke(setup: Any, *, mutate: Any = None, runner: Any = None, approved: Any = None) -> Any:
    release, baseline, scratch = setup
    calls: list[Any] = []

    def fake(argv: tuple[str, ...], **kwargs: Any) -> Any:
        assert argv[-3:] == ("config", "--format", "json")
        assert not {"up", "down", "build", "pull"}.intersection(argv)
        calls.append((argv, kwargs))
        model = deepcopy(baseline)
        files = [argv[i + 1] for i, value in enumerate(argv) if value == "--file"]
        if len(files) > len(release.files):
            overlay = json.loads(Path(files[-1]).read_bytes())
            for name, service in overlay["services"].items():
                model["services"][name].update(service)
            model["secrets"].update(overlay["secrets"])
            if mutate is not None:
                mutate(model)
        return planner.CommandResult(json.dumps(model).encode(), b"")

    now = time.monotonic()
    result = planner.plan_compose(
        release,
        release_dir=Path("/opt/releases/test-release"),
        generation=GEN,
        scratch=scratch,
        project="sbam",
        secret_names={"key"},
        approved_service_images=(
            {"api": API_IMAGE, "proxy": PROXY_IMAGE} if approved is None else approved
        ),
        deadline=now + 2,
        cleanup_deadline=now + 3,
        runner=fake if runner is None else runner,
    )
    return result, calls


def test_plan_t01_pinned_argv_and_environment(setup: Any) -> None:
    planned, calls = invoke(setup)
    assert len(calls) == 2
    assert planned.consumers.readers == ("api",)
    assert planned.consumers.memory == {"api": 512}
    for argv, params in calls:
        assert argv[:2] == ("/usr/bin/docker", "compose")
        assert argv[argv.index("--env-file") + 1] == str(GEN / ".compose.env")
        assert params["env"]["SBAM_SECRETS_DIR"] == str(GEN)
        assert params["env"]["SBAM_API_IMAGE"].endswith("b" * 64)
        assert params["env"]["DOCKER_HOST"] == "unix:///var/run/docker.sock"
        assert params["cwd"] == Path("/opt/releases/test-release")
    assert list(setup[2].iterdir()) == []


@pytest.mark.parametrize("memory", [256, 1024, 4096])
def test_plan_t02_selected_profile_budget(setup: Any, memory: int) -> None:
    setup[1]["services"]["api"]["mem_limit"] = memory
    planned, _ = invoke(setup)
    overlay = json.loads(planned.overlay)
    assert overlay["services"]["api"]["memswap_limit"] == memory
    assert overlay["services"]["api"]["group_add"] == ["41000"]
    assert overlay["services"]["proxy"] == {"restart": "no"}
    assert overlay["secrets"]["key"]["file"] == str(GEN / "key")


@pytest.mark.parametrize("memory", [None, 0, -1, True, "512m"])
def test_plan_t02_invalid_budget(setup: Any, memory: Any) -> None:
    setup[1]["services"]["api"]["mem_limit"] = memory
    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
        invoke(setup)
    assert list(setup[2].iterdir()) == []


def test_plan_t02_deploy_only_budget_and_group_preservation(setup: Any) -> None:
    service = setup[1]["services"]["api"]
    del service["mem_limit"]
    service["deploy"] = {"resources": {"limits": {"memory": 768}}}
    service["group_add"] = [123, "41000"]
    planned, _ = invoke(setup)
    overlay = json.loads(planned.overlay)
    assert planned.consumers.memory == {"api": 768}
    assert overlay["services"]["api"]["group_add"] == ["123", "41000"]


def test_plan_t02_conflicting_budget_refused(setup: Any) -> None:
    setup[1]["services"]["api"]["deploy"] = {"resources": {"limits": {"memory": 768}}}
    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
        invoke(setup)


@pytest.mark.parametrize("memory", ["256", "536870912", "9223372036854775807"])
def test_plan_t02_compose_decimal_byte_strings(setup: Any, memory: str) -> None:
    setup[1]["services"]["api"]["mem_limit"] = memory
    planned, _ = invoke(setup)
    assert planned.consumers.memory == {"api": int(memory)}


@pytest.mark.parametrize("memory", ["01", " 512", "512 ", "+512", "1e3", "9223372036854775808"])
def test_plan_t02_noncanonical_or_overflow_bytes_refused(setup: Any, memory: str) -> None:
    setup[1]["services"]["api"]["mem_limit"] = memory
    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
        invoke(setup)


@pytest.mark.parametrize("image", ["foreign:latest", "foreign@sha256:" + "d" * 64])
def test_plan_t01_hardcoded_baseline_image_refused(setup: Any, image: str) -> None:
    setup[1]["services"]["api"]["image"] = image
    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
        invoke(setup)


@pytest.mark.parametrize(
    "approved",
    [
        {},
        {"api": API_IMAGE},
        {"api": API_IMAGE, "proxy": PROXY_IMAGE, "extra": PROXY_IMAGE},
        {"api": API_IMAGE, "proxy": "proxy:latest"},
        {"api": API_IMAGE, "proxy": API_IMAGE},
    ],
)
def test_plan_t01_approval_inventory_exact(setup: Any, approved: Any) -> None:
    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
        invoke(setup, approved=approved)


@pytest.mark.parametrize("fault", ["image", "service", "mount", "group", "swap", "config"])
def test_plan_t03_policy_faults(setup: Any, fault: str) -> None:
    def mutate(model: Any) -> None:
        service = model["services"]["api"]
        if fault == "image":
            service["image"] = "foreign"
        elif fault == "service":
            del model["services"]["proxy"]
        elif fault == "mount":
            service["secrets"] = []
        elif fault == "group":
            service["group_add"] = []
        elif fault == "swap":
            service["memswap_limit"] = -1
        else:
            model["services"]["proxy"]["configs"] = [{"source": "settings"}]

    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
        invoke(setup, mutate=mutate)


@pytest.mark.parametrize("raw", [b"synthetic-private", b"[]", b'{"services":{},"services":{}}'])
def test_plan_t04_malformed_model_redacted(setup: Any, raw: bytes) -> None:
    def bad(*args: Any, **kwargs: Any) -> Any:
        return planner.CommandResult(raw, b"private-stderr")

    with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$") as error:
        invoke(setup, runner=bad)
    assert "private" not in str(error.value)
    assert list(setup[2].iterdir()) == []


def test_plan_t04_command_uncertainty_preserved(setup: Any) -> None:
    def bad(*args: Any, **kwargs: Any) -> Any:
        raise planner.CommandError("command_deadline", cleanup_complete=False)

    with pytest.raises(planner.CommandError, match=r"^command_deadline$") as error:
        invoke(setup, runner=bad)
    assert error.value.cleanup_complete is False
    assert list(setup[2].iterdir()) == []


@pytest.mark.parametrize("transport_failure", [False, True])
def test_plan_t04_cleanup_fault_redacted_and_uncertainty_retained(
    setup: Any, monkeypatch: pytest.MonkeyPatch, transport_failure: bool
) -> None:
    class Fault(TemporaryDirectory[str]):
        def cleanup(self) -> None:
            super().cleanup()
            raise OSError("synthetic-private-cleanup")

    monkeypatch.setattr(planner.tempfile, "TemporaryDirectory", Fault)

    def failed(*args: Any, **kwargs: Any) -> Any:
        raise planner.CommandError("command_deadline", cleanup_complete=False)

    if transport_failure:
        with pytest.raises(planner.CommandError, match=r"^command_deadline$") as error:
            invoke(setup, runner=failed)
        assert error.value.cleanup_complete is False
        assert error.value.resources_closed is False
    else:
        with pytest.raises(planner.ComposePlanError, match=r"^compose_planning_failed$"):
            invoke(setup)
    assert list(setup[2].iterdir()) == []
