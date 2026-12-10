"""Host wiring faults with private synthetic metadata; never Docker/root/real credentials."""

import importlib
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
host = importlib.import_module("host_activation")
GEN = Path("/run/sbam/v3-" + "c" * 32)
ACT = "f" * 32
IMAGE = "registry/api@sha256:" + "a" * 64
CID = "d" * 64


def config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "release": "r1",
        "environment": "staging",
        "profiles": [],
        "available_profiles": [],
        "project": "sbam",
        "files": {"compose/core.yaml": "a" * 64},
        "service_images": {"api": IMAGE},
        "starts": {
            "api": {
                "kind": "daemon",
                "command": ["/bin/app"],
                "uid": 10001,
                "gid": 10001,
                "dependencies": {},
                "ingress": True,
                "readiness": ["/bin/ready"],
            }
        },
        "isolation": {"api": {}},
        "bindings": {},
        "secret_names": ["otp_hmac_key", "login_otp_hmac_key"],
        "setting_names": ["API_MODE"],
    }


@pytest.fixture
def adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = tmp_path / "runtime"
    state = tmp_path / "state"
    runtime.mkdir()
    state.mkdir()
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(config()))
    monkeypatch.setattr(host, "ROOT", runtime)
    monkeypatch.setattr(host, "STATE", state)
    monkeypatch.setattr(host, "trusted", lambda p, limit: (p.read_bytes(), p.stat()))
    pub = SimpleNamespace(
        stage=lambda bundle, root: GEN, activation_lock=lambda root: nullcontext()
    )
    monkeypatch.setattr(host, "publisher", lambda: pub)
    monkeypatch.setattr(host, "unit_members", lambda: {host.os.getpid()})
    obj = host.HostAdapter(path, tmp_path / "synthetic-credential-directory", 1000)
    obj.activation = ACT
    return obj


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", True),
        ("release", []),
        ("project", {}),
        ("profiles", [["core"]]),
        ("secret_names", ["bad/path"]),
        ("setting_names", ["bad"]),
        ("files", {"../escape": "a" * 64}),
        ("files", {"file": True}),
    ],
)
def test_host_policy_refuses_malformed_inputs_before_effects(
    adapter: Any, field: str, value: Any
) -> None:
    data = config()
    data[field] = value
    adapter.config.write_text(json.dumps(data))
    with pytest.raises(host.ActivationError):
        host.policy(adapter.config)


def test_stale_attempt_invalidates_ready_before_refusing_retry(adapter: Any) -> None:
    (host.ROOT / "ready.json").write_text("{}")
    (host.STATE / "attempt.json").write_text(
        json.dumps({"state": "ATTEMPTING", "activation": "e" * 32})
    )
    with pytest.raises(host.ActivationError, match=r"^activation_reconciliation_required$"):
        adapter.invalidate(100)
    assert not (host.ROOT / "ready.json").exists()
    assert adapter.runtime is None


def frame() -> dict[str, Any]:
    return {
        "schema": 1,
        "revoked": True,
        "version": 3,
        "secrets": {"otp_hmac_key": "a" * 64, "login_otp_hmac_key": "b" * 64},
        "settings": "API_MODE='synthetic'\n",
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema", True),
        ("revoked", False),
        ("version", True),
        ("version", 0),
        ("secrets", {}),
        ("settings", 7),
    ],
)
def test_host_refuses_incomplete_or_unrevoked_private_bundle(
    adapter: Any, monkeypatch: pytest.MonkeyPatch, field: str, value: Any
) -> None:
    payload = frame()
    payload[field] = value
    monkeypatch.setattr(
        host,
        "run_command",
        lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(payload).encode()),
    )
    with pytest.raises(host.ActivationError):
        adapter.stage(None, 100)


