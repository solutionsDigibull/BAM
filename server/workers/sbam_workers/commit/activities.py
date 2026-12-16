"""The activities of `WorkflowCommit` (#766, ADR 0032): recheck, freeze, start Staging, register.

Each is idempotent, so a crash between any two is finished by running Commit again (WG18-T05):

- `commit_recheck`  the same checks the API ran, on the hash the FDE approved (stale: refused);
- `commit_freeze`   `WorkflowFreezer.freeze` (`OrderedFreezer`, #132; a re-run completes it);
- `commit_start_staging` calls the `StagingRuntime` port (#765) with the certified digest of the
                    frozen manifest and the secret NAMES. The values are never read here: the
                    runtime asks `connections.inject.resolve_env` itself. A container that already
                    runs is answered as running, so a re-run starts no second one;
- `commit_register` `service.register(kind=STAGING)` on the manifest's certified digest: no rebuild,
                    and the same version with the same digest is a no-op (Bifrost is not called).
                    Bifrost connects to the address the container really serves (#909, ADR 0039);
                    a refusal (the server lacks the manifest's tools) stops the container and
                    records it FAILED. It also writes the audit row of who approved.

Since #909 the order is freeze, start, register: Bifrost can only list a server's tools when the
server is running and reachable. Histories started before it (`workflow.patched`) ran register
before start; both orders use these same activities.

A refusal (a failed check, a stale hash, a digest conflict) is non-retryable and ends the run with
its reason; Bifrost being down is retried.
"""

import logging
import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from sbam_api.connections.crypto import KeyRing
from sbam_api.core.conventions import ApiError
from sbam_api.core.settings import deployed_env
from sbam_api.db.repository import TenantContext
from sbam_api.db.routing import RoutedSessions
from sbam_api.staging import records
from sbam_api.storage.base import StorageBackend
from sbam_api.storage.factory import make_backend
from sbam_api.versioning.freezer import OrderedFreezer
from sbam_api.workflow_commit import service
from sbam_api.workflow_commit.ports import (
    StagingRuntime,
    WorkflowFreezer,
    default_runtime,
)
from sbam_api.workflow_registry import service as registry
from sbam_api.workflow_registry.bifrost import (
    BifrostRegistry,
    HttpBifrostRegistry,
    RegistryUnavailable,
)
from sbam_contracts.pipeline import IdResult
from sbam_contracts.runs import TaskQueue
from sbam_contracts.staging import StagingState
from sbam_contracts.workflow_commit import (
    StagingStartResult,
    StagingStartStatus,
    WorkflowCommitInput,
    WorkflowCommitResult,
)
from sbam_contracts.workflow_registry import RegistryKind
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.fenced import run_fenced
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings
from sbam_workers.staging.deployer import make_deployer
from sbam_workers.staging.egress_proxy import PolicyDir
from sbam_workers.staging.runtime import DeployerStagingRuntime, StagingConfig

REFUSED = "CommitRefused"
STAGING_FAILED = "StagingStartFailed"


def refused(error: ApiError) -> ApplicationError:
    """A 4xx answer is a verdict, not a fault: it is never retried."""
    return ApplicationError(
        f"{error.title}: {error.detail or ''}"[:500], type=REFUSED, non_retryable=True
    )


