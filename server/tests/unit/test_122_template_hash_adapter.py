"""#122: the CubeSandbox adapter refuses a VM from a stale template build.

The alias only names the runtime digest, so a template built from an older harness, base or
Dockerfile is still found. The adapter reads `/etc/sbam-template` in every new VM: another hash, or
none (a template from before #122), is TEMPLATE_DIGEST_MISMATCH. The VM is destroyed before anything
runs in it, and the run ends as an infrastructure error that never spends a correction.
"""

import asyncio
from typing import Any

import pytest
from sbam_contracts.build import TESTS_FAILED
from sbam_contracts.sandbox import InfraReason
from sbam_workers.sandbox.activity import SANDBOX_UNAVAILABLE, unavailable
from sbam_workers.sandbox.backend import SandboxInfraError
from sbam_workers.sandbox.cube_backend import (
    SYSTEM_USER,
    CubeSandboxBackend,
    CubeSettings,
)
from sbam_workers.sandbox.executor import execute
from sbam_workers.sandbox.template_build import TEMPLATE_BUILD_HASH, TEMPLATE_HASH_PATH
from test_e13_2_cube_backend import FakeBox, FakeSandbox, sdk, spec
from test_e13_2_executor import make_run, no_egress, public_resolver

OTHER = "sha256:" + "c" * 64


def backend(expected: str = TEMPLATE_BUILD_HASH) -> CubeSandboxBackend:
    return CubeSandboxBackend(
        CubeSettings("http://cube:3000", proxy_node_ip="10.0.0.9", template_build_hash=expected),
        sdk(),
    )


def template_says(monkeypatch: pytest.MonkeyPatch, value: str | None) -> list[FakeBox]:
    """Every VM the fake host makes from now on has this `/etc/sbam-template` (None: no file)."""
    made: list[FakeBox] = []
    create = FakeSandbox.create.__func__  # type: ignore[attr-defined]

    def patched(cls: type[FakeSandbox], /, template: str | None = None, **kwargs: Any) -> FakeBox:
        box: FakeBox = create(cls, template, **kwargs)
        if value is None:
            box.fs.pop(TEMPLATE_HASH_PATH, None)
        else:
            box.fs[TEMPLATE_HASH_PATH] = value
        made.append(box)
        return box

    monkeypatch.setattr(FakeSandbox, "create", classmethod(patched))
    return made


def test_122_t13_a_current_template_is_used() -> None:
    b = backend()
    vm = asyncio.run(b.create(spec()))
    assert vm.vm_id == "vm-1"
    assert FakeSandbox.boxes["vm-1"].killed == 0


@pytest.mark.parametrize(
    ("recorded", "why"),
    [
        (None, "built before #122"),  # an old template: no /etc/sbam-template at all
        ("", "another harness"),
        (OTHER + "\n", "another harness"),
        ("not a hash\n", "another harness"),
    ],
)
def test_122_t14_a_stale_or_unmarked_template_is_refused_and_its_vm_destroyed(
    monkeypatch: pytest.MonkeyPatch, recorded: str | None, why: str
) -> None:
    b = backend()
    made = template_says(monkeypatch, recorded)
    with pytest.raises(SandboxInfraError) as caught:
        asyncio.run(b.create(spec()))
    assert caught.value.reason is InfraReason.TEMPLATE_DIGEST_MISMATCH
    assert why in str(caught.value) and "sandbox-template.sh" in str(caught.value)
    assert made[0].killed == 1  # nothing may run in it
    assert made[0].runs == [] and made[0].writes == []
    assert b._live == {}  # the worker holds no VM it may not use


def test_122_t15_the_worker_compares_with_its_own_expected_hash() -> None:
    b = backend(expected=OTHER)  # the template is current; this worker expects another build
    with pytest.raises(SandboxInfraError) as caught:
        asyncio.run(b.create(spec()))
    assert caught.value.reason is InfraReason.TEMPLATE_DIGEST_MISMATCH
    assert FakeSandbox.boxes["vm-1"].killed == 1


def test_122_t16_the_hash_file_is_read_as_root(monkeypatch: pytest.MonkeyPatch) -> None:
    users: list[str | None] = []
    b = backend()
    made = template_says(monkeypatch, TEMPLATE_BUILD_HASH + "\n")
    asyncio.run(b.create(spec()))
    original = made[0].files.read

    def read(path: str, *, user: str | None = None) -> str:
        users.append(user)
        return original(path, user=user)

    made[0].files.read = read  # type: ignore[method-assign]
    asyncio.run(b._current_template(made[0]))
    assert users == [SYSTEM_USER]


def test_122_t17_a_stale_template_ends_the_run_as_infra_never_a_correction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the executor and the activity's error mapping: no VM survives, nothing ran, and the
    error is SandboxUnavailable (TESTING_BLOCKED), not TESTS_FAILED (the corrector's input).
    """
    b = backend()
    made = template_says(monkeypatch, None)
    with pytest.raises(SandboxInfraError) as caught:
        asyncio.run(execute(make_run(), b, egress_reader=no_egress, resolver=public_resolver))
    assert caught.value.reason is InfraReason.TEMPLATE_DIGEST_MISMATCH
    assert made[0].killed == 1 and made[0].runs == []
    error = unavailable(caught.value.reason)
    assert error.type == SANDBOX_UNAVAILABLE and error.type != TESTS_FAILED
    assert error.non_retryable  # a retry cannot fix a template: it parks until the host is rebuilt
