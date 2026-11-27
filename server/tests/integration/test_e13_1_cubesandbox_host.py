"""E13.1-T01..T09 (except T05): the CubeSandbox host acceptance suite (#122).

Everything here is the product's own code against a real host: the adapter is `make_sandbox` from
the worker's settings (`CubeSandboxBackend` + the configured egress reader), the network plan is
`plan_network`, the hosts file is `render_hosts`, the reaper is `reap` and the classifier is
`classify`. Nothing is faked. The pytest process plays the test worker: it reaches CubeAPI and
CubeProxy itself; the Compose stack is not needed.

T05 (the host API is not reachable from outside the policy) is a network check from another
machine, not something this process can show: it is the manual step in docs/runbooks/sandbox-host.md
("Running the E13.1 host acceptance suite").

The suite SKIPS unless `SANDBOX_MODE=CUBESANDBOX` is set in this process's environment (CI and
laptops have no KVM host). Once it is set it never skips: a missing setting, an unreachable host or
a wrong answer FAILS.

Settings (names only; values belong in the host's own environment):
  SANDBOX_MODE=CUBESANDBOX, CUBE_API_URL, CUBE_PROXY_NODE_IP, optional CUBE_PROXY_PORT_HTTP,
  CUBE_SANDBOX_DOMAIN, CUBE_API_KEY; SANDBOX_EGRESS_URL + SANDBOX_EGRESS_TOKEN (or
  SANDBOX_EGRESS_LOG_PATH); SBAM_CUBE_RUNTIME_DIGEST (the READY template's runtime digest);
  MOCK_API_URL + MOCK_API_IP (the allow-listed egress target, a dedicated address);
  optional SBAM_CUBE_HOST_IP (T04: the host's own address as a VM would see it; defaults to
  CUBE_PROXY_NODE_IP and must not be loopback) and SBAM_E13_1_BLOCKED_TARGET (T03: a public
  `ip:port` that is not allow-listed; default 1.1.1.1:80).
"""

import asyncio
import ipaddress
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import pytest
from sbam_contracts.sandbox import (
    VM_TAG_KEY,
    EgressEvent,
    EgressPolicy,
    EgressVerdict,
    FailureCategory,
    InfraReason,
    SandboxLimits,
    SandboxMode,
    normalize_digest,
    template_alias,
)
from sbam_workers.sandbox.activity import mock_api_of
from sbam_workers.sandbox.backend import ExecResult, SandboxInfraError, VmHandle, VmSpec
from sbam_workers.sandbox.classify import blocked, classify
from sbam_workers.sandbox.cube_backend import CubeSandboxBackend, CubeSettings
from sbam_workers.sandbox.executor import HOSTS_PATH, RUNTIME_PATH
from sbam_workers.sandbox.factory import Sandbox, make_sandbox, problem
from sbam_workers.sandbox.policy import (
    EgressPolicyError,
    MockApi,
    plan_network,
    render_hosts,
)
from sbam_workers.sandbox.reaper import REAP_EVERY, reap
from sbam_workers.settings import WorkerSettings

# --- opting in --------------------------------------------------------------------------------

DIGEST_VAR = "SBAM_CUBE_RUNTIME_DIGEST"
REQUIRED_VARS = (
    "SANDBOX_MODE=CUBESANDBOX",
    "CUBE_API_URL",
    "CUBE_PROXY_NODE_IP",
    "SANDBOX_EGRESS_URL and SANDBOX_EGRESS_TOKEN (or SANDBOX_EGRESS_LOG_PATH)",
    DIGEST_VAR,
    "MOCK_API_URL",
    "MOCK_API_IP",
)
RUNBOOK = "docs/runbooks/sandbox-host.md (Running the E13.1 host acceptance suite)"
OPTED_IN = os.environ.get("SANDBOX_MODE", "").strip() == SandboxMode.CUBESANDBOX.value
SKIP_REASON = (
    "CubeSandbox host is not configured (E13.1 acceptance, mode CUBESANDBOX): set "
    + ", ".join(REQUIRED_VARS)
    + "; optional CUBE_PROXY_PORT_HTTP, CUBE_SANDBOX_DOMAIN, CUBE_API_KEY, SBAM_CUBE_HOST_IP, "
    + f"SBAM_E13_1_BLOCKED_TARGET. See {RUNBOOK}"
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not OPTED_IN, reason=SKIP_REASON),
]

