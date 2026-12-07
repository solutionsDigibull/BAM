"""The real `generate_bodies`, `assemble` and `correct` stages on the worker (E11.2b, #355).

E11.2 to E11.4 built the three stages as classes with injected dependencies, but the worker kept
registering the stubs in `stubs.py`. This module is the wiring: it builds the dependencies (the
`LlmClient`, the storage backend, the stores) and the `inputs` loaders, and registers one activity
per stage under the stub's name and queue with the same Pydantic in/out models, so `SubSkillBuild`
does not change. The stub functions stay in `stubs.py` as the workflow's typed handles; they are
just no longer registered.

The loaders rebuild what the earlier stages produced from the database; no stage passes a payload:

* The manifest is the row `build_manifest` stored for the stage key; its sealed library pins are
  what `check_libraries` resolved. The template is the one it names, at the hash it names.
* The skeleton is rendered again from that manifest with `render_manifest`. It is deterministic and
  is what the `render_skeleton` stage (still a stub) would produce.
* `modules` are the top-level modules of the pinned libraries, from the registry of the image digest
  the manifest pinned.
* The Sub-Skill is the stored row. After a correction that patched the ISATVON it is the patched
  one: the newest `isatvon_corrected` audit row of this cycle (E11.4 keeps it there), and the loop
  spec is compiled from it.
* `assemble` loads the manifest of the code attempt's own `manifest_id`, not of the current pass: a
  correction records the manifest of the pass that failed, and the skeleton has to match it.
* `correct` gets no sandbox trace yet (the test stages are stubs).
"""

import asyncio
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sbam_api.audit import repository as audit
from sbam_api.builds.repository import CodeAttemptRepository
from sbam_api.db.repository import TenantContext
from sbam_api.isatvon.repository import SubSkillRepository
from sbam_api.manifests.repository import SubSkillManifestRepository
from sbam_api.projects.repository import ProjectRepository
from sbam_api.registry.repository import registry_for_digest
from sbam_api.repo_catalog.service import build_for as repo_catalog
from sbam_api.request_change import notes as request_change_notes
from sbam_api.scan.clamd import ClamdClient
from sbam_api.schema_sql.repository import WorkflowSchemaRepository
from sbam_api.storage.base import StorageBackend
from sbam_api.storage.factory import make_backend
from sbam_api.workflows.repository import WorkflowRepository
from sbam_contracts.build import BuildStageInput, CorrectionInput, CorrectionResult
from sbam_contracts.build_dashboard import GateStatus
from sbam_contracts.isatvon14 import SubSkill
from sbam_contracts.manifest import SkillManifest
from sbam_contracts.pipeline import IdResult
from sbam_contracts.repo_choice import ChooseRepoInput, ChooseRepoResult
from sbam_contracts.runs import TaskQueue
from sbam_contracts.sandbox import normalize_digest
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.build import assemble as assemble_stage
from sbam_workers.build import bodies as bodies_stage
from sbam_workers.build import correct as correct_stage
from sbam_workers.build.agent_stage import AgentContext, AgentRunner
from sbam_workers.build.assemble import Assemble, AssembleInputs, SqlBundleStore
from sbam_workers.build.bodies import BodiesInputs, GenerateBodies, SqlAttemptStore
from sbam_workers.build.codegen.package import agent_mode
from sbam_workers.build.codegen.params import (
    CHANGE_NOTES_PARAM,
    GATES_PARAM,
    MAX_SCHEMA_BYTES,
    SCHEMA_PARAM,
    params_from_manifest,
)
from sbam_workers.build.codegen.render import render_manifest
from sbam_workers.build.codegen.store import LoadedTemplate, load_template
from sbam_workers.build.correct import (
    AUDIT_ENTITY,
    Correct,
    CorrectionInputs,
    SqlCorrectionStore,
)
from sbam_workers.build.diagnose import Diagnoser
from sbam_workers.build.gates import ast_gate as ast_gate_stage_module
from sbam_workers.build.gates import compliance as compliance_stage_module
from sbam_workers.build.gates import import_gate as import_gate_stage_module
from sbam_workers.build.gates import static_gate as static_gate_stage_module
from sbam_workers.build.gates.ast_gate import AstGate
from sbam_workers.build.gates.compliance import ComplianceGates
from sbam_workers.build.gates.errors import IMPORT_GATE_INFRA
from sbam_workers.build.gates.import_gate import ImportGate
from sbam_workers.build.gates.sandbox_import_runner import SandboxImportRunner
from sbam_workers.build.gates.static_gate import StaticGate
from sbam_workers.build.gates.static_tools import make_tools
from sbam_workers.build.gates.toolchain import Executor, LocalExecutor, SidecarExecutor
from sbam_workers.build.repo_choice import STAGE as CHOOSE_REPO_STAGE
from sbam_workers.build.repo_choice import ChoiceInputs, ChooseRepo, SqlChoiceStore
from sbam_workers.build.review import STAGE as REVIEW_STAGE
from sbam_workers.build.review import Review, ReviewInputs
from sbam_workers.isatvon.loop_spec import LoopSpecError, compile_definition
from sbam_workers.llm.client import LlmClient
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import SqlCallStore
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.registry import activity_for
from sbam_workers.sandbox.backend import SandboxInfraError
from sbam_workers.sandbox.factory import make_sandbox
from sbam_workers.settings import WorkerSettings
from sbam_workers.test import promptfoo_suite as suite_stage
from sbam_workers.test import testgen as testgen_stage
from sbam_workers.test.input_format import InputFormats
from sbam_workers.test.promptfoo_suite import BuildPromptfooSuite
from sbam_workers.test.testgen import GenerateTests, SqlDatasetStore