class CommitSteps:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        storage: StorageBackend,
        bifrost: Callable[[], BifrostRegistry],
        freezer: WorkflowFreezer,
        runtime: StagingRuntime,
    ) -> None:
        self.sessions = sessions
        self.storage = storage
        self.bifrost = bifrost
        self.freezer = freezer
        self.runtime = runtime

    @staticmethod
    def _ctx(inp: WorkflowCommitInput) -> TenantContext:
        return TenantContext(inp.tenant_id, inp.project_id)

    def _run(
        self,
        inp: WorkflowCommitInput,
        activity_id: str,
        payload: list[str],
        business: Callable[[Session], None],
    ) -> None:
        """Bar 2: the run's CURRENT authority gates the write. None of these writers need a replay
        to read anything back (each builds its own IdResult/WorkflowCommitResult from inputs already
        in hand), so `run_fenced` with no `on_replay` is enough: a replay just does nothing."""
        if isinstance(self.sessions, RoutedSessions):
            if inp.run_id is None:
                raise ApplicationError("run identity missing", type=REFUSED, non_retryable=True)
            run_fenced(self.sessions, inp.tenant_id, inp.run_id, activity_id, payload, business)
        else:
            with self.sessions() as session:
                business(session)

    def recheck(self, inp: WorkflowCommitInput) -> IdResult:
        with self.sessions() as session:
            try:
                service.recheck(
                    session, self._ctx(inp), inp.workflow_id, inp.manifest_hash, self.storage
                )
            except ApiError as error:
                raise refused(error) from None
        return IdResult(id=inp.workflow_id)

    def freeze(self, inp: WorkflowCommitInput) -> IdResult:
        def business(session: Session) -> None:
            self.freezer.freeze(
                session,
                self._ctx(inp),
                inp.workflow_id,
                inp.manifest_hash,
                inp.correlation_id,
                self.storage,
            )
            session.commit()

        try:
            self._run(inp, f"commit_freeze:{inp.workflow_id}"[:200], [inp.manifest_hash], business)
        except ApiError as error:
            raise refused(error) from None
        return IdResult(id=inp.workflow_id)

    def register(self, inp: WorkflowCommitInput) -> IdResult:
        ctx = self._ctx(inp)
        with self.sessions() as session:  # read-only: the container's current address, if any
            address = self._container_address(session, ctx, inp)

        def business(session: Session) -> None:
            entry = registry.register(
                session,
                ctx,
                inp.workflow_id,
                self.bifrost(),
                kind=RegistryKind.STAGING,
                owner=inp.actor_id,
                address=address,
            )
            service.record_committed(
                session, ctx, inp.workflow_id, inp, entry.registry_name, entry.image_digest
            )
            session.commit()

        try:
            self._run(inp, f"commit_register:{inp.workflow_id}"[:200], [], business)
        except RegistryUnavailable:
            raise  # Bifrost is down or refused the token: retried with backoff
        except ApiError as error:
            if address is not None:
                self._abandon(inp, error)
            raise refused(error) from None
        return IdResult(id=inp.workflow_id)

    @staticmethod
    def _container_address(
        session: Session, ctx: TenantContext, inp: WorkflowCommitInput
    ) -> str | None:
        """Where Bifrost connects: the MCP endpoint of this version's running Staging container.
        None (no container: the runtime is not configured) keeps the registry's default address."""
        planned = registry.plan(session, ctx, inp.workflow_id, RegistryKind.STAGING)
        found = records.replay(session, ctx.tenant_id, inp.workflow_id).get(planned.version)
        if (
            found is None
            or found.state is not StagingState.RUNNING
            or found.started is None
            or found.started.image_digest != planned.image_digest
        ):
            return None
        return found.started.endpoint.rstrip("/") + "/mcp"

    def _abandon(self, inp: WorkflowCommitInput, error: ApiError) -> None:
        """The registry refused a server that was started for it: stop it, record it FAILED (the
        freeze stays, ADR 0039). Never hides the refusal if this itself fails."""
        ctx = self._ctx(inp)
        why = f"{error.title}: {error.detail or ''}"[:250]

        def business(session: Session) -> None:
            request = service.staging_request(
                session, ctx, inp.workflow_id, inp.actor_id, run_id=inp.run_id
            )
            self.runtime.abandon(request, why)
            service.record_staging(
                session,
                ctx,
                inp.workflow_id,
                inp,
                StagingStartResult(status=StagingStartStatus.FAILED, detail=why),
            )
            session.commit()

        try:
            self._run(inp, f"commit_abandon:{inp.workflow_id}"[:200], [why], business)
        except Exception:  # the refusal below is what the FDE must see
            logging.getLogger(__name__).warning("commit: could not stop the refused Staging start")

    def start_staging(self, inp: WorkflowCommitInput) -> WorkflowCommitResult:
        ctx = self._ctx(inp)
        try:
            with self.sessions() as session:  # read-only: what the runtime is asked to start
                request = service.staging_request(
                    session, ctx, inp.workflow_id, inp.actor_id, run_id=inp.run_id
                )
        except ApiError as error:
            raise refused(error) from None
        result = self.runtime.start(request)

        def business(session: Session) -> None:
            service.record_staging(session, ctx, inp.workflow_id, inp, result)
            session.commit()

        self._run(
            inp, f"commit_start_staging:{inp.workflow_id}"[:200], [result.status.value], business
        )
        if result.status is StagingStartStatus.FAILED:
            raise ApplicationError(
                f"the Staging runtime could not start it: {result.detail or 'no reason given'}",
                type=STAGING_FAILED,
                non_retryable=True,
            )
        return WorkflowCommitResult(
            workflow_id=inp.workflow_id,
            version=request.version,
            registry_name=request.registry_name,
            image_digest=request.image_digest,
            manifest_hash=request.manifest_hash,
            staging=StagingStartResult(status=result.status, detail=result.detail),
        )