METADATA_IP = "169.254.169.254"
EVIDENCE_WAIT_S = 90.0  # the collector joins its logs after the VM is gone
GONE_WAIT_S = 60.0
EXEC_TIMEOUT_S = 60.0
MAX_OUTPUT = 64 * 1024
ONE_GIB_MB = 1024

# What the VM runs: fixed programs, every value an argv element (the adapter quotes them).
CONNECT = """
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
try:
    s = socket.create_connection((host, port), timeout=5)
    s.sendall(b"GET / HTTP/1.0\\r\\nHost: " + host.encode() + b"\\r\\n\\r\\n")
    first = s.recv(64).split(b"\\r\\n")[0].decode("ascii", "replace")
    print("CONNECTED", first)
except OSError as exc:
    print("REFUSED", type(exc).__name__)
"""
RESOLVE = """
import socket, sys
try:
    found = socket.getaddrinfo(sys.argv[1], 80, socket.AF_INET)
    print("RESOLVED", sorted({a[4][0] for a in found}))
except OSError as exc:
    print("UNRESOLVED", type(exc).__name__)
"""
ALLOCATE_RAW = """
data = b"x" * (2 * 1024 ** 3)
print("ALLOCATED", len(data))
"""
ALLOCATE_HARNESS = """
import sys
sys.path.insert(0, "/opt/sbam/harness")
from child_server import limit_memory, memory_error_in
limit_memory(int(sys.argv[1]))
try:
    data = b"x" * (2 * 1024 ** 3)
    print("ALLOCATED", len(data))
except MemoryError as exc:
    print("OOM" if memory_error_in(exc) else "MEMORY_ERROR")
"""


@pytest.fixture(scope="module", autouse=True)
def _stack_up() -> None:
    """Replaces conftest's skip: this suite needs the host, not the Compose stack, and once it is
    asked for nothing may skip."""


# --- the host as the worker sees it -------------------------------------------------------------


@dataclass(frozen=True)
class Host:
    settings: WorkerSettings
    sandbox: Sandbox
    digest: str
    mock: MockApi
    environment: str  # a tag of its own, so the reaper case can never touch another VM

    @property
    def backend(self) -> CubeSandboxBackend:
        assert isinstance(self.sandbox.backend, CubeSandboxBackend)
        return self.sandbox.backend


def _digest() -> str:
    digest = os.environ.get(DIGEST_VAR, "").strip().lower()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        pytest.fail(f"{DIGEST_VAR} must be the full 'sha256:<64 hex>' of the host's template")
    return digest


@pytest.fixture(scope="module")
def host() -> Host:
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TEMPORAL_HOST", "temporal:7233")  # required by the model; never dialled here
        mp.setenv("DATABASE_URL", "sqlite://")
        settings = WorkerSettings()  # type: ignore[call-arg]
    why = problem(settings)
    if settings.sandbox_mode is not SandboxMode.CUBESANDBOX or why is not None:
        pytest.fail(f"the CubeSandbox adapter is not fully configured: {why}")
    mock = mock_api_of(settings)
    if mock is None:
        pytest.fail("MOCK_API_URL and MOCK_API_IP must both be set (the allow-listed target)")
    sandbox = make_sandbox(settings)
    if sandbox.egress_reader is None:
        pytest.fail("a certifying sandbox has no egress evidence source")
    return Host(settings, sandbox, _digest(), mock, f"e13-1-{uuid.uuid4().hex[:12]}")


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


def vm_spec(host: Host, *, allow_out: tuple[str, ...] = (), ttl_s: int = 600) -> VmSpec:
    run_id = uuid.uuid4()
    return VmSpec(
        run_id=run_id,
        template_alias=template_alias(host.digest),
        runtime_digest=normalize_digest(host.digest),
        limits=SandboxLimits(),  # 1 vCPU, 1 GiB: what every run gets
        allow_out=allow_out,
        hosts={},
        ttl_seconds=ttl_s,
        metadata={VM_TAG_KEY: str(run_id), "environment": host.environment},
    )


@asynccontextmanager
async def vm(
    host: Host, spec: VmSpec, backend: CubeSandboxBackend | None = None
) -> AsyncIterator[VmHandle]:
    b = backend or host.backend
    handle = await b.create(spec)
    try:
        yield handle
    finally:
        await asyncio.shield(b.destroy(handle.vm_id))