INPUT_MISMATCH = assemble_stage.INPUT_MISMATCH
LOOP_SPEC_INVALID = "LoopSpecInvalid"


def _mismatch(message: str, kind: str = INPUT_MISMATCH) -> ApplicationError:
    return ApplicationError(message, type=kind, non_retryable=True)


@dataclass(frozen=True)
class Loaded:
    """One pass's manifest, its template, the libraries' modules and the effective Sub-Skill."""

    manifest_id: uuid.UUID
    manifest: SkillManifest
    template: LoadedTemplate
    modules: tuple[str, ...]
    sub_skill: dict[str, Any]


def loop_spec_of(sub_skill: Mapping[str, Any]) -> bytes:
    """RFC 8785 `loop_spec.json` of a structured Sub-Skill (E9.2). A bound that does not compile
    cannot be retried into working."""
    try:
        definition = SubSkill.model_validate(sub_skill).isatvon_definition
        return compile_definition(definition).canonical_bytes
    except LoopSpecError as exc:
        raise _mismatch(f"the loop spec does not compile: {exc}", LOOP_SPEC_INVALID) from exc


def gates_text(sub_skill: Mapping[str, Any]) -> str:
    """What the loop compares the tools' outputs against. The model wrote `status` as a sentence
    while the success gate was `status == 'Valid'`: it was never shown the gate, so every pass
    failed and every case escalated, whatever the code did."""
    d = sub_skill.get("isatvon_definition", {})
    v, o = d.get("v_variables", {}), d.get("o_outcome", {})
    return json.dumps(
        {
            "success_gate": v.get("success_gate"),
            "no_op_condition": v.get("no_op_condition"),
            "escalation_condition": v.get("escalation_condition"),
            "max_iterations": v.get("max_iterations"),
            "output_schema": o.get("json_schema"),
        },
        sort_keys=True,
    )