def make_registry(settings: WorkerSettings) -> BifrostRegistry:
    token: SecretStr | None = settings.bifrost_setup_token
    if token is None:
        raise RegistryUnavailable("the Bifrost setup token is not configured (BIFROST_SETUP_TOKEN)")
    return HttpBifrostRegistry(str(settings.bifrost_url), token.get_secret_value())


def shared_registry(settings: WorkerSettings) -> Callable[[], BifrostRegistry]:
    """`make_registry`, built on first use and then reused: one `httpx.Client` (its connection
    pool) for the worker process instead of a new one, never closed, for every register. The
    client is thread-safe, and the token is fixed for the process (the steps are cached). A missing
    token raises as before and caches nothing, so the retry that follows can still succeed."""
    lock = threading.Lock()
    held: list[BifrostRegistry] = []

    def get() -> BifrostRegistry:
        with lock:
            if not held:
                held.append(make_registry(settings))
            return held[0]

    return get


def make_runtime(
    settings: WorkerSettings, sessions: sessionmaker[Session], storage: StorageBackend
) -> StagingRuntime:
    """The Staging runtime #765 built, or the pending one when no Staging host is configured (the
    default: `make up` stays healthy and Commit records PENDING_RUNTIME)."""
    if settings.staging_runtime != "docker":
        return default_runtime()
    keys = settings.secrets_keys

    def keyring() -> KeyRing | None:
        if keys is None:
            return None
        return KeyRing.parse(
            keys.get_secret_value(), allow_placeholder=not deployed_env(settings.sbam_env)
        )

    folder = settings.staging_egress_policy_dir
    return DeployerStagingRuntime(
        sessions,
        storage,
        keyring,
        make_deployer(settings.staging_runtime, settings.staging_docker_timeout_seconds),
        StagingConfig(
            network=settings.staging_network,
            proxy_url=settings.staging_egress_proxy_url,
            policy_dir=None if folder is None else PolicyDir(Path(folder)),
            ready_timeout_seconds=settings.staging_ready_timeout_seconds,
        ),
    )


@lru_cache(maxsize=1)
def _steps() -> CommitSteps:
    settings = WorkerSettings()  # type: ignore[call-arg]
    return CommitSteps(
        mirror.sessions(),
        make_backend(settings),
        shared_registry(settings),
        OrderedFreezer(),
        make_runtime(settings, mirror.sessions(), make_backend(settings)),
    )


@activity_for(TaskQueue.CERTIFY)
@activity.defn(name="commit_recheck")
def commit_recheck(inp: WorkflowCommitInput) -> IdResult:
    return _steps().recheck(inp)


@activity_for(TaskQueue.CERTIFY)
@activity.defn(name="commit_freeze")
def commit_freeze(inp: WorkflowCommitInput) -> IdResult:
    return _steps().freeze(inp)


@activity_for(TaskQueue.CERTIFY)
@activity.defn(name="commit_register")
def commit_register(inp: WorkflowCommitInput) -> IdResult:
    return _steps().register(inp)


@activity_for(TaskQueue.CERTIFY)
@activity.defn(name="commit_start_staging")
def commit_start_staging(inp: WorkflowCommitInput) -> WorkflowCommitResult:
    return _steps().start_staging(inp)