async def python(
    host: Host,
    handle: VmHandle,
    program: str,
    *args: str,
    timeout_s: float = EXEC_TIMEOUT_S,
) -> ExecResult:
    """A fixed program as the run user (uid 10001), with the runtime's own interpreter."""
    argv = [
        "env",
        f"PATH={RUNTIME_PATH}",
        "/opt/venv/bin/python",
        "-I",
        "-c",
        program,
        *args,
    ]
    return await host.backend.exec(handle, argv, timeout_s=timeout_s, max_output_bytes=MAX_OUTPUT)


def out(result: ExecResult) -> str:
    return result.stdout.decode("utf-8", "replace").strip()


async def ours(host: Host) -> set[str]:
    return {
        v.vm_id
        for v in await host.backend.list_vms()
        if v.metadata.get("environment") == host.environment
    }


async def wait_gone(host: Host, vm_id: str) -> None:
    deadline = time.monotonic() + GONE_WAIT_S
    while vm_id in await ours(host):
        if time.monotonic() > deadline:
            pytest.fail(f"VM {vm_id} is still listed {GONE_WAIT_S:.0f}s after it was destroyed")
        await asyncio.sleep(2)


async def evidence(
    host: Host, vm_id: str, wanted: Callable[[EgressEvent], bool]
) -> list[EgressEvent]:
    """The VM's egress events once one matches `wanted`. Unavailable evidence is retried until the
    deadline, then FAILS: without evidence a run cannot certify."""
    reader = host.sandbox.egress_reader
    assert reader is not None
    deadline = time.monotonic() + EVIDENCE_WAIT_S
    last: list[EgressEvent] = []
    why = "no matching event"
    while time.monotonic() < deadline:
        try:
            last = await reader(vm_id)
        except SandboxInfraError as exc:
            why = str(exc)
        else:
            if any(wanted(e) for e in last):
                return last
        await asyncio.sleep(3)
    pytest.fail(
        f"egress evidence for {vm_id}: {why}; events seen: {[e.model_dump() for e in last]}"
    )


def _to(dst: set[str], port: int, verdict: EgressVerdict) -> Callable[[EgressEvent], bool]:
    return lambda e: e.dst_host in dst and e.dst_port == port and e.verdict is verdict


def blocked_target() -> tuple[str, int]:
    raw = os.environ.get("SBAM_E13_1_BLOCKED_TARGET", "1.1.1.1:80").strip()
    address, _, port = raw.rpartition(":")
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        pytest.fail("SBAM_E13_1_BLOCKED_TARGET must be a public 'ipv4:port'")
    if not ip.is_global:
        pytest.fail("SBAM_E13_1_BLOCKED_TARGET must be a public address (T03 shows the policy)")
    return str(ip), int(port)


def host_ip(settings: WorkerSettings) -> str:
    raw = os.environ.get("SBAM_CUBE_HOST_IP", "").strip() or (settings.cube_proxy_node_ip or "")
    try:
        ip = ipaddress.IPv4Address(raw)
    except ValueError:
        pytest.fail("SBAM_CUBE_HOST_IP (or CUBE_PROXY_NODE_IP) must be the host's IPv4")
    if ip.is_loopback:
        pytest.fail("the host IP is loopback (inside a VM that is the VM): set SBAM_CUBE_HOST_IP")
    return str(ip)


# --- the cases ---------------------------------------------------------------------------------


def test_e13_1_t01_a_vm_is_created_reports_the_registry_digest_and_is_destroyed(
    host: Host,
) -> None:
    async def case() -> None:
        started = time.monotonic()
        async with vm(host, vm_spec(host)) as handle:
            created_ms = (time.monotonic() - started) * 1000
            # create() already refused a template whose /etc/sbam-template is not this worker's
            seen = await host.backend.read_runtime_digest(handle)
            assert normalize_digest(seen.strip()) == host.digest
            who = await host.backend.exec(
                handle,
                ["id", "-u"],
                timeout_s=EXEC_TIMEOUT_S,
                max_output_bytes=MAX_OUTPUT,
            )
            assert out(who) == "10001"  # tests never run as root
            assert handle.vm_id in await ours(host)
            print(f"E13.1-T01 vm={handle.vm_id} create_ms={created_ms:.0f}")
        await wait_gone(host, handle.vm_id)
        await host.backend.destroy(handle.vm_id)  # destroying a gone VM succeeds

    run(case())