class SqlBuildInputs:
    """The `inputs` loaders of the three stages (see the module docstring)."""

    def __init__(
        self, sessions: sessionmaker[Session], storage: StorageBackend | None = None
    ) -> None:
        self.sessions = sessions
        self.storage = storage

    @staticmethod
    def _ctx(inp: BuildStageInput) -> TenantContext:
        return TenantContext(inp.tenant_id, inp.project_id)

    def _schema_text(self, session: Session, inp: BuildStageInput) -> str:
        """The Workflow's latest passed schema.sql, or "" when there is none or no storage."""
        if self.storage is None:
            return ""
        row = WorkflowSchemaRepository(session, self._ctx(inp)).latest(
            inp.workflow_id, status=GateStatus.PASSED
        )
        if row is None or not row.storage_key:
            return ""
        try:
            with self.storage.open(row.storage_key) as stream:
                return stream.read(MAX_SCHEMA_BYTES).decode("utf-8", "replace")
        except (OSError, KeyError):
            return ""  # no schema text: the request goes without it, as before

    async def schema_text(self, inp: BuildStageInput) -> str:
        def load() -> str:
            with self.sessions() as session:
                return self._schema_text(session, inp)

        return await asyncio.to_thread(load)

    def _params(self, session: Session, inp: BuildStageInput, loaded: Loaded) -> dict[str, Any]:
        """The manifest's params, plus (when storage is wired) the Workflow's schema.sql under
        `workflow_schema`. The model writes SQL against that schema and was never shown it: it made
        up a table (`fresh_state`) and no correction could fix what it could not see. The key is
        not a template parameter; the request builders move it into its own block."""
        params: dict[str, Any] = dict(params_from_manifest(loaded.manifest))
        schema = self._schema_text(session, inp)
        if schema:
            params[SCHEMA_PARAM] = schema
        params[GATES_PARAM] = gates_text(loaded.sub_skill)
        change_notes = self._change_notes(session, inp)
        if change_notes:
            params[CHANGE_NOTES_PARAM] = json.dumps(change_notes, ensure_ascii=False)
        return params

    def _change_notes(self, session: Session, inp: BuildStageInput) -> list[str]:
        """The FDE's change notes about this Sub-Skill (#767), as texts for a data block. Only the
        coder's request gets them: no gate, test or manifest reads a note."""
        workflow = WorkflowRepository(session, self._ctx(inp)).get(inp.workflow_id)
        if workflow is None:
            return []
        return request_change_notes.coder_notes(
            session, inp.tenant_id, inp.workflow_id, workflow.version, inp.sub_skill_id
        )

    def _load(
        self, session: Session, inp: BuildStageInput, manifest_id: uuid.UUID | None
    ) -> Loaded:
        """`manifest_id` None: the manifest of this pass; else that one (see `assemble`)."""
        ctx = self._ctx(inp)
        manifests = SubSkillManifestRepository(session, ctx)
        row = (
            manifests.find(inp.sub_skill_id, inp.build_no, inp.cycle, inp.attempt)
            if manifest_id is None
            else manifests.get(manifest_id)
        )
        if row is None:
            raise _mismatch(
                f"no manifest for {inp.sub_skill_id} build {inp.build_no} attempt {inp.attempt}"
            )
        manifest = SkillManifest.model_validate(row.manifest)
        ref = manifest.sbam_build_record.build.template
        template = load_template(ref.name, ref.version)
        if template.sha256 != ref.sha256:
            raise _mismatch(f"template {ref.name} {ref.version} changed since the manifest")
        registry = registry_for_digest(session, row.runtime_digest)
        if registry is None:  # check_libraries stops the build first; fail closed all the same
            raise _mismatch("no runtime registry for the manifest's runtime image digest")
        modules: set[str] = set()
        for library in manifest.sbam_build_record.build.libraries:
            package = registry.package(library.package)
            if package is not None:  # template-provided packages are not in the registry
                modules.update(package.top_level_modules)
        return Loaded(
            row.id, manifest, template, tuple(sorted(modules)), self._sub_skill(session, inp)
        )

    def _sub_skill(self, session: Session, inp: BuildStageInput) -> dict[str, Any]:
        """The Sub-Skill as the corrections left it: the newest patch of the cycle, else the row."""
        ctx = self._ctx(inp)
        sub = SubSkillRepository(session, ctx).get(inp.sub_skill_id)
        if sub is None or sub.workflow_id != inp.workflow_id:
            raise _mismatch(f"Sub-Skill {inp.sub_skill_id} is not in this run")
        for attempt in range(inp.attempt, 0, -1):  # the correction that made attempt N is keyed N
            earlier = audit.find_by_key(
                session,
                inp.tenant_id,
                AUDIT_ENTITY,
                str(inp.sub_skill_id),
                correct_stage.stage_key(inp, attempt),
            )
            if earlier is not None and earlier.after is not None:
                patched: dict[str, Any] = dict(earlier.after["sub_skill"])
                return patched
        return dict(sub.isatvon)

    def _bodies(self, inp: BuildStageInput) -> BodiesInputs:
        with self.sessions() as session:
            loaded = self._load(session, inp, None)
            return BodiesInputs(
                template=loaded.template,
                params=self._params(session, inp, loaded),
                skeleton=render_manifest(loaded.template, loaded.manifest),
                modules=loaded.modules,
                manifest_id=loaded.manifest_id,
            )

    def _assemble(self, inp: BuildStageInput) -> AssembleInputs:
        with self.sessions() as session:
            attempt = CodeAttemptRepository(session, self._ctx(inp)).find(
                inp.sub_skill_id, inp.build_no, inp.cycle, inp.attempt
            )
            if attempt is None:  # generate_bodies always runs first; a missing row is a wiring bug
                raise _mismatch(
                    f"no code_attempts row for {inp.sub_skill_id} attempt {inp.attempt}"
                )
            loaded = self._load(session, inp, attempt.manifest_id)
            return AssembleInputs(
                template=loaded.template,
                params=params_from_manifest(loaded.manifest),
                skeleton=render_manifest(loaded.template, loaded.manifest),
                loop_spec=loop_spec_of(loaded.sub_skill),
                manifest_id=loaded.manifest_id,
                modules=loaded.modules,
            )

    def _correction(self, inp: CorrectionInput) -> CorrectionInputs:
        with self.sessions() as session:
            loaded = self._load(session, inp, None)
            return CorrectionInputs(
                template=loaded.template,
                params=self._params(session, inp, loaded),
                skeleton=render_manifest(loaded.template, loaded.manifest),
                modules=loaded.modules,
                sub_skill=loaded.sub_skill,
                manifest_id=loaded.manifest_id,
            )

    def _review(self, inp: BuildStageInput) -> ReviewInputs:
        with self.sessions() as session:
            attempt = CodeAttemptRepository(session, self._ctx(inp)).find(
                inp.sub_skill_id, inp.build_no, inp.cycle, inp.attempt
            )
            if attempt is None:  # the gates ran on this attempt; a missing row is a wiring bug
                raise _mismatch(
                    f"no code_attempts row for {inp.sub_skill_id} attempt {inp.attempt}"
                )
            loaded = self._load(session, inp, attempt.manifest_id)
            return ReviewInputs(
                sub_skill=loaded.sub_skill,
                skeleton=render_manifest(loaded.template, loaded.manifest),
            )

    def _tests_sub_skill(self, inp: BuildStageInput) -> dict[str, Any]:
        with self.sessions() as session:
            return self._sub_skill(session, inp)

    def _choice(self, inp: BuildStageInput) -> ChoiceInputs:
        """The goal, the Sub-Skill as the corrections left it and the project's catalogue (#756)."""
        with self.sessions() as session:
            project = ProjectRepository(session, self._ctx(inp)).get(inp.project_id)
            return ChoiceInputs(
                goal=(project.goal if project is not None else None) or "",
                sub_skill=self._sub_skill(session, inp),
                catalog=repo_catalog(session, self._ctx(inp), inp.project_id).candidates,
            )

    async def choice(self, inp: BuildStageInput) -> ChoiceInputs:
        return await asyncio.to_thread(self._choice, inp)

    async def tests_sub_skill(self, inp: BuildStageInput) -> dict[str, Any]:
        """The Sub-Skill as the corrections left it, for `generate_tests` (E13.4)."""
        return await asyncio.to_thread(self._tests_sub_skill, inp)

    async def bodies(self, inp: BuildStageInput) -> BodiesInputs:
        return await asyncio.to_thread(self._bodies, inp)

    async def assemble(self, inp: BuildStageInput) -> AssembleInputs:
        return await asyncio.to_thread(self._assemble, inp)

    async def review(self, inp: BuildStageInput) -> ReviewInputs:
        return await asyncio.to_thread(self._review, inp)

    async def correction(self, inp: CorrectionInput) -> CorrectionInputs:
        return await asyncio.to_thread(self._correction, inp)