def test_host_fetch_uses_private_bounded_child_then_stages(
    adapter: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []

    def run(argv: Any, **kwargs: Any) -> Any:
        calls.append((argv, kwargs))
        return SimpleNamespace(stdout=json.dumps(frame()).encode())

    monkeypatch.setattr(host, "run_command", run)
    result = adapter.stage(None, 100)
    assert result.generation == GEN and result.version == 3
    argv, args = calls[0]
    assert argv[:2] == ("/usr/bin/python3", "-I") and "--internal-fetch" in argv
    assert args["deadline"] == 100 and args["cleanup_deadline"] == 1000
    assert set(args["env"]) == {"PATH", "CREDENTIALS_DIRECTORY"}
    assert "a" * 64 not in repr(calls)


def test_partial_ready_write_never_commits_authoritative_attempt(
    adapter: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter.gates = SimpleNamespace(close_all=lambda: None)
    adapter.runtime = SimpleNamespace(created={"api": CID})
    activation = SimpleNamespace(
        release=SimpleNamespace(release="r1"),
        publication=SimpleNamespace(generation=GEN, version=3),
    )
    original = host.atomic_json

    def write(path: Path, value: Any) -> None:
        if path.name == "ready.json":
            raise OSError("synthetic-private-write-error")
        original(path, value)

    monkeypatch.setattr(host, "atomic_json", write)
    with pytest.raises(OSError):
        adapter.ready(activation, 100)
    assert json.loads((host.STATE / "active.json").read_text())["state"] == "OWNED"
    assert not (host.STATE / "attempt.json").exists()


def test_host_cleanup_preserves_primary_when_gate_close_also_fails(
    adapter: Any,
) -> None:
    def stop(deadline: float) -> None:
        raise host.ActivationError("activation_daemon_uncertain")

    def close() -> None:
        raise OSError("synthetic-private-close-error")

    adapter.runtime = SimpleNamespace(stop_owned=stop)
    adapter.gates = SimpleNamespace(close_all=close)
    with pytest.raises(host.ActivationError, match=r"^activation_daemon_uncertain$"):
        adapter.stop_owned(None, 100)


def model_case() -> Any:
    spec = host.ServiceStart("daemon", ("/bin/app",), 10001, 10001, {}, readiness=("/bin/ready",))
    expected = host.IsolationPlan((), "sbam_internal", True)
    raw = {
        "user": "10001:10001",
        "restart": "no",
        "entrypoint": [
            "/bin/sh",
            "/sbam/activation-gate.sh",
            "/sbam/activation-control",
            ACT,
            "/bin/app",
        ],
        "command": [],
        "healthcheck": {"disable": True},
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "read_only": True,
        "networks": {"internal": None},
    }
    model = {
        "services": {"api": raw},
        "networks": {"internal": {"name": "sbam_internal"}},
    }
    return model, {"api": spec}, {"api": expected}


def test_host_final_model_inventory_is_checked_before_create() -> None:
    model, specs, isolation = model_case()
    host.validate_model(model, specs, isolation, GEN, ACT)


@pytest.mark.parametrize(
    "key,value",
    [
        ("privileged", True),
        ("use_api_socket", True),
        ("provider", {"type": "external"}),
        ("depends_on", {"unapproved": {"condition": "service_started"}}),
        ("post_start", [{"command": "not-run"}]),
        ("configs", [{"source": "settings"}]),
        ("pid", "host"),
        ("cap_add", ["SYS_ADMIN"]),
        ("healthcheck", {"test": ["CMD", "app"]}),
        ("networks", {"unknown": None}),
        ("volumes", [{"type": "bind", "source": "/srv/extra", "target": "/data"}]),
    ],
)
def test_host_final_model_alternate_paths_refused(key: str, value: Any) -> None:
    model, specs, isolation = model_case()
    model["services"]["api"][key] = value
    with pytest.raises(host.ActivationError):
        host.validate_model(model, specs, isolation, GEN, ACT)


def test_controller_never_runs_outside_root_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(host.os, "geteuid", lambda: 1000)
    with pytest.raises(host.ActivationError, match=r"^activation_root_required$"):
        host.controller_prerequisites()


def test_stopping_refuses_uncommitted_receipt_without_daemon_access(
    adapter: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    (host.STATE / "active.json").write_text(
        json.dumps(
            {
                "state": "OWNED",
                "activation": ACT,
                "project": "sbam",
                "services": {"api": CID},
            }
        )
    )
    (host.STATE / "attempt.json").write_text(json.dumps({"state": "ATTEMPTING", "activation": ACT}))
    monkeypatch.setattr(host, "LocalDocker", lambda *args: pytest.fail("must not contact Docker"))
    with pytest.raises(host.ActivationError, match=r"^activation_reconciliation_required$"):
        host.stop_receipt(100)


def test_failure_persists_uncertainty_and_blocks_next_attempt(adapter: Any) -> None:
    adapter.runtime = SimpleNamespace(created={"api": CID}, creation_uncertain=True)
    (host.STATE / "attempt.json").write_text(json.dumps({"state": "COMMITTED", "activation": ACT}))
    outcome = host.Outcome("CLEANUP_REQUIRED", "recreated_failed", (), None, ("stop_owned",))
    adapter.record_failure(outcome, 100)
    failure = json.loads((host.STATE / "failure.json").read_text())
    assert failure["daemon_uncertain"] is True
    assert (
        json.loads((host.STATE / "attempt.json").read_text())["state"] == "RECONCILIATION_REQUIRED"
    )
    adapter.activation = "e" * 32
    with pytest.raises(host.ActivationError, match=r"^activation_reconciliation_required$"):
        adapter.invalidate(100)


def test_gate_close_fault_is_recorded_not_silently_ignored(adapter: Any) -> None:
    def fail() -> None:
        raise OSError("private-close-detail")

    adapter.gates = SimpleNamespace(close_all=fail)
    outcome = host.Outcome("FAILED", "planned_failed", (), None)
    with pytest.raises(host.ActivationError, match=r"^activation_gate_cleanup_uncertain$"):
        adapter.record_failure(outcome, 100)
    raw = (host.STATE / "failure.json").read_text()
    assert json.loads(raw)["gate_cleanup_uncertain"] is True
    assert "private-close-detail" not in raw


@pytest.mark.parametrize("foreign", [False, True])
def test_stop_uses_only_committed_ids_and_stops_ingress_first(
    adapter: Any, monkeypatch: pytest.MonkeyPatch, foreign: bool
) -> None:
    receipt: dict[str, Any] = {
        "state": "OWNED",
        "activation": ACT,
        "project": "sbam",
        "services": {"api": CID, "proxy": "e" * 64},
        "generation": str(GEN),
        "ingress": ["proxy"],
    }
    (host.STATE / "active.json").write_text(json.dumps(receipt))
    (host.STATE / "attempt.json").write_text(json.dumps({"state": "COMMITTED", "activation": ACT}))
    rows = {
        container: {
            "Id": container,
            "Config": {
                "Labels": {
                    "com.docker.compose.project": "sbam",
                    "com.docker.compose.service": service,
                    "com.docker.compose.oneoff": "False",
                    "org.sbam.activation": ACT,
                    "org.sbam.generation": str(GEN),
                }
            },
            "State": {"Running": True, "Restarting": False},
        }
        for service, container in receipt["services"].items()
    }
    if foreign:
        rows[CID]["Config"]["Labels"]["org.sbam.activation"] = "foreign"
    calls = []

    def command(args: tuple[str, ...], deadline: float) -> None:
        calls.append(args)
        rows[args[-1]]["State"]["Running"] = False

    fake = SimpleNamespace(inventory=lambda project, deadline: rows, command=command)
    monkeypatch.setattr(host, "LocalDocker", lambda *args, **kwargs: fake)
    if foreign:
        with pytest.raises(host.ActivationError, match=r"^activation_inventory_changed$"):
            host.stop_receipt(100)
        assert calls == []
    else:
        host.stop_receipt(100)
        assert calls == [("container", "stop", "e" * 64), ("container", "stop", CID)]
        assert json.loads((host.STATE / "stopped.json").read_text())["state"] == "STOPPED"


def test_metadata_close_fault_attempts_all_closes_and_redacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = host.os.close
    descriptors = []

    def close(fd: int) -> None:
        original(fd)
        descriptors.append(fd)
        if len(descriptors) == 1:
            raise OSError("synthetic-private-close-detail")

    monkeypatch.setattr(host.os, "close", close)
    with pytest.raises(host.ActivationError, match=r"^activation_metadata_cleanup_uncertain$"):
        host.atomic_json(tmp_path / "receipt.json", {"state": "OWNED"})
    assert len(descriptors) == 2
    assert json.loads((tmp_path / "receipt.json").read_text()) == {"state": "OWNED"}
    assert list(tmp_path.glob(".receipt*")) == []


@pytest.mark.parametrize("tamper", [False, True])
def test_host_preflight_binds_actual_release_files_recipe_and_selection(
    adapter: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tamper: bool
) -> None:
    import hashlib

    data = config()
    recipe = {key: data[key] for key in ("service_images", "starts", "isolation", "bindings")}
    receipt = {
        "release": "r1",
        "env": "staging",
        "result": "approved-bootstrap",
        "images": {"SBAM_API_IMAGE": IMAGE},
        "activation_recipe_sha256": hashlib.sha256(
            json.dumps(recipe, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
    content = {
        "release.env": f"SBAM_API_IMAGE={IMAGE}\n".encode(),
        "deployment-receipt.json": json.dumps(receipt).encode(),
        "compose/compose.yaml": b"base",
        "compose/compose.deploy.yaml": b"deploy",
        "compose/compose.staging.yaml": b"staging",
    }
    directory = tmp_path / "release"
    for name, raw in content.items():
        file = directory / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(raw)
    data["files"] = {name: hashlib.sha256(raw).hexdigest() for name, raw in content.items()}
    adapter.config.write_text(json.dumps(data))
    adapter.data, adapter.policy_hash = host.policy(adapter.config)
    adapter.release_dir = directory
    original = host.trusted
    monkeypatch.setattr(
        host,
        "trusted",
        lambda path, limit: (
            (b"synthetic-package-metadata", None)
            if path.is_relative_to(host.PACKAGE)
            else original(path, limit)
        ),
    )
    calls = []
    monkeypatch.setattr(host, "run_command", lambda argv, **kwargs: calls.append((argv, kwargs)))
    if tamper:
        (directory / "compose/compose.yaml").write_bytes(b"changed")
        with pytest.raises(host.ActivationError, match=r"^activation_release_changed$"):
            adapter.preflight(100)
    else:
        plan = adapter.preflight(100)
        assert plan.profiles == ("core",) and len(plan.files) == 3
        assert plan.images == {"SBAM_API_IMAGE": IMAGE}
    assert len(calls) == 1 and calls[0][1]["deadline"] == 100


@pytest.mark.parametrize("invalid", [False, True])
def test_host_plan_resolves_and_validates_final_model_before_lifecycle(
    adapter: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, invalid: bool
) -> None:
    """Exercise real HostAdapter.plan wiring with fake transports, not a direct checker call."""
    generation = tmp_path / "generation"
    generation.mkdir()
    publication = SimpleNamespace(generation=generation)
    consumers = host.ConsumerPlan(("api",), (), {"api": IMAGE}, {}, generation)
    monkeypatch.setattr(
        host,
        "plan_compose",
        lambda *args, **kwargs: SimpleNamespace(consumers=consumers, overlay=b"{}"),
    )
    adapter.data["isolation"] = {
        "api": {"mounts": [], "network_mode": "sbam_internal", "readonly_root": True}
    }
    gate_path = tmp_path / "gates" / ACT / "api"
    fake_gates = SimpleNamespace(
        gates={"api": SimpleNamespace(path=gate_path)}, prepare=lambda *args: None
    )
    monkeypatch.setattr(host, "ActivationGates", lambda *args: fake_gates)
    monkeypatch.setattr(host, "render_gated_overlay", lambda *args: b"{}")
    model, _, _ = model_case()
    model["services"]["api"]["volumes"] = [
        {
            "type": "bind",
            "source": str(host.PACKAGE / "activation-gate.sh"),
            "target": "/sbam/activation-gate.sh",
            "read_only": True,
        },
        {
            "type": "bind",
            "source": str(gate_path),
            "target": "/sbam/activation-control",
            "read_only": False,
        },
    ]
    if invalid:
        model["services"]["api"]["provider"] = {"type": "unapproved-execution"}
    calls = []

    def command(args: Any, deadline: float, **kwargs: Any) -> bytes:
        calls.append(args)
        assert args[-3:] == ("config", "--format", "json")
        assert "api" not in args and "create" not in args and "up" not in args
        return json.dumps(model).encode()

    fake_host = SimpleNamespace(command=command)
    monkeypatch.setattr(host, "LocalDocker", lambda *args, **kwargs: fake_host)
    original_stat = Path.stat
    client = host.ROOT / "docker-client"

    def stat(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == client:
            return SimpleNamespace(st_uid=0, st_mode=0o40700)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(
        host,
        "DockerActivation",
        lambda *args, **kwargs: SimpleNamespace(
            compose_arguments=lambda operation: ("compose", "--file", "protected-overlay", "api")
        ),
    )
    volume_checks = []
    monkeypatch.setattr(host, "validate_existing_volumes", lambda *args: volume_checks.append(args))
    connected = []

    def connect(*args: Any) -> Any:
        connected.append(args)
        return SimpleNamespace()

    monkeypatch.setattr(host, "GatedActivation", connect)
    release = host.ReleasePlan(
        "r1", "staging", ("core",), ("compose/core.yaml",), {"SBAM_API_IMAGE": IMAGE}
    )
    if invalid:
        with pytest.raises(host.ActivationError, match=r"^activation_model_privilege$"):
            adapter.plan(release, publication, 100)
        assert connected == [] and adapter.gated is None and volume_checks == []
    else:
        assert adapter.plan(release, publication, 100) is consumers
        assert len(connected) == 1 and adapter.gated is not None
        assert len(volume_checks) == 1 and volume_checks[0][0] is fake_host
    assert len(calls) == 1


@pytest.mark.parametrize(
    "fault", [None, "missing", "driver", "options", "project", "scope", "duplicate"]
)
def test_existing_volume_backend_admitted_before_mount_or_refused(fault: str | None) -> None:
    approved = host.IsolationPlan(
        (host.ApprovedMount("volume", "sbam_data", "/data", False),), "sbam_internal", False
    )
    volume: dict[str, Any] = {
        "Name": "sbam_data",
        "Driver": "local",
        "Scope": "local",
        "Options": None,
        "Project": "sbam",
    }
    if fault == "driver":
        volume["Driver"] = "remote-plugin"
    elif fault == "options":
        volume["Options"] = {"device": "/unapproved"}
    elif fault == "project":
        volume["Project"] = "foreign"
    elif fault == "scope":
        volume["Scope"] = "global"
    calls = []

    def command(args: Any, deadline: float) -> bytes:
        calls.append(args)
        if args[:2] == ("volume", "ls"):
            return (
                b""
                if fault == "missing"
                else (b'"sbam_data"\n' * (2 if fault == "duplicate" else 1))
            )
        assert args[:2] == ("volume", "inspect")
        return json.dumps(volume).encode()

    transport = SimpleNamespace(command=command)
    if fault not in (None, "missing"):
        with pytest.raises(host.ActivationError, match=r"^activation_volume_provenance$"):
            host.validate_existing_volumes(transport, {"api": approved}, "sbam", 100)
    else:
        host.validate_existing_volumes(transport, {"api": approved}, "sbam", 100)
    assert all(args[1] in {"ls", "inspect"} for args in calls)


def test_unit_command_unknown_member_prevents_spawn(
    adapter: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host, "unit_members", lambda: {host.os.getpid(), 12345})
    monkeypatch.setattr(host, "run_command", lambda *args, **kwargs: pytest.fail("must not spawn"))
    with pytest.raises(host.ActivationError, match=r"^activation_controller_children_uncertain$"):
        adapter.commands(("/bin/true",))
    assert adapter.commands.uncertain


def test_unit_command_postreturn_member_persists_refusal(
    adapter: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    members = iter(({host.os.getpid()}, {host.os.getpid(), 12345}))
    monkeypatch.setattr(host, "unit_members", lambda: next(members))
    monkeypatch.setattr(host, "run_command", lambda *args, **kwargs: host.CommandResult(b"", b""))
    with pytest.raises(host.ActivationError, match=r"^activation_controller_children_uncertain$"):
        adapter.commands(("/bin/true",))
    outcome = host.Outcome("FAILED", "preflight_failed", (), None)
    adapter.record_failure(outcome, 100)
    assert (
        json.loads((host.STATE / "failure.json").read_text())["command_cleanup_uncertain"] is True
    )
    adapter.activation = "e" * 32
    with pytest.raises(host.ActivationError, match=r"^activation_reconciliation_required$"):
        adapter.invalidate(100)


@pytest.mark.parametrize("resource_close", [False, True])
def test_unit_command_retains_primary_and_cleanup_uncertainty(
    adapter: Any, monkeypatch: pytest.MonkeyPatch, resource_close: bool
) -> None:
    failure = host.CommandError(
        "command_timeout", cleanup_complete=resource_close, resources_closed=not resource_close
    )

    def run(*args: Any, **kwargs: Any) -> Any:
        raise failure

    monkeypatch.setattr(host, "run_command", run)
    with pytest.raises(host.CommandError) as result:
        adapter.commands(("/bin/true",))
    assert result.value is failure and adapter.commands.uncertain


def test_sticky_command_uncertainty_prevents_ready(adapter: Any) -> None:
    adapter.commands.uncertain = True
    adapter.gates = SimpleNamespace(close_all=lambda: pytest.fail("must not publish"))
    with pytest.raises(host.ActivationError, match=r"^activation_controller_children_uncertain$"):
        adapter.ready(None, 100)


def test_failed_stop_persists_command_marker_and_retains_original(
    adapter: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    primary = host.CommandError("command_timeout", cleanup_complete=False)

    def stop(deadline: float, commands: Any) -> None:
        commands.uncertain = True
        raise primary

    monkeypatch.setattr(host, "_stop_receipt", stop)
    with pytest.raises(host.CommandError) as result:
        host.stop_receipt(100)
    assert result.value is primary
    assert (
        json.loads((host.STATE / "command-uncertain.json").read_text())["command_cleanup_uncertain"]
        is True
    )
    with pytest.raises(host.ActivationError, match=r"^activation_reconciliation_required$"):
        adapter.invalidate(100)


@pytest.mark.parametrize("fault", [None, "subgroup", "invalid", "duplicate", "oversize"])
def test_dedicated_unit_census_is_bounded_and_refuses_ambiguous_hierarchy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    monkeypatch.setattr(host, "CONTROL", tmp_path)
    raw = str(host.os.getpid()) + "\n"
    if fault == "subgroup":
        (tmp_path / "unexpected-subgroup").mkdir()
    elif fault == "invalid":
        raw = "not-a-pid\n"
    elif fault == "duplicate":
        raw *= 2
    elif fault == "oversize":
        raw = "1\n" * 8193
    (tmp_path / "cgroup.procs").write_text(raw)
    if fault:
        with pytest.raises(
            host.ActivationError, match=r"^activation_controller_children_uncertain$"
        ):
            host.unit_members()
    else:
        assert host.unit_members() == {host.os.getpid()}


def test_stop_marker_write_fault_preserves_primary_and_fixed_diagnostic(
    adapter: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    primary = host.CommandError("command_timeout", cleanup_complete=False)

    def stop(deadline: float, commands: Any) -> None:
        commands.uncertain = True
        raise primary

    def write(*args: Any) -> None:
        raise OSError("private-marker-write-error")

    monkeypatch.setattr(host, "_stop_receipt", stop)
    monkeypatch.setattr(host, "atomic_json", write)
    with pytest.raises(host.CommandError) as result:
        host.stop_receipt(100)
    assert result.value is primary
    assert capsys.readouterr().err == "Hosting stop: metadata_write_uncertain\n"


def test_first_fault_survives_repeated_clean_refusals_without_attempt_marker(adapter: Any) -> None:
    adapter.runtime = SimpleNamespace(created={"api": CID}, creation_uncertain=True)
    first = host.Outcome("CLEANUP_REQUIRED", "first_fault", (), None, ("stop_owned",))
    adapter.record_failure(first, 100)
    barrier = host.STATE / "reconciliation-required.json"
    original = barrier.read_bytes()
    retained = json.loads(original)
    assert retained["attempt"] is None
    assert retained["first_failure"]["activation"] == ACT
    assert retained["first_failure"]["services"] == {"api": CID}
    adapter.runtime = None
    for activation in (ACT, "e" * 32, "a" * 32):
        adapter.activation = activation
        with pytest.raises(host.ActivationError, match="activation_reconciliation_required"):
            adapter.invalidate(100)
        adapter.record_failure(host.Outcome("FAILED", "refused", (), None), 100)
        assert barrier.read_bytes() == original
    assert json.loads((host.STATE / "failure.json").read_text())["error"] == "refused"


def test_legacy_uncertainty_is_retained_before_latest_failure_overwrite(adapter: Any) -> None:
    original = {"activation": "e" * 32, "daemon_uncertain": True, "services": {"api": CID}}
    (host.STATE / "failure.json").write_text(json.dumps(original))
    attempt = {
        "state": "ATTEMPTING",
        "activation": "e" * 32,
        "generation": str(GEN),
        "policy_sha256": "b" * 64,
        "services": {"api": CID},
    }
    (host.STATE / "attempt.json").write_text(json.dumps(attempt))
    adapter.record_failure(host.Outcome("FAILED", "new_refusal", (), None), 100)
    retained = json.loads((host.STATE / "reconciliation-required.json").read_text())
    assert retained["first_failure"] == original and retained["attempt"] == attempt


def test_barrier_write_failure_cannot_erase_previous_uncertainty(
    adapter: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    previous = host.STATE / "failure.json"
    previous.write_text(json.dumps({"activation": "e" * 32, "gate_cleanup_uncertain": True}))
    original = previous.read_bytes()
    real = host.atomic_json

    def fail_barrier(path: Path, value: dict[str, Any]) -> None:
        if path.name == "reconciliation-required.json":
            raise host.ActivationError("activation_metadata_write_uncertain")
        real(path, value)

    monkeypatch.setattr(host, "atomic_json", fail_barrier)
    with pytest.raises(host.ActivationError, match="activation_metadata_write_uncertain"):
        adapter.record_failure(host.Outcome("FAILED", "new_refusal", (), None), 100)
    assert previous.read_bytes() == original


def test_latest_failure_write_failure_leaves_first_fault_barrier(
    adapter: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = host.atomic_json

    def fail_latest(path: Path, value: dict[str, Any]) -> None:
        if path.name == "failure.json":
            raise host.ActivationError("activation_metadata_write_uncertain")
        real(path, value)

    monkeypatch.setattr(host, "atomic_json", fail_latest)
    adapter.commands.uncertain = True
    with pytest.raises(host.ActivationError, match="activation_metadata_write_uncertain"):
        adapter.record_failure(host.Outcome("FAILED", "original", (), None), 100)
    retained = json.loads((host.STATE / "reconciliation-required.json").read_text())
    assert retained["first_failure"]["command_cleanup_uncertain"] is True
    with pytest.raises(host.ActivationError, match="activation_reconciliation_required"):
        adapter.invalidate(100)


def test_ready_cannot_bypass_retained_fault_even_in_same_activation(adapter: Any) -> None:
    (host.STATE / "reconciliation-required.json").write_text(json.dumps({"schema": 1}))
    with pytest.raises(host.ActivationError, match="activation_reconciliation_required"):
        adapter.ready(SimpleNamespace(), 100)
    assert not (host.ROOT / "ready.json").exists()


def test_publication_uncertainty_is_sticky_even_without_daemon_or_cleanup_fault(
    adapter: Any,
) -> None:
    outcome = host.Outcome("FAILED", "publication", (), None, (), True)
    adapter.record_failure(outcome, 100)
    retained = json.loads((host.STATE / "reconciliation-required.json").read_text())
    assert retained["first_failure"]["publication_uncertain"] is True
    with pytest.raises(host.ActivationError, match="activation_reconciliation_required"):
        adapter.invalidate(100)
