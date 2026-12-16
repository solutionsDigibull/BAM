"""Agent package mode (SBAM_CODEGEN_MODE=agent): the build's alternative to the model for a
Sub-Skill's code.

`generate_bodies` (and `correct`) normally ask `sbam-codegen` for slot bodies. In agent mode
they ask
the agent sidecar (`compose/agent-runner`, the Claude Code CLI on a seat) for whole modules instead.
Everything here is plain worker code: it sends the sidecar files (the Sub-Skill's contract, the
approved
SOW, the project's parsed documents, the workflow schema) and gets files back. The result is
stored on
the same `code_attempts` row as bodies would be: the platform-written glue bodies
(`codegen.package.glue_bodies`) plus the agent's `pkg_*` modules under `bodies["package_files"]`, so
`assemble` and every gate that follows are unchanged apart from template 1.1.0's package rules.

Documented exception to "LLM calls go only through Bifrost" (AGENTS.md): the agent runs on a
Claude seat,
not through the `sbam-*` aliases, so it writes no `llm_calls` row and is outside the token
budget. It
is off unless SBAM_CODEGEN_MODE=agent is set on the worker.
"""

import ast
import asyncio
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from sbam_api.core.conventions import ApiError
from sbam_api.db.repository import TenantContext
from sbam_api.ingest.repository import DocumentRepository, DocumentVersionRepository
from sbam_api.isatvon.service import require_approved_sow
from sbam_api.storage.base import StorageBackend
from sbam_api.workflows.repository import WorkflowRepository
from sbam_contracts.build import BuildStageInput
from sqlalchemy.orm import Session, sessionmaker
from temporalio.exceptions import ApplicationError

from sbam_workers.build.codegen import allowlist as body_rules
from sbam_workers.build.codegen.bodies import (
    BodyFinding,
    BodyFindingCode,
    _check_state_queries,
    schema_tables,
)
from sbam_workers.build.codegen.bundle import PACKAGE_FILES_FIELD, PKG_FILE
from sbam_workers.build.codegen.package import ACTION_ENTRY, CHECK_ENTRY, glue_bodies
from sbam_workers.build.codegen.params import GATES_PARAM, SCHEMA_PARAM
from sbam_workers.knowledge.derivatives import DOC_MD, derivatives_of

URL_ENV: Final = "AGENT_RUNNER_URL"
PACK_ENV: Final = (
    "AGENT_PACK"  # a pack folder (compose/agent-runner/pack), sent as in/pack/; unset: off
)
SECRET_ENV: Final = "AGENT_RUNNER_SECRET"  # noqa: S105 - the variable's name, not a secret
AGENT_FAILED: Final = "AgentFailed"
SOW_UNAVAILABLE: Final = "SowUnavailable"  # error type: no approved SOW to build from
# The approved Sub-Skill spec is the scope. It overrides any instruction that says to implement
# every rule the documents imply: the reviewer judges the code against this spec and files a finding
# for behaviour it does not state.
SCOPE_RULE: Final = (
    "Scope: implement exactly what this Sub-Skill's contract in this file states (its action_step, "
    "acceptance_check, inputs, outputs, enums and parameters) and nothing more. The SOW and the "
    "documents give the exact values, thresholds and definitions for what the contract states; "
    "they do not add behaviour, except that a SOW rule which decides one of this contract's "
    "declared output values or enum members (for example a disqualified classification) is part of "
    "the contract and must be implemented. A rule found in the documents that decides nothing this "
    "contract outputs belongs to another Sub-Skill or to nobody yet: do not implement it, and list "
    "it in out/NOTES.md under 'Out of scope'. Never invent a value: take every table, list, "
    "region, rep and threshold from the SOW or the documents, and cite its source in a comment. "
    "This overrides any wording elsewhere that asks you to implement every rule the documents "
    "imply."
)
# BAM's allowlist was written for short model bodies; in package mode these three are advisory only
# (class definitions such as pydantic models, __all__, and `object` as a base).
ADVISORY: Final = ("ClassDef is not allowed", "dunder name '__all__'", "builtin 'object'")
_NAME: Final = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class AgentResult:
    files: Mapping[str, str]
    state_queries: Mapping[str, str]
    notes: str
    cli: Mapping[str, Any] = field(default_factory=dict)