# --- the registered stages ------------------------------------------------------------------------
# Built on first use, one stage at a time, so a worker only needs what its queue's stages need.


def _llm(settings: WorkerSettings, sessions: sessionmaker[Session]) -> LlmClient:
    return LlmClient(settings, PromptRegistry(), SqlCallStore(sessions), LangfuseTracer(settings))


@lru_cache(maxsize=1)
def _generate() -> GenerateBodies:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    storage = make_backend(settings)
    return GenerateBodies(
        SqlBuildInputs(sessions, storage).bodies,
        _llm(settings, sessions),
        SqlAttemptStore(sessions),
        AgentRunner(None, AgentContext(sessions, storage)) if agent_mode() else None,
    )


@lru_cache(maxsize=1)
def _assemble() -> Assemble:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    return Assemble(
        SqlBuildInputs(sessions).assemble, make_backend(settings), SqlBundleStore(sessions)
    )


@lru_cache(maxsize=1)
def _correct() -> Correct:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    storage = make_backend(settings)
    client = _llm(settings, sessions)
    return Correct(
        SqlBuildInputs(sessions, storage).correction,
        client,
        SqlCorrectionStore(sessions),
        AgentRunner(None, AgentContext(sessions, storage)) if agent_mode() else None,
        Diagnoser(client) if agent_mode() else None,
    )