def test_e13_1_t02_allow_listed_egress_to_the_mock_api_is_allowed_and_logged(
    host: Host,
) -> None:
    async def case() -> None:
        plan = await plan_network(EgressPolicy(), host.mock)
        async with vm(host, vm_spec(host, allow_out=plan.allow_out)) as handle:
            await host.backend.put_files(
                handle, {HOSTS_PATH: render_hosts(plan.hosts)}, system=True
            )
            probe = await python(host, handle, CONNECT, host.mock.host, str(host.mock.port))
            assert out(probe).startswith("CONNECTED HTTP/"), out(probe)
            vm_id = handle.vm_id
        events = await evidence(
            host,
            vm_id,
            _to({host.mock.ip, host.mock.host}, host.mock.port, EgressVerdict.ALLOW),
        )
        assert not blocked(events)
        print(f"E13.1-T02 vm={vm_id} events={[e.model_dump(mode='json') for e in events]}")

    run(case())


def test_e13_1_t03_a_host_off_the_allowlist_is_blocked_logged_and_egress_blocked(
    host: Host,
) -> None:
    ip, port = blocked_target()

    async def case() -> None:
        plan = await plan_network(EgressPolicy(), host.mock)
        async with vm(host, vm_spec(host, allow_out=plan.allow_out)) as handle:
            probe = await python(host, handle, CONNECT, ip, str(port))
            assert out(probe).startswith("REFUSED"), out(probe)
            vm_id = handle.vm_id
        events = await evidence(host, vm_id, _to({ip}, port, EgressVerdict.BLOCK))
        assert blocked(events)
        # the classifier's rule: BLOCK evidence makes a failing run EGRESS_BLOCKED (a correction
        # for the code), whatever else it did
        verdict = classify(
            mode=SandboxMode.CUBESANDBOX,
            expected_digest=host.digest,
            expected_case_ids=["c1"],
            exec_result=ExecResult(124, b"", b"", timed_out=True),
            outputs=None,
            vm_alive=True,
            egress=events,
        )
        assert verdict.category is FailureCategory.EGRESS_BLOCKED
        assert any(f.code == FailureCategory.EGRESS_BLOCKED.value for f in verdict.findings())
        print(
            f"E13.1-T03 vm={vm_id} blocked={[e.model_dump(mode='json') for e in blocked(events)]}"
        )

    run(case())


def test_e13_1_t04_the_metadata_address_and_the_host_ip_are_blocked(host: Host) -> None:
    api_port = urlsplit(host.settings.cube_api_url or "").port or 3000
    targets = [
        (METADATA_IP, 80),
        (host_ip(host.settings), api_port),
        (host_ip(host.settings), host.settings.cube_proxy_port_http),
        (host_ip(host.settings), 22),
    ]

    async def case() -> None:
        async with vm(host, vm_spec(host)) as handle:  # no allowlist: the default-deny policy
            for address, port in targets:
                probe = await python(host, handle, CONNECT, address, str(port))
                assert out(probe).startswith("REFUSED"), f"{address}:{port}: {out(probe)}"
            print(f"E13.1-T04 vm={handle.vm_id} refused={targets}")

    run(case())


def test_e13_1_t06_rebinding_to_a_private_address_is_refused(host: Host) -> None:
    async def rebinding(name: str) -> list[str]:
        return ["10.0.0.7"]  # what a rebound name answers the second time

    async def case() -> None:
        # the worker resolves an allow-listed name once and refuses any non-public answer
        with pytest.raises(EgressPolicyError) as caught:
            await plan_network(EgressPolicy(allow=["api.example.com:443"]), None, rebinding)
        assert "non-public" in caught.value.why
        # and the VM does no DNS at all: only the pinned names resolve, so nothing can rebind
        plan = await plan_network(EgressPolicy(), host.mock)
        async with vm(host, vm_spec(host, allow_out=plan.allow_out)) as handle:
            await host.backend.put_files(
                handle, {HOSTS_PATH: render_hosts(plan.hosts)}, system=True
            )
            pinned = await python(host, handle, RESOLVE, host.mock.host)
            assert out(pinned) == f"RESOLVED {[host.mock.ip]}", out(pinned)
            other = await python(host, handle, RESOLVE, "example.com")
            assert out(other).startswith("UNRESOLVED"), out(other)
            print(f"E13.1-T06 vm={handle.vm_id} pinned={out(pinned)} other={out(other)}")

    run(case())