def _failed(reason: str, *, retryable: bool) -> ApplicationError:
    return ApplicationError(
        f"the agent sidecar could not build the code: {reason}",
        type=AGENT_FAILED,
        non_retryable=not retryable,
    )


class AgentClient:
    """The sidecar's HTTP API (`compose/agent-runner/server.py`). Blocking: call it in a thread."""

    def __init__(self, url: str, secret: str, timeout_s: float = 1500.0) -> None:
        self.url = url.rstrip("/")
        self.secret = secret
        self.timeout_s = timeout_s

    @classmethod
    def from_env(cls) -> "AgentClient":
        url, secret = os.environ.get(URL_ENV, ""), os.environ.get(SECRET_ENV, "")
        if not url or not secret:
            raise ApplicationError(
                f"agent mode needs {URL_ENV} and {SECRET_ENV} on the worker",
                type=AGENT_FAILED,
                non_retryable=True,
            )
        return cls(url, secret)

    def generate(self, job_id: str, mode: str, files: Mapping[str, str]) -> AgentResult:
        body = json.dumps({"job_id": job_id, "mode": mode, "files": dict(files)}).encode()
        request = urllib.request.Request(  # noqa: S310 - the internal sidecar URL, set by the operator
            f"{self.url}/v1/generate",
            data=body,
            headers={"Content-Type": "application/json", "X-Agent-Token": self.secret},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:  # noqa: S310
                answer = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise _failed(f"HTTP {exc.code}", retryable=exc.code >= 500) from exc
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            raise _failed(type(exc).__name__, retryable=True) from exc
        if answer.get("status") != "ok":
            raise _failed(str(answer.get("reason", "no reason given")), retryable=True)
        return AgentResult(
            files=dict(answer.get("files", {})),
            state_queries=dict(answer.get("state_queries") or {}),
            notes=str(answer.get("notes", "")),
            cli=dict(answer.get("cli") or {}),
        )


def contract_files(params: Mapping[str, Any]) -> dict[str, str]:
    """The Sub-Skill's contract and the workflow schema, as the files the agent reads."""
    keep = (
        "skill_id",
        "action_tool",
        "action_step",
        "fixed_check_tool",
        "acceptance_check",
        "inputs",
        "outputs",
        "parameters",
        "fresh_state",
        "gate_outputs",
    )
    manifest: dict[str, Any] = {k: params[k] for k in keep if k in params}
    manifest["handoff"] = {
        "table": params.get("handoff_table"),
        "required_fields": list(params.get("required_fields", [])),
    }
    manifest["gates_text"] = str(params.get(GATES_PARAM) or "")
    manifest["scope_rule"] = SCOPE_RULE
    files = {"manifest.json": json.dumps(manifest, indent=2, ensure_ascii=False)}
    files["schema.sql"] = str(params.get(SCHEMA_PARAM) or "")
    return {**files, **pack_files()}


def pack_files() -> dict[str, str]:
    """The build-agent pack (rules + platform doc excerpts) as `pack/...`, when AGENT_PACK names its
    folder; off when unset. Only regular `.md` files inside the folder are sent: a symlink is
    skipped, so the pack cannot pull in a file from outside it."""
    root = os.environ.get(PACK_ENV, "")
    if not root:
        return {}
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"{PACK_ENV} is not a directory: {root}")
    real = base.resolve()
    return {
        f"pack/{p.relative_to(base).as_posix()}": p.read_text(encoding="utf-8")
        for p in sorted(base.rglob("*.md"))
        if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(real)
    }