@lru_cache(maxsize=1)
def _ast_gate() -> AstGate:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    return AstGate(SqlBuildInputs(sessions).assemble, make_backend(settings), sessions)


@lru_cache(maxsize=1)
def _choose_repo() -> ChooseRepo:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    return ChooseRepo(
        SqlBuildInputs(sessions).choice, SqlChoiceStore(sessions), _llm(settings, sessions)
    )


@lru_cache(maxsize=1)
def _review_stage() -> Review:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    storage = make_backend(settings)
    context = AgentContext(sessions, storage)
    return Review(
        SqlBuildInputs(sessions).review,
        storage,
        sessions,
        _llm(settings, sessions),
        context.sow_text if agent_mode() else None,
        context.documents_text if agent_mode() else None,
    )


@activity_for(TaskQueue.LLM)
@activity.defn(name=bodies_stage.STAGE)
async def generate_bodies_stage(inp: BuildStageInput) -> IdResult:
    """LLM bodies for one build attempt (E11.2); a pre-check failure is GateFailed."""
    return await _generate().run(inp)


@activity_for(TaskQueue.BUILD)
@activity.defn(name=assemble_stage.STAGE)
async def assemble_stage_activity(inp: BuildStageInput) -> IdResult:
    """Skeleton + bodies -> the stored code bundle (E11.3); a syntax failure is GateFailed."""
    return await _assemble().run(inp)


@lru_cache(maxsize=1)
def _static_gate() -> StaticGate:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    clamd = ClamdClient(settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds)
    executor: Executor = (
        SidecarExecutor(Path(settings.toolchain_jobs_dir), settings.toolchain_timeout_seconds)
        if settings.toolchain_jobs_dir
        else LocalExecutor()
    )
    return StaticGate(
        make_backend(settings),
        sessions,
        clamd,
        make_tools(executor),
        max_signature_age=timedelta(hours=settings.clamav_max_signature_age_hours),
    )


def runtime_image_of(sessions: sessionmaker[Session]) -> Callable[[BuildStageInput], str]:
    """The skill-runtime image the build pinned: `skill-runtime@sha256:...` from the digest of the
    manifest of this very code attempt (the import gate refuses anything that is not a digest)."""

    def image_for(inp: BuildStageInput) -> str:
        ctx = TenantContext(inp.tenant_id, inp.project_id)
        with sessions() as session:
            attempt = CodeAttemptRepository(session, ctx).find(
                inp.sub_skill_id, inp.build_no, inp.cycle, inp.attempt
            )
            row = (
                None
                if attempt is None or attempt.manifest_id is None
                else SubSkillManifestRepository(session, ctx).get(attempt.manifest_id)
            )
            if row is None:
                raise _mismatch("no manifest for the code attempt: the import gate has no image")
            return f"skill-runtime@{normalize_digest(row.runtime_digest)}"

    return image_for


def _import_gate() -> ImportGate:
    """The import gate on the sandbox adapter (#761). A worker with no sandbox configured gives
    `IMPORT_GATE_INFRA`: retried, never a correction and never a verdict."""
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    try:
        sandbox = make_sandbox(settings)
    except SandboxInfraError as exc:
        raise ApplicationError(str(exc), type=IMPORT_GATE_INFRA) from exc
    runner = SandboxImportRunner(sandbox.backend, environment=settings.sbam_env)
    return ImportGate(make_backend(settings), sessions, runner, runtime_image_of(sessions))


@lru_cache(maxsize=1)
def _compliance_gates() -> ComplianceGates:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    return ComplianceGates(make_backend(settings), sessions)