def test_e13_1_t07_another_digest_or_template_build_is_template_digest_mismatch(
    host: Host,
) -> None:
    hexpart = host.digest.removeprefix("sha256:")
    flipped = "sha256:" + ("0" if hexpart[0] != "0" else "1") + hexpart[1:]
    key = host.settings.cube_api_key.get_secret_value() if host.settings.cube_api_key else None
    other_build = CubeSandboxBackend(
        CubeSettings(
            api_url=host.settings.cube_api_url or "",
            proxy_node_ip=host.settings.cube_proxy_node_ip,
            proxy_port=host.settings.cube_proxy_port_http,
            sandbox_domain=host.settings.cube_sandbox_domain,
            api_key=key,
            template_build_hash="sha256:" + "0" * 64,  # a worker built from another harness
        )
    )

    async def case() -> None:
        # a runtime digest the host has no template for
        spec = replace(
            vm_spec(host),
            template_alias=template_alias(flipped),
            runtime_digest=flipped,
        )
        with pytest.raises(SandboxInfraError) as caught:
            await host.backend.create(spec)
        assert caught.value.reason is InfraReason.TEMPLATE_DIGEST_MISMATCH
        # the right alias, but a template build this worker does not expect (#122)
        before = await ours(host)
        with pytest.raises(SandboxInfraError) as stale:
            await other_build.create(vm_spec(host))
        assert stale.value.reason is InfraReason.TEMPLATE_DIGEST_MISMATCH
        deadline = time.monotonic() + GONE_WAIT_S
        while (await ours(host)) - before:  # the refused VM was destroyed
            if time.monotonic() > deadline:
                pytest.fail("the VM of a refused template was not destroyed")
            await asyncio.sleep(2)
        print(f"E13.1-T07 missing={caught.value} stale={stale.value}")

    run(case())


def test_e13_1_t08_the_reaper_destroys_an_orphan_older_than_its_ttl_plus_grace(
    host: Host,
) -> None:
    """The VM is left behind as a dead worker would leave it. Waiting TTL + 5 min on a real clock
    is replaced by judging it at that moment: the listing, the start time the host reports, the
    tags and the destroy are all real. The schedule runs every `REAP_EVERY` (5 minutes).
    """
    grace = timedelta(seconds=host.settings.sandbox_reaper_grace_seconds)
    assert REAP_EVERY <= timedelta(minutes=5)
    ttl_s = 120

    async def case() -> None:
        handle = await host.backend.create(vm_spec(host, ttl_s=ttl_s))  # never destroyed here
        try:
            listed = [v for v in await host.backend.list_vms() if v.vm_id == handle.vm_id]
            assert listed and listed[0].started_at is not None
            started = listed[0].started_at
            young = await reap(
                host.backend,
                started + timedelta(seconds=ttl_s),
                grace,
                host.environment,
            )
            assert young.destroyed == 0 and handle.vm_id in await ours(host)  # slow is not dead
            old = await reap(
                host.backend,
                started + timedelta(seconds=ttl_s) + grace + timedelta(seconds=1),
                grace,
                host.environment,
            )
            assert old.destroyed == 1 and old.failed == 0, old
            await wait_gone(host, handle.vm_id)
            print(f"E13.1-T08 vm={handle.vm_id} result={old.model_dump()}")
        finally:
            await host.backend.destroy(handle.vm_id)

    run(case())


def test_e13_1_t09_two_gib_in_a_one_gib_vm_is_oom_and_the_host_is_unaffected(
    host: Host,
) -> None:
    async def case() -> None:
        async with vm(host, vm_spec(host)) as handle:
            raw = await python(host, handle, ALLOCATE_RAW, timeout_s=120)
            assert raw.exit_code != 0 and "ALLOCATED" not in out(raw), out(raw)
            # what the runner does for a tool: the harness's own cap turns the bomb into OOM
            capped = await python(host, handle, ALLOCATE_HARNESS, str(ONE_GIB_MB), timeout_s=120)
            assert out(capped) == "OOM", out(capped)
            alive = await host.backend.exec(
                handle,
                ["echo", "alive"],
                timeout_s=EXEC_TIMEOUT_S,
                max_output_bytes=MAX_OUTPUT,
            )
            assert out(alive) == "alive"
            print(f"E13.1-T09 vm={handle.vm_id} raw_exit={raw.exit_code} capped={out(capped)}")
        async with vm(host, vm_spec(host)) as fresh:  # the host still makes VMs
            assert (
                normalize_digest((await host.backend.read_runtime_digest(fresh)).strip())
                == host.digest
            )

    run(case())