def _markdown(value: Any, depth: int = 2) -> str:
    """A readable rendering of the structured SOW (headings from keys, lists as bullets)."""
    if isinstance(value, Mapping):
        parts = []
        for key, item in value.items():
            title = str(key).replace("_", " ")
            if isinstance(item, Mapping | list):
                parts.append(f"{'#' * min(depth, 6)} {title}\n\n{_markdown(item, depth + 1)}")
            else:
                parts.append(f"- **{title}:** {item}")
        return "\n\n".join(parts)
    if isinstance(value, list):
        return "\n".join(
            (
                f"- {_markdown(item, depth + 1)}"
                if not isinstance(item, Mapping | list)
                else _markdown(item, depth + 1)
            )
            for item in value
        )
    return str(value)


def approved_sow_text(session: Session, ctx: TenantContext, inp: BuildStageInput) -> str:
    """The Workflow's approved SOW as text. The agent builds from it and the reviewer checks against
    it, so a build without it stops here with a clear, non-retryable reason instead of running on a
    placeholder: the Workflow is gone, or its SOW is no longer the approved one (a newer version was
    approved since). Any other error (a database failure) is not caught: Temporal retries it."""
    workflow = WorkflowRepository(session, ctx).get(inp.workflow_id)
    if workflow is None:
        raise ApplicationError(
            "the Workflow was not found, so there is no approved SOW to build from",
            type=SOW_UNAVAILABLE,
            non_retryable=True,
        )
    try:
        return _markdown(require_approved_sow(session, ctx, workflow).structured)
    except ApiError as exc:
        raise ApplicationError(
            f"the Workflow's SOW is not the approved one ({exc.code}); the agent does not build "
            "without it",
            type=SOW_UNAVAILABLE,
            non_retryable=True,
        ) from exc


class AgentContext:
    """Loads the approved SOW and the project's parsed documents for the agent (tenant-scoped)."""

    def __init__(self, sessions: sessionmaker[Session], storage: StorageBackend | None) -> None:
        self.sessions = sessions
        self.storage = storage

    def _load(self, inp: BuildStageInput) -> dict[str, str]:
        ctx = TenantContext(inp.tenant_id, inp.project_id)
        with self.sessions() as session:
            files: dict[str, str] = {
                "sow.md": "# Approved statement of work\n\n" + approved_sow_text(session, ctx, inp)
            }
            if self.storage is None:
                return files
            documents = DocumentRepository(session, ctx).listing(include_deleted=False)
            versions = DocumentVersionRepository(session, ctx).of_documents(
                [d.id for d in documents]
            )
            for document in documents:
                version = versions.get(document.id)
                derived = derivatives_of(version) if version is not None else {}
                md = derived.get(DOC_MD)
                if md is None:
                    continue
                text = self.storage.get(md.storage_key).decode("utf-8", "replace")
                name = _NAME.sub("_", str(document.title)) or str(document.id)
                files[f"docs/{name}.md"] = text
        return files

    async def files(self, inp: BuildStageInput) -> dict[str, str]:
        return await asyncio.to_thread(self._load, inp)

    def _sow(self, inp: BuildStageInput) -> str:
        ctx = TenantContext(inp.tenant_id, inp.project_id)
        with self.sessions() as session:
            return approved_sow_text(session, ctx, inp)

    async def documents_text(self, inp: BuildStageInput) -> str:
        """The parsed documents the coder reads, joined under their file names (reviewer block)."""
        files = await asyncio.to_thread(self._load, inp)
        return "\n\n".join(
            f"## {name}\n{text}" for name, text in sorted(files.items()) if name.startswith("docs/")
        )

    async def sow_text(self, inp: BuildStageInput) -> str:
        """The approved SOW as text (the reviewer's `approved_sow` block), or empty."""
        return await asyncio.to_thread(self._sow, inp)