@lru_cache(maxsize=1)
def _generate_tests() -> GenerateTests:
    settings, sessions = WorkerSettings(), mirror.sessions()  # type: ignore[call-arg]
    client = _llm(settings, sessions)
    return GenerateTests(
        SqlBuildInputs(sessions).tests_sub_skill,
        client,
        SqlDatasetStore(sessions, make_backend(settings)),
        SqlBuildInputs(sessions, make_backend(settings)).schema_text,
        rubric_grading=bool(settings.promptfoo_jobs_dir),
        formats=InputFormats(sessions, make_backend(settings), client) if agent_mode() else None,
    )


@lru_cache(maxsize=1)
def _build_promptfoo_suite() -> BuildPromptfooSuite:
    sessions = mirror.sessions()
    return BuildPromptfooSuite(SqlBuildInputs(sessions).tests_sub_skill, sessions)


@activity_for(TaskQueue.BUILD)
@activity.defn(name=ast_gate_stage_module.STAGE)
async def ast_gate_stage_activity(inp: BuildStageInput) -> IdResult:
    """AST syntax, skeleton, manifest conformance and rule checks on the stored bundle (E12.2,
    E12.3); a failed gate is GateFailed with the attempt id, the verdicts in `gate_results`."""
    return await _ast_gate().run(inp)


@activity_for(TaskQueue.BUILD)
@activity.defn(name=static_gate_stage_module.STAGE)
async def static_gate_stage_activity(inp: BuildStageInput) -> IdResult:
    """Ruff, Black, MyPy, Bandit and ClamAV on the stored bundle (E12.4); a blocking finding is
    GateFailed with the attempt id, a tool that gives no verdict is retried, never corrected."""
    return await _static_gate().run(inp)


@activity_for(TaskQueue.BUILD)
@activity.defn(name=import_gate_stage_module.STAGE)
async def import_gate_stage_activity(inp: BuildStageInput) -> IdResult:
    """Every module of the stored bundle imports, with no side effect, in a sandbox VM of the pinned
    runtime (#761); a failed import is GateFailed with the attempt id, the verdict in
    `gate_results`, and a sandbox that cannot be reached is the retryable IMPORT_GATE_INFRA."""
    return await _import_gate().run(inp)


@activity_for(TaskQueue.BUILD)
@activity.defn(name=compliance_stage_module.STAGE)
async def compliance_gates_stage_activity(inp: BuildStageInput) -> IdResult:
    """The licence, dependency vulnerability and MCP compliance rows certification needs (#761);
    a failing row is GateFailed with the attempt id, the findings in `gate_results`."""
    return await _compliance_gates().run(inp)


@activity_for(TaskQueue.LLM)
@activity.defn(name=testgen_stage.STAGE)
async def generate_tests_stage_activity(inp: BuildStageInput) -> IdResult:
    """Synthetic test cases and files for the Sub-Skill, stored as a new dataset version (E13.4)."""
    return await _generate_tests().run(inp)


@activity_for(TaskQueue.TEST)
@activity.defn(name=suite_stage.STAGE)
async def build_promptfoo_suite_stage_activity(inp: BuildStageInput) -> IdResult:
    """The Promptfoo suite of this build, built and checked from the stored test data (E13.6)."""
    return await _build_promptfoo_suite().run(inp)


@activity_for(TaskQueue.LLM)
@activity.defn(name=correct_stage.STAGE)
async def correct_stage_activity(inp: CorrectionInput) -> CorrectionResult:
    """The correction written as the next attempt (E11.4)."""
    return await _correct().run(inp)


@activity_for(TaskQueue.LLM)
@activity.defn(name=REVIEW_STAGE)
async def review_code_stage_activity(inp: BuildStageInput) -> IdResult:
    """One model review of the stored bundle after the AST and static gates passed (#759); a FAIL
    is GateFailed with the attempt id, the verdict and findings in `gate_results`. Not called by
    `SubSkillBuild` yet."""
    return await _review_stage().run(inp)


@activity_for(TaskQueue.LLM)
@activity.defn(name=CHOOSE_REPO_STAGE)
async def choose_repo_stage_activity(inp: ChooseRepoInput) -> ChooseRepoResult:
    """Score the Admin catalogue and decide, or record the question for the FDE (#756). Called by
    `SubSkillBuild` first without an answer and again with the FDE's answer after the wait."""
    return await _choose_repo().run(inp)
