"""`SubSkillBuild` child workflow (TD §13.2, E10.2): build, gate, test and certify one Sub-Skill.

Started by ProjectPipeline with id `build-<sub_skill_id>-<build_no>` on sbam-build. One *cycle* is
a first pass (attempt 0) plus at most MAX_CORRECTIONS correction passes:

    [choose_repo††, attach_repo†††, first pass of the build only] build_manifest → check_libraries →
    render_skeleton → generate_bodies* → assemble → ast_gate →
    static_gate → import_gate → compliance_gates → review_code† → generate_tests →
    build_promptfoo_suite → [tests_started] → run_sandbox_tests → certify_sub_skill →
    [tests_passed: CERTIFIED]
    (* first pass of a cycle only: a correction supplies the bodies. † #759: one model review once
    every gate has passed. The Sub-Skill is still BUILDING, so a FAIL is a `gate_failed` (the
    corrector reads its findings from `gate_results` like a gate's) and a model that cannot answer
    is a `generation_failed`. It runs once per attempt, never on the TESTING_BLOCKED retry path.
    †† #756: pick the repository the code starts from. A clear winner or a repository named in the
    ISATVON is decided inside the activity; several close candidates, a weak match or no candidate
    make the build wait for the FDE's `repo_answer` signal (stage WAIT_REPO, no timeout, a
    reminder notification every 3 days), then the activity records the answer. It runs once per
    build: a retry that opens a new cycle finds the decision and skips it.
    ††† #862: when the decision is a repository, fetch and scan it and attach the scan report and
    the overlay record to the build (`build.repos` of the manifest). A refused repository is
    recorded and the build generates its own code; a fetch that cannot answer after its retries
    does not stop the build either, it goes on without a repository.)

A gate or test failure runs `correct` and starts the next pass from the manifest (every gate runs
again; a corrector that changed the ISATVON is picked up by the re-manifest). After MAX_CORRECTIONS
corrections the Sub-Skill goes to NEEDS_FDE_REVIEW and the workflow waits for the `retry` signal,
which opens a new cycle (counter reset) from the manifest. Missing libraries go DEPENDENCY_FAILED
and are corrected the same way. Sandbox infrastructure failures never touch the counter:
TESTING_BLOCKED, then `retry` runs `generate_tests` and `build_promptfoo_suite` again (#704: a
dataset the sandbox refused is regenerated, one that fits is reused unchanged), then the sandbox
tests. A model that cannot answer in a model stage (the re-asks or the transport retries are spent)
is neither: the Sub-Skill is fine, so `generation_failed` parks it in NEEDS_FDE_REVIEW and `retry`
opens a new cycle (#483). A correction that changed what the Sub-Skill means (a BEHAVIOUR ISATVON
patch) is held the same way instead of certifying on the corrector's say-so (#446).

Rules (.claude/rules/temporal.md): deterministic (no clock, randomness, I/O); everything else is an
activity. The counters live in workflow state and survive replay. State changes go through the
`apply_pipeline_transition` activity (state machine + audit + notification, #41) with a key
"<first run id>:sub_skill:<event>:<n>"; the Sub-Skill is assumed to be BUILDING when the child
starts (the `generate` / rebuild that starts the child sets it). `retry` and `cancel` are never
authorization: the API checks the FDE and the project first.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.exceptions import TimeoutError as ActivityTimeout

with workflow.unsafe.imports_passed_through():
    from sbam_contracts.build import (
        BUILD_STATUS_QUERY,
        CANCEL_SIGNAL,
        GATE_FAILED,
        MAX_CORRECTIONS,
        RETRY_SIGNAL,
        TEMPLATE_ERROR,
        TESTS_FAILED,
        BuildStage,
        BuildStageInput,
        CorrectionInput,
        CorrectionResult,
        IsatvonPatchClass,
        LibraryCheckResult,
        LibraryStatus,
        SubSkillBuildStatus,
        SubSkillRetry,
    )
    from sbam_contracts.pipeline import (
        SUB_SKILL_BUILD,
        BindChildRequest,
        Cancel,
        NotifyRequest,
        SubSkillBuildInput,
        SubSkillBuildResult,
        TransitionRequest,
    )
    from sbam_contracts.repo_choice import (
        ANSWER_INVALID,
        QUESTION_MISSING,
        REMINDER_NOTIFICATION,
        REPO_ANSWER_SIGNAL,
        ChooseRepoInput,
        ChooseRepoResult,
        ChooseRepoStatus,
        RepoAnswerSignal,
    )
    from sbam_contracts.runs import TaskQueue
    from sbam_contracts.state_machines import Actor, MachineName, SubSkillState

    from sbam_workers.build.gates.errors import (
        BUNDLE_TAMPERED,
        GATE_INPUT_MISMATCH,
        IMPORT_GATE_INFRA,
        STATIC_GATE_INFRA,
        SUITE_INVALID,
    )
    from sbam_workers.build.libraries import check_libraries
    from sbam_workers.build.manifest import PROVENANCE_MISSING, build_manifest
    from sbam_workers.build.repo_attach import BUNDLE_MISSING, AttachRepoInput, attach_repo
    from sbam_workers.build.stubs import (
        assemble,
        ast_gate,
        choose_repo,
        compliance_gates,
        correct,
        generate_bodies,
        import_gate,
        render_skeleton,
        review_code,
        static_gate,
    )
    from sbam_workers.certify.stubs import certify_sub_skill
    from sbam_workers.pipeline_state import apply_pipeline_transition, bind_job_child, notify
    from sbam_workers.registry import workflow_for
    from sbam_workers.test.stubs import build_promptfoo_suite, generate_tests, run_sandbox_tests

SYSTEM = "SYSTEM"
DEPENDENCY_MISSING = "DependencyMissing"  # internal failure kind (check_libraries returned MISSING)


@dataclass(frozen=True)
class _Spec:
    """TD §13.3: queue, start-to-close, attempts, non-retryable error types, heartbeat."""

    queue: TaskQueue
    timeout: timedelta
    attempts: int
    non_retryable: tuple[str, ...] = ()
    heartbeat: timedelta | None = None


_MIN = timedelta(minutes=1)
# Model-side failures a Temporal retry cannot fix: the same call would be refused (budget, refused
# or truncated request, oversize context) or re-asked to exhaustion again; each try may be billed.
_LLM_ERRORS = (
    "SchemaInvalidAfterRetries",
    "BudgetExceeded",
    "LlmRequestRejected",
    "ContextTooLarge",
)
# #483: stages whose activity asks a model, and the ways the model side can fail once the activity's
# own retries are spent (the error type names; a wrong alias, a missing prompt or a wiring mismatch
# are platform defects and still fail the workflow loudly). `correct` has its own handling.
MODEL_STAGES = frozenset(
    {
        BuildStage.GENERATE_BODIES,
        BuildStage.GENERATE_TESTS,
        BuildStage.REVIEW,
        BuildStage.CHOOSE_REPO,  # #756: the repo scout asks a model
    }
)
MODEL_FAILURES = frozenset(
    {
        "SchemaInvalidAfterRetries",  # the model never returned valid output
        "LlmTransportError",  # Bifrost unreachable, 5xx or unreadable
        "LlmRequestRejected",  # Bifrost refused the request
        "BudgetExceeded",  # the LLM budget is spent
        "ContextTooLarge",  # the Sub-Skill does not fit the prompt: the FDE can shrink it
        "TestDataStale",  # #484: the FDE's edited tests were written for other bounds
    }
)
TIMED_OUT = "ActivityTimeout"
GENERATION_FAILED = "GenerationFailed"  # internal failure kind
GENERATION_PATCH = "e11-2c-generation-failed"
FINDINGS_PATCH = "e11-4-cycle-findings"
REVIEW_PATCH = "a20-isatvon-patch-review"
PLATFORM_PATCH = "e12-2-gate-platform-defect"
RETRY_TESTS_PATCH = "704-retry-regenerates-tests"
REVIEWER_PATCH = "wg11-reviewer-pass"  # #759: the review pass after the gates
IMPORT_GATES_PATCH = "wg13-import-and-compliance-gates"  # #761: import gate, then licence/vuln/MCP
# #922 (ADR 0040): new runs skip the import gate; a history that recorded it still replays it.
NO_IMPORT_GATE_PATCH = "wg35-no-import-gate"
REPO_CHOICE_PATCH = "wg8-choose-repo"  # #756: pick the repository, or ask the FDE, before building
REPO_ATTACH_PATCH = (
    "wg28-attach-repo-report"  # #862: fetch the chosen repository, attach its report
)
REPO_ATTACH_TIMEOUT = timedelta(minutes=15)  # a clone, the scan and the overlay record
REPO_REMINDER_AFTER = timedelta(days=3)  # #756: how long the FDE may leave the question alone
# #117: an integrity or wiring defect in a gate is a platform defect (BUILD_ERROR, an admin fixes
# it), not a crashed workflow nobody hears about. The other stages' wiring errors still fail loudly.
# #119: a static tool or clamd that still gives no verdict after the activity's retries is the
# same kind of defect (no correction can fix it).
# A manifest the platform cannot build because it lacks something (no active runtime registry, an
# unapproved SOW) is the same kind of defect. It used to escape as a raw workflow failure and leave
# the Sub-Skill in BUILDING for good, with Retry disabled. Now it parks in BUILD_ERROR: an admin
# fixes it, and Retry works.
PLATFORM_DEFECTS = frozenset(
    {
        BUNDLE_TAMPERED,
        GATE_INPUT_MISMATCH,
        IMPORT_GATE_INFRA,
        STATIC_GATE_INFRA,
        SUITE_INVALID,
        PROVENANCE_MISSING,
    }
)
MAX_SUMMARY_PATHS = 10
SPECS: dict[BuildStage, _Spec] = {
    # #756: scoring is one model call; an answer the API should have refused is a defect, so it
    # is never retried
    BuildStage.CHOOSE_REPO: _Spec(
        TaskQueue.LLM, 5 * _MIN, 3, (*_LLM_ERRORS, ANSWER_INVALID, QUESTION_MISSING)
    ),
    BuildStage.BUILD_MANIFEST: _Spec(TaskQueue.BUILD, 2 * _MIN, 3),
    BuildStage.CHECK_LIBRARIES: _Spec(TaskQueue.BUILD, 5 * _MIN, 3),
    BuildStage.RENDER_SKELETON: _Spec(TaskQueue.BUILD, 2 * _MIN, 2, (TEMPLATE_ERROR,)),
    BuildStage.GENERATE_BODIES: _Spec(TaskQueue.LLM, 15 * _MIN, 3, _LLM_ERRORS),
    BuildStage.ASSEMBLE: _Spec(TaskQueue.BUILD, 2 * _MIN, 2, (TEMPLATE_ERROR,)),
    BuildStage.AST_GATE: _Spec(TaskQueue.BUILD, 10 * _MIN, 2, (GATE_FAILED,)),
    BuildStage.STATIC_GATE: _Spec(TaskQueue.BUILD, 10 * _MIN, 2, (GATE_FAILED,)),
    # #761: a failed import or compliance row is a GateFailed (the corrector); a sandbox that cannot
    # be reached is IMPORT_GATE_INFRA, retried and then a platform defect (an admin fixes it).
    BuildStage.IMPORT_GATE: _Spec(TaskQueue.BUILD, 15 * _MIN, 3, (GATE_FAILED,)),
    BuildStage.COMPLIANCE_GATES: _Spec(TaskQueue.BUILD, 5 * _MIN, 2, (GATE_FAILED,)),
    # #759: a FAIL is a GateFailed (the corrector), a model that cannot answer parks the build.
    BuildStage.REVIEW: _Spec(TaskQueue.LLM, 5 * _MIN, 3, (GATE_FAILED, *_LLM_ERRORS)),
    BuildStage.GENERATE_TESTS: _Spec(TaskQueue.LLM, 15 * _MIN, 3, _LLM_ERRORS),
    BuildStage.BUILD_PROMPTFOO_SUITE: _Spec(TaskQueue.TEST, 5 * _MIN, 3),
    # 3 attempts are for sandbox infrastructure only; a test failure is non-retryable.
    BuildStage.RUN_SANDBOX_TESTS: _Spec(
        TaskQueue.TEST, 20 * _MIN, 3, (TESTS_FAILED,), heartbeat=timedelta(seconds=30)
    ),
    BuildStage.CERTIFY: _Spec(TaskQueue.CERTIFY, 2 * _MIN, 5, ("HashMismatch",)),
    BuildStage.CORRECT: _Spec(TaskQueue.LLM, 15 * _MIN, 3, _LLM_ERRORS),
}
STATE_ACTIVITY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=6,
)
# Event -> the state it leads to (SUB_SKILL machine); `retry` depends on where it starts.
TARGET: dict[str, SubSkillState] = {
    "tests_started": SubSkillState.TESTING,
    "tests_passed": SubSkillState.CERTIFIED,
    "tests_failed": SubSkillState.CORRECTING,
    "gate_failed": SubSkillState.CORRECTING,
    "dependency_missing": SubSkillState.DEPENDENCY_FAILED,
    "template_error": SubSkillState.BUILD_ERROR,
    "correction_applied": SubSkillState.BUILDING,
    "attempts_exhausted": SubSkillState.NEEDS_FDE_REVIEW,
    "generation_failed": SubSkillState.NEEDS_FDE_REVIEW,
    "isatvon_review_required": SubSkillState.NEEDS_FDE_REVIEW,
    "sandbox_unavailable": SubSkillState.TESTING_BLOCKED,
}
WAITING_STATES = frozenset(
    {
        SubSkillState.NEEDS_FDE_REVIEW,
        SubSkillState.DEPENDENCY_FAILED,
        SubSkillState.TESTING_BLOCKED,
    }
)


class _Failure(Exception):  # noqa: N818 - control flow inside the workflow, never escapes run()
    """A stage failed in a way the correction loop (or the end of the build) handles."""

    def __init__(
        self, kind: str, gate: BuildStage, finding_ids: list[UUID], cause: str = ""
    ) -> None:
        super().__init__(kind)
        self.kind = kind
        self.gate = gate
        self.finding_ids = finding_ids
        self.cause = cause  # GenerationFailed: the error type, never its message


class _CancelRequested(Exception):  # noqa: N818 - control flow inside the workflow
    """`cancel` signal seen at a checkpoint; `run` ends the build uncertified."""


def _finding_ids(error: ApplicationError) -> list[UUID]:
    """Finding ids a gate persisted before it raised (first detail: a list of id strings)."""
    details = error.details
    if not details or not isinstance(details[0], list):
        return []
    ids: list[UUID] = []
    for raw in details[0]:
        try:
            ids.append(UUID(str(raw)))
        except ValueError:
            continue
    return ids


def _summary(paths: list[str]) -> str:
    """The changed pointers for a notification: the first few, then how many more."""
    shown = " ".join(paths[:MAX_SUMMARY_PATHS])
    more = len(paths) - MAX_SUMMARY_PATHS
    return shown + (f" (+{more} more)" if more > 0 else "")


def _model_failure(cause: BaseException | None) -> str | None:
    """The error type when the model side failed (see MODEL_FAILURES), else None. Only the type:
    a message may hold model output."""
    if isinstance(cause, ApplicationError) and cause.type in MODEL_FAILURES:
        return cause.type
    if isinstance(cause, ActivityTimeout):
        return TIMED_OUT
    return None


@workflow_for(TaskQueue.BUILD)
@workflow.defn(name=SUB_SKILL_BUILD)
class SubSkillBuild:
    def __init__(self) -> None:
        self.inp: SubSkillBuildInput | None = None
        self.state = SubSkillState.BUILDING
        self.stage = BuildStage.BUILD_MANIFEST
        self.cycle = 0
        self.attempt = 0
        self.corrections = 0
        self.findings: list[UUID] = []
        self.cycle_findings: list[UUID] = []  # every attempt's, for the escalation (#115)
        self.held_patch: list[str] | None = None  # paths of a BEHAVIOUR patch held for the FDE
        self.waiting = False
        self.pending_retry: SubSkillRetry | None = None
        self.blocked_retries = 0  # retries from TESTING_BLOCKED, for the per-retry patch id
        self.retry_keys: list[str] = []
        self.cancel_request: Cancel | None = None
        self.repo_decided = False  # #756: the repository decision of this build is recorded
        self.waiting_repo = False  # #756: the FDE is asked which repository to start from
        self.pending_answer: RepoAnswerSignal | None = None
        self.repo_answer_keys: list[str] = []
        self.sequence = 0  # makes every transition / notification key unique and replay-stable

    # --- signals (never authorization: the API checks the FDE and project first) -----------------

    @workflow.signal(name=RETRY_SIGNAL)
    def on_retry(self, signal: SubSkillRetry) -> None:
        # Only while waiting for the FDE; a repeated Idempotency-Key is the same request.
        if not self.waiting or signal.idempotency_key in self.retry_keys:
            return
        self.retry_keys.append(signal.idempotency_key)
        self.pending_retry = signal
        self.waiting = False

    @workflow.signal(name=CANCEL_SIGNAL)
    def on_cancel(self, signal: Cancel) -> None:
        if self.cancel_request is None:
            self.cancel_request = signal
            self.waiting = False
            self.waiting_repo = False

    @workflow.signal(name=REPO_ANSWER_SIGNAL)
    def on_repo_answer(self, signal: RepoAnswerSignal) -> None:
        # Only while the question is open; a repeated Idempotency-Key is the same request.
        if not self.waiting_repo or signal.idempotency_key in self.repo_answer_keys:
            return
        self.repo_answer_keys.append(signal.idempotency_key)
        self.pending_answer = signal
        self.waiting_repo = False

    # --- query -----------------------------------------------------------------------------------

    @workflow.query(name=BUILD_STATUS_QUERY)
    def build_status(self) -> SubSkillBuildStatus:
        inp = self._need_input()
        return SubSkillBuildStatus(
            tenant_id=inp.tenant_id,
            project_id=inp.project_id,
            workflow_id=inp.workflow_id,
            sub_skill_id=inp.sub_skill_id,
            build_no=inp.build_no,
            state=self.state,
            stage=self.stage,
            cycle=self.cycle,
            attempt=self.attempt,
            corrections_used=self.corrections,
            waiting_for_retry=self.waiting,
            finding_ids=list(self.findings),
            retry_keys=list(self.retry_keys),
            waiting_for_repo_choice=self.waiting_repo,
            repo_answer_keys=list(self.repo_answer_keys),
        )

    # --- run -------------------------------------------------------------------------------------

    @workflow.run
    async def run(self, inp: SubSkillBuildInput) -> SubSkillBuildResult:
        self.inp = inp
        if workflow.patched(
            "job-lineage-v1"
        ):  # bind first: until it commits every business mutation is refused
            await workflow.execute_activity(
                bind_job_child,
                BindChildRequest(tenant_id=inp.tenant_id, run_id=inp.run_id),
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=STATE_ACTIVITY,
            )
        try:
            certified = await self._build()
        except _CancelRequested:
            certified = False
        if certified:
            self.stage = BuildStage.DONE
        return SubSkillBuildResult(sub_skill_id=inp.sub_skill_id, certified=certified)

    async def _build(self) -> bool:
        """Cycles until certified (True) or the build ends uncertified (False: BUILD_ERROR)."""
        self._start_cycle(0)
        failure = await self._pass()
        while failure is not None:
            if failure.kind == TEMPLATE_ERROR:  # a platform defect: an admin fixes and retries
                await self._apply("template_error")
                await self._notify(
                    "sub_skill.build_error",
                    error=failure.cause or failure.kind,  # the error type, never its message
                    stage="code build",
                )
                return False
            if failure.kind == GENERATION_FAILED:  # the model could not answer: not a correction
                await self._generation_failed(failure)
                self._start_cycle(self.cycle + 1)
                failure = await self._pass()
                continue
            await self._enter_correction(failure)
            if self.corrections < MAX_CORRECTIONS and await self._correct(failure):
                self.attempt += 1
                failure = await self._pass()
                continue
            await self._exhausted()
            await self._wait_retry()  # the FDE fixed something: a new cycle, counter reset
            self._start_cycle(self.cycle + 1)
            failure = await self._pass()
        return True

    def _start_cycle(self, cycle: int) -> None:
        self.cycle = cycle
        self.attempt = 0
        self.corrections = 0
        self.findings = []
        self.cycle_findings = []
        self.held_patch = None

    async def _pass(self) -> _Failure | None:
        """One build pass; None when it certified."""
        try:
            await self._attempt()
        except _Failure as failure:
            self.findings = failure.finding_ids
            if workflow.patched(FINDINGS_PATCH):
                self.cycle_findings += [
                    f for f in failure.finding_ids if f not in self.cycle_findings
                ]
            return failure
        return None

    async def _attempt(self) -> None:
        ref = self._stage_input()
        if not self.repo_decided and workflow.patched(REPO_CHOICE_PATCH):
            await self._choose_repo()
        await self._call(BuildStage.BUILD_MANIFEST, build_manifest, ref)
        libraries: LibraryCheckResult = await self._call(
            BuildStage.CHECK_LIBRARIES, check_libraries, ref
        )
        if libraries.status is LibraryStatus.MISSING:
            raise _Failure(DEPENDENCY_MISSING, BuildStage.CHECK_LIBRARIES, libraries.finding_ids)
        await self._call(BuildStage.RENDER_SKELETON, render_skeleton, ref)
        if self.attempt == 0:  # after a correction, the corrector supplied the bodies
            await self._call(BuildStage.GENERATE_BODIES, generate_bodies, ref)
        await self._call(BuildStage.ASSEMBLE, assemble, ref)
        await self._call(BuildStage.AST_GATE, ast_gate, ref)
        await self._call(BuildStage.STATIC_GATE, static_gate, ref)
        if workflow.patched(IMPORT_GATES_PATCH):  # #761: licence, vulnerability and MCP evidence
            if not workflow.patched(NO_IMPORT_GATE_PATCH):  # replay of a pre-#922 history only
                await self._call(BuildStage.IMPORT_GATE, import_gate, ref)
            await self._call(BuildStage.COMPLIANCE_GATES, compliance_gates, ref)
        if workflow.patched(REVIEWER_PATCH):  # #759: one review once every gate has passed
            await self._call(BuildStage.REVIEW, review_code, ref)
        await self._call(BuildStage.GENERATE_TESTS, generate_tests, ref)
        await self._call(BuildStage.BUILD_PROMPTFOO_SUITE, build_promptfoo_suite, ref)
        await self._apply("tests_started")
        await self._sandbox_tests(ref)
        await self._call(BuildStage.CERTIFY, certify_sub_skill, ref)
        await self._apply("tests_passed")
        await self._notify("sub_skill.certified")

    async def _choose_repo(self) -> None:
        """#756: decide the repository, or wait for the FDE's answer and record it. The activity
        keeps one decision per build, so a retried or replayed call answers from what it stored."""
        ref = self._ref()
        decided: ChooseRepoResult = await self._call(
            BuildStage.CHOOSE_REPO,
            choose_repo,
            ChooseRepoInput(**ref, cycle=self.cycle, attempt=self.attempt),
        )
        if decided.status is ChooseRepoStatus.ASKED:
            answer = await self._wait_repo_answer()
            decided = await self._call(
                BuildStage.CHOOSE_REPO,
                choose_repo,
                ChooseRepoInput(**ref, cycle=self.cycle, attempt=self.attempt, answer=answer),
            )
        self.repo_decided = True
        if decided.url is not None and workflow.patched(REPO_ATTACH_PATCH):
            await self._attach_repo(decided.url)

    async def _attach_repo(self, url: str) -> None:
        """#862: fetch and scan the chosen repository and attach its report and overlay to the
        build. The activity keeps one record per build, so a replayed or retried call answers from
        what it stored."""
        self._checkpoint()
        self.stage = BuildStage.CHOOSE_REPO
        try:
            await workflow.execute_activity(
                attach_repo,
                AttachRepoInput(**self._ref(), cycle=self.cycle, attempt=self.attempt, url=url),
                task_queue=TaskQueue.BUILD.value,
                start_to_close_timeout=REPO_ATTACH_TIMEOUT,
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=1),
                    maximum_interval=timedelta(seconds=30),
                    maximum_attempts=3,
                    non_retryable_error_types=[BUNDLE_MISSING],
                ),
            )
        except ActivityError as error:
            if not isinstance(error.cause, ApplicationError | ActivityTimeout):
                raise  # a cancellation, not a fetch that failed
            workflow.logger.warning("the repository could not be attached; building without it")

    async def _wait_repo_answer(self) -> RepoAnswerSignal:
        """Wait for the FDE's `repo_answer` (or `cancel`). There is no deadline: the build waits as
        long as it takes, and the FDE is reminded every REPO_REMINDER_AFTER."""
        self.stage = BuildStage.WAIT_REPO
        self.pending_answer = None
        self.waiting_repo = True
        await self._notify("sub_skill.repo_question")
        while True:
            try:
                await workflow.wait_condition(
                    lambda: self.pending_answer is not None or self.cancel_request is not None,
                    timeout=REPO_REMINDER_AFTER,
                )
                break
            except TimeoutError:
                await self._notify(REMINDER_NOTIFICATION)
        self._checkpoint()
        answer = self.pending_answer
        if answer is None:  # unreachable: the condition above holds only with one of the two
            raise _CancelRequested
        return answer

    async def _sandbox_tests(self, ref: BuildStageInput) -> None:
        """Sandbox infrastructure trouble (after Temporal's retries) blocks the Sub-Skill and waits
        for the FDE; it never reaches the correction loop and never uses a correction."""
        while True:
            try:
                await self._call(BuildStage.RUN_SANDBOX_TESTS, run_sandbox_tests, ref)
                return
            except ActivityError as error:
                if not isinstance(error.cause, ApplicationError | ActivityTimeout):
                    raise  # a cancellation, not an infrastructure failure
            while not await self._blocked_then_retried(ref):
                pass

    async def _blocked_then_retried(self, ref: BuildStageInput) -> bool:
        """TESTING_BLOCKED until the FDE's `retry`, then (#704) the tests are generated again: a
        dataset the sandbox refused is replaced, one that fits is reused and the suite follows.
        False when the model could not write them: blocked again, the Sub-Skill is TESTING and
        `generation_failed` only leaves BUILDING."""
        await self._apply("sandbox_unavailable")
        await self._notify("sub_skill.testing_blocked")
        await self._wait_retry()  # `retry` takes it back to TESTING
        self.blocked_retries += 1
        if not self._regenerates_tests():
            return True
        try:
            await self._call(BuildStage.GENERATE_TESTS, generate_tests, ref)
            await self._call(BuildStage.BUILD_PROMPTFOO_SUITE, build_promptfoo_suite, ref)
        except _Failure as failure:
            if failure.kind != GENERATION_FAILED:
                raise
            return False
        return True

    def _regenerates_tests(self) -> bool:
        """Whether this retry runs the #704 regeneration. The SDK remembers a patch's first answer
        for the whole run, so a build that was retried from TESTING_BLOCKED on the old code keeps
        False forever (#706); each later retry asks its own id, which only new code writes."""
        return workflow.patched(RETRY_TESTS_PATCH) or workflow.patched(
            f"{RETRY_TESTS_PATCH}-{self.blocked_retries}"
        )

    async def _enter_correction(self, failure: _Failure) -> None:
        """CORRECTING (gates, tests) or DEPENDENCY_FAILED (libraries)."""
        if failure.kind == DEPENDENCY_MISSING:
            await self._apply("dependency_missing")
        elif failure.kind == TESTS_FAILED:
            await self._apply("tests_failed")
        else:
            await self._apply("gate_failed")

    async def _correct(self, failure: _Failure) -> bool:
        """One correction. It is spent even if the corrector changed nothing. False when the
        corrector itself gave up (no further correction would help either), or when it changed
        what the Sub-Skill means: that patch is held for the FDE (`_exhausted`), never applied."""
        self.corrections += 1
        try:
            result: CorrectionResult = await self._call(
                BuildStage.CORRECT,
                correct,
                CorrectionInput(
                    **self._ref(),
                    cycle=self.cycle,
                    attempt=self.attempt,  # the failed pass: one correction per failed pass
                    failed_gate=failure.gate.value,
                    finding_ids=list(failure.finding_ids),
                ),
            )
        except ActivityError as error:
            if not isinstance(error.cause, ApplicationError):
                raise
            self.corrections = MAX_CORRECTIONS
            return False
        if result.isatvon_patch is IsatvonPatchClass.BEHAVIOUR and workflow.patched(REVIEW_PATCH):
            self.held_patch = list(result.changed_paths)
            return False
        await self._apply("correction_applied")
        return True

    async def _exhausted(self) -> None:
        """No correction left: NEEDS_FDE_REVIEW (DEPENDENCY_FAILED stays as it is), then tell the
        FDE which findings to look at and that `retry` is the next action."""
        held = self.held_patch
        if self.state is SubSkillState.CORRECTING:
            await self._apply("attempts_exhausted" if held is None else "isatvon_review_required")
        if workflow.patched(FINDINGS_PATCH):
            self.findings = list(self.cycle_findings)  # all attempts' findings, not the last pass's
        if self.state is SubSkillState.DEPENDENCY_FAILED:
            kind = "sub_skill.dependency_failed"
        else:
            kind = "sub_skill.needs_fde_review" if held is None else "sub_skill.isatvon_review"
        extra = {} if held is None else {"patch": "BEHAVIOUR", "changed_paths": _summary(held)}
        await self._notify(kind, **extra)

    async def _generation_failed(self, failure: _Failure) -> None:
        """The model could not answer: NEEDS_FDE_REVIEW, tell the FDE why (the error type) and that
        `retry` is the next action, then wait for it. No code attempt exists to clean up: the stage
        writes its row only after the model answered. (A review leaves the assembled attempt; the
        next cycle has its own attempt keys.)"""
        await self._apply("generation_failed")
        stage = {
            BuildStage.GENERATE_TESTS: "test generation",
            BuildStage.REVIEW: "review",
            BuildStage.CHOOSE_REPO: "repository choice",
        }.get(failure.gate, "body generation")
        await self._notify("sub_skill.generation_error", error=failure.cause, stage=stage)
        await self._wait_retry()

    async def _wait_retry(self) -> None:
        """Wait for `retry` (or `cancel`), then apply it in the FDE's name."""
        self.stage = BuildStage.WAIT_RETRY
        self.pending_retry = None
        self.waiting = True
        await workflow.wait_condition(
            lambda: self.pending_retry is not None or self.cancel_request is not None
        )
        self._checkpoint()
        retry = self.pending_retry
        if retry is None:  # unreachable: the condition above holds only with one of the two
            raise _CancelRequested
        self.pending_retry = None
        await self._apply("retry", Actor.FDE, retry.actor_id)

    # --- helpers ---------------------------------------------------------------------------------

    def _need_input(self) -> SubSkillBuildInput:
        if self.inp is None:
            raise RuntimeError("build not started")
        return self.inp

    def _ref(self) -> dict[str, Any]:
        inp = self._need_input()
        return {
            "tenant_id": inp.tenant_id,
            "project_id": inp.project_id,
            "run_id": inp.run_id,
            "correlation_id": inp.correlation_id,
            "workflow_id": inp.workflow_id,
            "sub_skill_id": inp.sub_skill_id,
            "build_no": inp.build_no,
        }

    def _stage_input(self) -> BuildStageInput:
        return BuildStageInput(**self._ref(), cycle=self.cycle, attempt=self.attempt)

    def _checkpoint(self) -> None:
        if self.cancel_request is not None:
            raise _CancelRequested

    def _key(self, step: str) -> str:
        self.sequence += 1
        return f"{workflow.info().first_execution_run_id}:sub_skill:{step}:{self.sequence}"

    async def _call(self, stage: BuildStage, fn: Callable[..., Any], payload: Any) -> Any:
        """Run a stage activity per TD §13.3. GateFailed / TestsFailed / TemplateError become a
        `_Failure` (finding ids from the error); anything else propagates."""
        self._checkpoint()
        self.stage = stage
        spec = SPECS[stage]
        try:
            return await workflow.execute_activity(
                fn,
                payload,
                task_queue=spec.queue.value,
                start_to_close_timeout=spec.timeout,
                heartbeat_timeout=spec.heartbeat,
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=1),
                    maximum_interval=timedelta(seconds=30),
                    maximum_attempts=spec.attempts,
                    non_retryable_error_types=list(spec.non_retryable),
                ),
            )
        except ActivityError as error:
            cause = error.cause
            if isinstance(cause, ApplicationError) and cause.type in (
                GATE_FAILED,
                TESTS_FAILED,
                TEMPLATE_ERROR,
            ):
                raise _Failure(cause.type, stage, _finding_ids(cause)) from None
            if (
                isinstance(cause, ApplicationError)
                and cause.type in PLATFORM_DEFECTS
                and workflow.patched(PLATFORM_PATCH)
            ):
                raise _Failure(TEMPLATE_ERROR, stage, [], cause.type) from None
            if stage in MODEL_STAGES and workflow.patched(GENERATION_PATCH):
                code = _model_failure(cause)
                if code is not None:
                    raise _Failure(GENERATION_FAILED, stage, [], code) from None
            raise

    async def _apply(self, event: str, actor: Actor = Actor.SYSTEM, actor_id: str = SYSTEM) -> None:
        inp = self._need_input()
        await workflow.execute_activity(
            apply_pipeline_transition,
            TransitionRequest(
                tenant_id=inp.tenant_id,
                project_id=inp.project_id,
                machine=MachineName.SUB_SKILL,
                entity_id=inp.sub_skill_id,
                event=event,
                actor=actor,
                actor_id=actor_id,
                correlation_id=inp.correlation_id,
                idempotency_key=self._key(event),
                run_id=inp.run_id,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STATE_ACTIVITY,
        )
        if event == "retry":
            self.state = (
                SubSkillState.TESTING
                if self.state is SubSkillState.TESTING_BLOCKED
                else SubSkillState.BUILDING
            )
        else:
            self.state = TARGET[event]

    async def _notify(self, kind: str, **extra: str) -> None:
        inp = self._need_input()
        payload = {
            **extra,
            "workflow_id": str(inp.workflow_id),
            "build_no": str(inp.build_no),
            "state": self.state.value,
            "cycle": str(self.cycle),
            "corrections_used": str(self.corrections),
        }
        if self.findings:
            payload["finding_ids"] = ",".join(str(f) for f in self.findings)
        if self.state in WAITING_STATES:
            payload["next_action"] = "retry"
        await workflow.execute_activity(
            notify,
            NotifyRequest(
                tenant_id=inp.tenant_id,
                project_id=inp.project_id,
                type=kind,
                entity_type="sub_skill",
                entity_id=inp.sub_skill_id,
                payload=payload,
                correlation_id=inp.correlation_id,
                idempotency_key=self._key(kind),
                run_id=inp.run_id,
            ),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STATE_ACTIVITY,
        )