def package_findings(
    files: Mapping[str, str],
    state_queries: Mapping[str, str],
    params: Mapping[str, Any],
) -> list[BodyFinding]:
    """The pre-check for an agent package: names, syntax, BAM's builtin/syntax allowlist, entry
    points.

    The AST gate and the static gate run the full rules afterwards on the assembled bundle; this is
    the fast fail that sends an obviously wrong package back to the corrector.
    """
    out: list[BodyFinding] = []
    for name, text in sorted(files.items()):
        field_name = f"file:{name}"
        if not PKG_FILE.fullmatch(name):
            out.append(
                BodyFinding(BodyFindingCode.BODY_SYNTAX, field_name, "not a package module name")
            )
            continue
        try:
            tree = ast.parse(text, filename=name)
        except SyntaxError as exc:
            out.append(
                BodyFinding(
                    BodyFindingCode.BODY_SYNTAX,
                    field_name,
                    f"does not parse: {exc.msg}",
                    exc.lineno,
                )
            )
            continue
        for code, node, message in body_rules.check(tree):
            if any(a in message for a in ADVISORY):
                continue
            out.append(
                BodyFinding(BodyFindingCode(code), field_name, message, getattr(node, "lineno", 1))
            )
    for entry in (ACTION_ENTRY, CHECK_ENTRY):
        source = files.get(f"{entry}.py")
        defines = False
        if source:
            try:
                defines = any(
                    isinstance(n, ast.FunctionDef) and n.name == "run"
                    for n in ast.parse(source).body
                )
            except SyntaxError:
                defines = True  # already reported as a syntax finding
        if not defines:
            out.append(
                BodyFinding(
                    BodyFindingCode.PACKAGE_ENTRY_MISSING,
                    f"file:{entry}.py",
                    "run(...) is not defined",
                )
            )
    out.extend(
        _check_state_queries(
            state_queries,
            params.get("fresh_state", []),
            params.get("tables") or schema_tables(params.get(SCHEMA_PARAM)) or None,
            hint=bool(params.get(SCHEMA_PARAM)),
            schema_sql=str(params.get(SCHEMA_PARAM) or ""),
        )
    )
    return out


@dataclass(frozen=True)
class AgentBodies:
    """What `generate_bodies` stores in agent mode: the `bodies` JSON and its pre-check findings."""

    bodies: dict[str, Any]
    findings: list[BodyFinding]
    notes: str
    trace_id: str


class AgentRunner:
    """Build one attempt's code with the sidecar. `generate` for a first pass, `correct` after."""

    def __init__(self, client: AgentClient | None, context: AgentContext) -> None:
        self._client = client
        self.context = context

    @property
    def client(self) -> AgentClient:
        return self._client or AgentClient.from_env()

    async def bodies(
        self,
        inp: BuildStageInput,
        params: Mapping[str, Any],
        *,
        mode: str = "generate",
        previous: Mapping[str, str] | None = None,
        findings: list[dict[str, Any]] | None = None,
    ) -> AgentBodies:
        files = {**contract_files(params), **await self.context.files(inp)}
        if mode == "correct":
            for name, text in (previous or {}).items():
                files[f"previous/{name}"] = text
            files["findings.json"] = json.dumps(findings or [], indent=2, default=str)
        stage = f"{inp.sub_skill_id}-b{inp.build_no}-c{inp.cycle}-a{inp.attempt}"
        job_id = f"{stage}-{mode}-{uuid.uuid4().hex[:6]}"
        result = await asyncio.to_thread(self.client.generate, job_id, mode, files)
        try:
            glue = glue_bodies(params, result.state_queries)
        except ValueError as exc:  # state_queries do not match the declared fresh-state names
            glue = glue_bodies(params, {n: "" for n in params.get("fresh_state", [])})
            bad = [BodyFinding(BodyFindingCode.STATE_QUERY_INVALID, "state_queries", str(exc))]
        else:
            bad = []
        found = [*bad, *package_findings(result.files, result.state_queries, params)]
        bodies: dict[str, Any] = {**glue, PACKAGE_FILES_FIELD: dict(result.files)}
        # code_attempts.trace_id is varchar(64): a hash of the job id, never the (longer) id itself.
        trace_id = "agent:" + hashlib.sha256(job_id.encode()).hexdigest()[:32]
        return AgentBodies(bodies, found, result.notes, trace_id)
