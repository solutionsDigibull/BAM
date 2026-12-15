#!/usr/bin/env python3
"""sbam-llm-mock: deterministic OpenAI-compatible upstream behind Bifrost (E1.15, TD §5.4, stdlib only).

CI and local runs use it instead of OpenRouter (`LLM_PROVIDER=mock`). Bifrost routes an alias such as
`sbam-sow` to the model `sbam-sow-primary` (or `sbam-sow-fallback`), so the alias is the model id minus that
suffix. A reply is looked up by alias + `metadata.prompt_id` (default `default`) + sha256 of the messages in
fixtures `<LLM_MOCK_FIXTURES>/<alias>/*.json`. There is no pass-through and no guessing: an unseen input is
a `MOCK_FIXTURE_MISSING` error that names the hash to record. The same input always gives the same bytes.

Scenarios, set with `PUT /__mock/scenario {"alias": "sbam-sow" | "*", "scenario": ...}` or per call with
`metadata.mock_scenario`:
    ok              the fixture (default)
    schema_invalid  the fixture's `invalid_response`, else truncated JSON that no schema accepts. Every answer is
                    invalid; `schema_invalid:2` is invalid for the first two calls of a prompt and valid after
                    that (the re-ask loop's "invalid, invalid, valid"). A re-ask appends an assistant and a user
                    turn, so the mock counts assistant turns and finds the fixture by the original prompt.
    timeout         sleep LLM_MOCK_TIMEOUT_S (default 65, longer than Bifrost's 30 s), then 504
    5xx             503 from the primary model only, so Bifrost falls back to the fallback model
    5xx_all         503 from both models

Cognee's aliases (E5.7, #259) are marked in `aliases.json` and need no recorded fixtures:
    "mock": "generated"   (`sbam-knowledge`) an unseen input is answered with JSON built from the JSON
                          schema the caller sends (`response_format`, or the ```json block LiteLLM puts in
                          the system prompt). A knowledge-graph schema (`nodes` + `edges`) gets the input's
                          entity-like words as nodes, linked in order. No schema: a short plain answer.
    "kind": "embedding"   (`sbam-embed`) served on `/v1/embeddings` only: one unit vector per input,
                          hashed from its words, so the same text always gives the same vector and texts
                          that share words are close. Size: `dimensions` in the request, else
                          LLM_MOCK_EMBEDDING_DIMENSIONS (default 1536).
    "mock": "rubric"      (`sbam-rubric`, #638) Promptfoo's `llm-rubric` grader asks for
                          `{"pass", "score", "reason"}`: an unseen input passes, unless the request holds
                          the marker `MOCK_RUBRIC_FAIL`, which makes the same request fail. Deterministic.
    "mock": "ocr"         (`sbam-ocr`, E4.8) an unseen input is answered with a page of text for the
                          page the request names (`<data name="page_number">N</data>`): the mock cannot
                          read an image, so the text is always `Mock OCR text of page N.`, and a
                          request with no image part is answered as an unreadable page.
    "mock": "sow"         (`sbam-sow`, #135) an unseen input is answered with a SowDocument built from the
                          prompt: every section cites the `[chunk <ref> doc=<uuid> ...]` headers the prompt
                          actually holds (in order, round robin), so the SOW passes `check_citations`. A
                          prompt with no chunk has nothing to cite: its sections cite nothing, which the
                          schema refuses (the caller's re-ask then fails it cleanly). Recorded fixtures win.
    "mock": "isatvon"     (`sbam-isatvon`, #914) an unseen input of the two ISATVON prompts is answered from the
                          prompt: `isatvon-macros` gets one Macro Skill per SOW module, `isatvon-sub-skills` one
                          valid ISATVON 1.4 Sub-Skill per feature (every field derived from the feature; no
                          loop counter in `fresh_state_parameters`). Any other prompt_id on this alias still
                          needs a fixture (`MOCK_FIXTURE_MISSING`), and recorded fixtures win.
    "mock": "codegen"     (`sbam-codegen`, #914) an unseen input of `codegen-bodies`, `schema-ddl` and `ui-copy` is
                          answered from the Sub-Skill data in the prompt: bodies that return what the loop's gates
                          compare with and append the handoff row (no deny-listed import, loop or call), a
                          `CREATE TABLE` per requested table, plain UI text from the Sub-Skills' own
                          instructions. Any other prompt_id on this alias needs a fixture.
    "mock": "testgen"     (`sbam-testgen`, #914) an unseen `testgen` prompt is answered with three cases built from
                          the input schema in it: every input filled (PASS_FIRST), an empty text input
                          (ESCALATION) and a long text (EDGE), to match the bodies of the `codegen` mode. A
                          schema with no text input cannot escalate and needs a fixture.
    "mock": "corrector"   (`sbam-corrector`, #914) an unseen `correct-code` prompt is answered with the bodies the
                          `codegen` mode writes for the Sub-Skill in its `isatvon` block (no ISATVON patch).
    "mock": "reviewer"    (`sbam-reviewer`, #914) an unseen `review-diff` prompt passes with no finding.
    "mock": "relevance"   (`sbam-relevance`, #914) an unseen `score-relevance` prompt is scored by the share of
                          the goal's words the document holds (HIGH, MEDIUM or LOW within its band).
    "mock": "verify"      (`sbam-verify`, #1487) an unseen `verify-knowledge` prompt gets up to five pairs, one per
                          entity block (`Type: Name` and its first relation), then one per passage.
    "mock": "repo-scout"  (`sbam-repo-scout`, #914) an unseen `repo-scout` prompt scores each candidate by the
                          share of its own words (four letters or more) found in the goal and the Sub-Skill.
The scenarios apply to all of them.
"""

import builtins
import hashlib
import itertools
import json
import keyword
import math
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SCENARIOS = ("ok", "schema_invalid", "timeout", "5xx", "5xx_all")
ALLOWED_ENVS = ("development", "test", "ci")  # an allowlist: any other spelling counts as deployed
DEFAULT_PROMPT_ID = "default"
PORT = 8091
HOST = "0.0.0.0"  # noqa: S104 - container port, internal network only
INVALID_BODY = '{"mock":"schema_invalid"'  # truncated JSON, never schema-valid
CREATED = 1_700_000_000  # fixed so replies are byte-identical
EMBEDDING_DIMENSIONS = int(os.environ.get("LLM_MOCK_EMBEDDING_DIMENSIONS", "1536"))
MAX_ENTITIES = 8
SCHEMA_BLOCK = re.compile(r"```json\s*\n(.*?)\n\s*```", re.DOTALL)
ENTITY = re.compile(r"\b[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*\b")
WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
PLAIN_ANSWER = "test"  # Cognee's LLM connection test asks for exactly this


def check_env(env: str, provider: str) -> None:
    """Refuse to run the mock anywhere but a dev environment (E1.15-T09, A-27)."""
    if provider.lower() == "mock" and env.strip().lower() not in ALLOWED_ENVS:
        raise SystemExit(f"LLM_PROVIDER=mock is forbidden when ENV={env}")


UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
# WG-44 (#932): the one place a document id enters a prompt is the header of a rendered chunk or entity,
# `[chunk <ref> doc=<uuid> <where>]` (sow/context.py). The same documents uploaded twice get new ids, so the key
# hashes those headers with the ids replaced. Strict on purpose: only the `doc=` value (and a ref that is itself
# a uuid) inside such a header; a uuid anywhere else in a prompt still changes the hash.
DOC_HEADER = re.compile(
    rf"(\[(?:chunk|entity) )(?:{UUID}|[A-Za-z0-9_.:-]+)( doc=){UUID}(?=[ \]])"
)


def normalise_ids(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        ref = m.group(0)[len(m.group(1)) :].split(" doc=", 1)[0]
        keep = "<REF_UUID>" if re.fullmatch(UUID, ref) else ref
        return f"{m.group(1)}{keep}{m.group(2)}<DOC_UUID>"

    return DOC_HEADER.sub(repl, text)


def input_hash(messages: Any) -> str:
    canonical = json.dumps(
        messages, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(normalise_ids(canonical).encode()).hexdigest()


def load_fixtures(root: Path) -> dict[tuple[str, str, str], dict[str, Any]]:
    fixtures: dict[tuple[str, str, str], dict[str, Any]] = {}
    for path in sorted(root.glob("*/*.json")):
        data = json.loads(path.read_text())
        key = (path.parent.name, data["prompt_id"], data["input_hash"])
        if key in fixtures:
            raise ValueError(f"duplicate fixture for {key}: {path}")
        fixtures[key] = data
    return fixtures


def alias_of(model: str, aliases: set[str]) -> tuple[str, str] | None:
    """`sbam-sow-primary` -> (`sbam-sow`, `primary`); None for any other model id."""
    for role in ("primary", "fallback"):
        suffix = f"-{role}"
        if model.endswith(suffix) and model[: -len(suffix)] in aliases:
            return model[: -len(suffix)], role
    return None


def parse_scenario(scenario: str) -> tuple[str, int | None] | None:
    """`ok` -> ("ok", None); `schema_invalid:2` -> ("schema_invalid", 2); anything unknown -> None."""
    name, _, count = scenario.partition(":")
    if name not in SCENARIOS:
        return None
    if not count:
        return name, None
    if name != "schema_invalid" or not count.isdigit():
        return None
    return name, int(count)


def reasks_in(messages: list[Any]) -> int:
    """Re-asks already made: each one appends an assistant turn and a user turn to a single-shot prompt."""
    return sum(
        1 for m in messages if isinstance(m, dict) and m.get("role") == "assistant"
    )


def original_prompt(messages: list[Any]) -> list[Any]:
    """The prompt before any re-ask, so a re-ask is served by the same fixture as the first call."""
    return messages[: max(len(messages) - 2 * reasks_in(messages), 1)]


def error(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"error": {"message": message, "type": "mock_error", "code": code}}


class Mock:
    def __init__(
        self,
        fixtures: dict[tuple[str, str, str], dict[str, Any]],
        aliases: set[str],
        generated: frozenset[str] = frozenset(),
        embedding: frozenset[str] = frozenset(),
        ocr: frozenset[str] = frozenset(),
        rubric: frozenset[str] = frozenset(),
        sow: frozenset[str] = frozenset(),
        derived: dict[str, str] | None = None,
    ):
        self.fixtures = fixtures
        self.aliases = aliases
        self.generated = generated  # unseen inputs are answered from the request's schema
        self.embedding = embedding  # served on /v1/embeddings only
        self.ocr = ocr  # unseen inputs get a page of mock text for the page asked for
        self.rubric = rubric  # unseen inputs get Promptfoo's grading JSON
        self.sow = sow  # unseen inputs get a SowDocument citing the prompt's chunks
        # alias -> mode (`DERIVED`): an unseen prompt of the mode's prompt ids is answered from the data in it
        self.derived = dict(derived or {})
        self.scenarios: dict[str, str] = {}
        self.calls: list[dict[str, str]] = []
        self.timeout_s = float(os.environ.get("LLM_MOCK_TIMEOUT_S", "65"))
        self._lock = threading.Lock()

    def derives(self, alias: str, prompt_id: str) -> bool:
        """True when an unseen prompt of this alias and prompt id is answered from the data in it."""
        mode = self.derived.get(alias)
        return mode is not None and prompt_id in DERIVED[mode][0]

    def reset(self) -> None:
        with self._lock:
            self.scenarios.clear()
            self.calls.clear()

    def set_scenario(self, alias: str, scenario: str) -> None:
        if parse_scenario(scenario) is None or (
            alias != "*" and alias not in self.aliases
        ):
            raise ValueError(f"bad alias/scenario: {alias!r}/{scenario!r}")
        with self._lock:
            self.scenarios[alias] = scenario

    def chat(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        model = str(body.get("model", ""))
        found = alias_of(model, self.aliases)
        if found is None:
            return error(
                404, "MOCK_UNKNOWN_MODEL", f"model {model!r} is not an sbam alias model"
            )
        alias, role = found
        if alias in self.embedding:
            return error(
                400, "MOCK_BAD_REQUEST", f"{alias} is an embedding alias: /v1/embeddings"
            )
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return error(400, "MOCK_BAD_REQUEST", "messages must be a non-empty list")
        metadata = body.get("metadata") or {}
        if not isinstance(metadata, dict):
            return error(400, "MOCK_BAD_REQUEST", "metadata must be an object")
        prompt_id = str(metadata.get("prompt_id", DEFAULT_PROMPT_ID))
        reasks = reasks_in(messages)
        digest = input_hash(original_prompt(messages))
        with self._lock:
            scenario = str(
                metadata.get("mock_scenario")
                or self.scenarios.get(alias)
                or self.scenarios.get("*")
                or "ok"
            )
            self.calls.append(
                {
                    "alias": alias,
                    "role": role,
                    "model": model,
                    "prompt_id": prompt_id,
                    "hash": digest,
                }
            )
        parsed = parse_scenario(scenario)
        if parsed is None:
            return error(400, "MOCK_BAD_SCENARIO", f"unknown scenario {scenario!r}")
        scenario, invalid_times = parsed
        if scenario == "5xx_all" or (scenario == "5xx" and role == "primary"):
            return error(503, "MOCK_UPSTREAM_DOWN", f"mock {scenario} for {model}")
        if scenario == "timeout":
            time.sleep(self.timeout_s)
            return error(504, "MOCK_TIMEOUT", f"mock timeout for {model}")
        fixture = self.fixtures.get((alias, prompt_id, digest))
        if (
            fixture is None
            and alias not in self.generated
            and alias not in self.ocr
            and alias not in self.rubric
            and alias not in self.sow
            and not self.derives(alias, prompt_id)
        ):
            return error(
                422,
                "MOCK_FIXTURE_MISSING",
                f"no fixture for alias={alias} prompt_id={prompt_id} input_hash={digest}",
            )
        invalid = scenario == "schema_invalid" and (
            invalid_times is None or reasks < invalid_times
        )
        if fixture is None:
            if invalid:
                content = INVALID_BODY
            elif alias in self.ocr:
                content = ocr_answer(messages)
            elif alias in self.rubric:
                content = rubric_answer(messages)
            elif alias in self.sow:
                content = sow_answer(messages)
            elif self.derives(alias, prompt_id):
                built = DERIVED[self.derived[alias]][1](prompt_id, messages)
                if built is None:  # the prompt holds no SOW data to derive an answer from
                    return error(
                        422,
                        "MOCK_FIXTURE_MISSING",
                        f"no fixture for alias={alias} prompt_id={prompt_id} input_hash={digest}",
                    )
                content = built
            else:
                content = generated_answer(body)
        else:
            content = fixture_content(fixture, invalid)
        completion = {
            "id": f"chatcmpl-mock-{digest[:16]}",
            "object": "chat.completion",
            "created": CREATED,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": len(json.dumps(messages)) // 4,
                "completion_tokens": len(content) // 4,
                "total_tokens": (len(json.dumps(messages)) + len(content)) // 4,
            },
        }
        return 200, completion

    def embeddings(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        model = str(body.get("model", ""))
        found = alias_of(model, self.aliases)
        if found is None or found[0] not in self.embedding:
            return error(
                404, "MOCK_UNKNOWN_MODEL", f"model {model!r} is not an embedding alias"
            )
        alias, role = found
        texts = body.get("input")
        if isinstance(texts, str):
            texts = [texts]
        if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
            return error(400, "MOCK_BAD_REQUEST", "input must be a string or strings")
        size = body.get("dimensions")
        size = EMBEDDING_DIMENSIONS if size is None else size
        if not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= 8192:
            return error(400, "MOCK_BAD_REQUEST", "dimensions must be 1..8192")
        with self._lock:
            scenario = str(
                self.scenarios.get(alias) or self.scenarios.get("*") or "ok"
            )
            self.calls.append(
                {"alias": alias, "role": role, "model": model, "prompt_id": "embed"}
            )
        if scenario == "5xx_all" or (scenario == "5xx" and role == "primary"):
            return error(503, "MOCK_UPSTREAM_DOWN", f"mock {scenario} for {model}")
        if scenario == "timeout":
            time.sleep(self.timeout_s)
            return error(504, "MOCK_TIMEOUT", f"mock timeout for {model}")
        data = [
            {"object": "embedding", "index": i, "embedding": embed(text, size)}
            for i, text in enumerate(texts)
        ]
        tokens = sum(len(t) for t in texts) // 4
        return 200, {
            "object": "list",
            "data": data,
            "model": model,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }


def embed(text: str, size: int) -> list[float]:
    """Feature hashing of the words: deterministic, and shared words mean close vectors."""
    vector = [0.0] * size
    for word in WORD.findall(text.lower()) or [""]:
        digest = hashlib.sha256(word.encode()).digest()
        index = int.from_bytes(digest[:4], "big") % size
        vector[index] += 1.0 if digest[4] % 2 else -1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [round(v / norm, 6) for v in vector]


PAGE_NUMBER = re.compile(r'<data name="page_number">\s*(\d+)\s*</data>')


def message_text(message: dict[str, Any]) -> str:
    """The text of a message; the images of a vision message are not text and are left out."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""


def has_image(messages: list[Any]) -> bool:
    return any(
        isinstance(part, dict) and part.get("type") == "image_url"
        for m in messages
        if isinstance(m, dict) and isinstance(m.get("content"), list)
        for part in m["content"]
    )


def ocr_answer(messages: list[Any]) -> str:
    """The answer of `sbam-ocr` for the page the request names (page 1 when it names none). A
    request that carries no image has nothing to read: the page is unreadable."""
    text = " ".join(message_text(m) for m in messages if isinstance(m, dict) and m.get("role") == "user")
    found = PAGE_NUMBER.search(text)
    page = int(found.group(1)) if found else 1
    if not has_image(messages):
        return dump({"page": page, "markdown": "", "unreadable": True})
    return dump({"page": page, "markdown": f"Mock OCR text of page {page}.", "unreadable": False})


RUBRIC_FAIL_MARKER = "MOCK_RUBRIC_FAIL"


def rubric_answer(messages: list[Any]) -> str:
    """The grading JSON Promptfoo's `llm-rubric` reads. It passes, unless the request carries the
    marker that asks the mock to fail it."""
    text = " ".join(message_text(m) for m in messages if isinstance(m, dict))
    passed = RUBRIC_FAIL_MARKER not in text
    reason = "mock grader: rubric met" if passed else "mock grader: rubric not met"
    return dump({"pass": passed, "score": 1 if passed else 0, "reason": reason})


CHUNK_HEADER = re.compile(rf"\[chunk (\S+) doc=({UUID})[ \]]")


def sow_answer(messages: list[Any]) -> str:
    """A SowDocument (TD §10.6, the nine sections in order) citing the chunks the prompt sent.
    Deterministic: the same prompt gives the same bytes. `location` is a placeholder that is always
    valid; SBAM replaces it with the chunk's real one (`finalize`)."""
    text = " ".join(
        message_text(m)
        for m in original_prompt(messages)
        if isinstance(m, dict) and m.get("role") == "user"
    )
    chunks = list(dict.fromkeys(CHUNK_HEADER.findall(text)))
    # SBAM refuses a role the documents do not name (#1300 follow-up): the mock's role is the first
    # words of the first passage it was sent, so it is always in the documents.
    first = re.search(r"\[chunk [^\]]*\]\n([^\n]*)", text)
    words = re.findall(r"[A-Za-z]{3,}", first.group(1)) if first else []
    role = " ".join(words[:2]) or "FDE"

    def cited(i: int) -> list[dict[str, Any]]:
        picked = [chunks[i % len(chunks)]] if chunks else []
        return [
            {"okf_ref_id": ref, "document_version_id": doc, "location": {"line": 1}}
            for ref, doc in picked
        ]

    return dump(
        {
            "overview": {
                "client": "Mock client",
                "objective": "Automate the process the documents describe.",
                "background": "Written by the LLM mock from the cited chunks.",
                "topic": "Mock SOW",
                "citations": cited(0),
            },
            "users_authority": {
                "roles": [{"role": role, "decision_rights": "Reviews and approves the SOW"}],
                "citations": cited(1),
            },
            "scope": {
                "in_scope": ["The process the documents describe"],
                "out_of_scope": [],
                "citations": cited(2),
            },
            "modules": [
                {
                    "id": "M-MOCK",
                    "name": "Mock module",
                    "purpose": "Runs the process the documents describe",
                    "agent_role": "Mock agent",
                    "citations": cited(3),
                }
            ],
            "features": [
                {
                    "id": "F-MOCK-1",
                    "module_id": "M-MOCK",
                    "name": "Mock feature",
                    "trigger": "A new request arrives",
                    "action": "Process the request",
                    "check": "The result is complete",
                    "bound": {"max_attempts": 3, "on_exhaustion": "Escalate to the FDE"},
                    "inputs_state": ["The request"],
                    "external_data": [],
                    "tools": {"action": ["process_request"], "check": ["check_result"]},
                    "tables": [],
                    "success_criteria": ["The request is processed"],
                    "output": "The processed request",
                    "handoff": "None",
                    "notifications": [],
                    "citations": cited(4),
                }
            ],
            "data_integrations": {"sources": [], "apis": [], "tables": [], "citations": cited(5)},
            "rules_constraints": {"rule_refs": [], "constraints": [], "citations": cited(6)},
            "deliverables_acceptance": {
                "deliverables": ["The automated process"],
                "acceptance_criteria": ["Every feature passes its check"],
                "citations": cited(7),
            },
            "assumptions_open_points": {
                "assumptions": [],
                "open_points": [],
                "citations": cited(8),
            },
        }
    )


# --- sbam-isatvon (#914): Macro Skills and Sub-Skills derived from the SOW data in the prompt -------------

ISATVON_PROMPTS = ("isatvon-macros", "isatvon-sub-skills")
DATA_BLOCK = re.compile(r'<data name="(\w+)">\n(.*?)\n</data>', re.DOTALL)
SHORT, LONG = 200, 4000  # the contract's ShortText / Text caps
# PostgreSQL words a feature's table is likely to be called (a subset of the schema step's list)
RESERVED_TABLES = frozenset(
    {"user", "order", "group", "table", "select", "check", "default", "desc", "limit", "offset", "primary", "unique", "column"}
)  # fmt: skip
OUTPUT_FIELDS = ("status", "result_summary", "check_passed")
# Names the code generator refuses for a field or a tool (Python keywords and builtins, the names the generated
# modules bind, the attributes of a Pydantic model): such a derived name gets a suffix.
CODE_NAMES = (
    frozenset(keyword.kwlist)
    | frozenset(dir(builtins))
    | frozenset(
        "state state_handoff models action_tool check_tool server mcp current annotations json fields payload "
        "args key copy dict schema schema_json construct validate parse_obj parse_raw parse_file from_orm "
        "update_forward_refs".split()
    )
)


def unreserved(name: str, suffix: str, taken: tuple[str, ...] = ()) -> str:
    """`name`, or `name_<suffix>` when the code generator refuses it or `taken` holds it."""
    if name.startswith("model_"):  # reserved by Pydantic models
        name = "mdl_" + name[len("model_") :]
    return f"{name}_{suffix}" if name in CODE_NAMES or name in taken else name


def data_blocks(messages: list[Any]) -> dict[str, str]:
    """The `<data name="x">` blocks of the first prompt's user message, unescaped (`<\\` -> `<`)."""
    text = " ".join(
        message_text(m)
        for m in original_prompt(messages)
        if isinstance(m, dict) and m.get("role") == "user"
    )
    return {name: body.replace("<\\", "<") for name, body in DATA_BLOCK.findall(text)}


def json_block(blocks: dict[str, str], name: str) -> Any:
    try:
        return json.loads(blocks[name])
    except (KeyError, ValueError):
        return None


def cut(text: Any, limit: int, fallback: str) -> str:
    cleaned = " ".join(str(text or "").split())
    return (cleaned[:limit].rstrip() or fallback) if cleaned else fallback


def sentence(text: Any, fallback: str) -> str:
    """A text without its closing full stop, so it can sit inside a sentence of ours."""
    return cut(text, 300, fallback).rstrip(". ") or fallback


def snake(text: Any, fallback: str, limit: int = 40) -> str:
    words = WORD.findall(str(text or "").lower())
    name = "_".join(words).replace("-", "_")[:limit].strip("_")
    if name and name[0].isdigit():
        name = f"f_{name}"[:limit]
    return name or fallback


def isatvon_answer(prompt_id: str, messages: list[Any]) -> str | None:
    """The answer of `sbam-isatvon` to an unseen `isatvon-macros` / `isatvon-sub-skills` prompt, or
    None when the prompt holds none of the data it needs. Deterministic: a pure function of the prompt."""
    blocks = data_blocks(messages)
    if prompt_id == "isatvon-macros":
        return macros_answer(blocks)
    return sub_skills_answer(blocks)


def macros_answer(blocks: dict[str, str]) -> str | None:
    """One Macro Skill per SOW module, in the SOW's order (only the `scope` modules after a scope change)."""
    sow = json_block(blocks, "sow")
    modules = sow.get("modules") if isinstance(sow, dict) else None
    if not isinstance(modules, list) or not modules:
        return None
    scope = {line.strip() for line in blocks.get("scope", "").splitlines() if line.strip()}
    macros = [
        {
            "name": cut(m.get("name"), SHORT, "Module"),
            "description": cut(m.get("purpose"), LONG, "Runs this part of the process"),
            "sow_refs": [str(m["id"])],
            "agent_ref": None,
        }
        for m in modules
        if isinstance(m, dict) and m.get("id") and (not scope or m["id"] in scope)
    ]
    return dump({"macros": macros}) if macros else None


def sub_skills_answer(blocks: dict[str, str]) -> str | None:
    """One valid ISATVON 1.4 Sub-Skill per feature of the Macro Skill (one Sub-Skill for all of them
    when the prompt is a `rework`, which keeps the name it gives)."""
    features = json_block(blocks, "features")
    if not isinstance(features, list):
        return None
    features = [f for f in features if isinstance(f, dict) and f.get("id")]
    if not features:
        return None
    macro = json_block(blocks, "macro")
    macro = macro if isinstance(macro, dict) else {}
    rework = json_block(blocks, "rework")
    if isinstance(rework, dict):
        skill = sub_skill(features[0], macro)
        name = cut(rework.get("skill_name"), SHORT, skill["skill_metadata"]["skill_name"])
        skill["skill_metadata"]["skill_name"] = name
        proposals = [{"sow_refs": [str(f["id"]) for f in features], "sub_skill": skill}]
    else:
        proposals = [
            {"sow_refs": [str(f["id"])], "sub_skill": sub_skill(f, macro)} for f in features
        ]
    return dump({"sub_skills": proposals})


def sub_skill(f: dict[str, Any], macro: dict[str, Any]) -> dict[str, Any]:
    """The ISATVON 1.4 Sub-Skill of one SOW feature. SBAM sets the final ids and `next`."""
    name = cut(f.get("name"), SHORT, "Skill")
    bound = f.get("bound") if isinstance(f.get("bound"), dict) else {}
    tries = bound.get("max_attempts")
    n = tries if isinstance(tries, int) and not isinstance(tries, bool) and 1 <= tries <= 10 else 3
    exhausted = sentence(bound.get("on_exhaustion"), "escalate to the FDE")
    trigger = sentence(f.get("trigger"), "a new request")
    action = sentence(f.get("action"), "Process the request")
    check = sentence(f.get("check"), "The result is complete")
    tools = f.get("tools") if isinstance(f.get("tools"), dict) else {}
    action_tool = snake((tools.get("action") or [None])[0], "run_action", 60)
    check_tool = snake((tools.get("check") or [None])[0], "run_check", 60)
    if action_tool == check_tool:
        check_tool = f"{check_tool}_check"[:60]
    action_tool, check_tool = (unreserved(t, "tool") for t in (action_tool, check_tool))
    inputs: list[str] = []
    for text in f.get("inputs_state") or []:
        field = unreserved(snake(text, "request_id"), "in", OUTPUT_FIELDS)
        if field not in inputs and field not in (action_tool, check_tool):
            inputs.append(field)
    inputs = inputs[:6] or ["request_id"]
    handoff = f"{snake(f.get('id'), 'skill', 50)}_handoff"
    tables: list[str] = []
    for text in f.get("tables") or []:
        table = snake(text, "records", 60)
        table = f"{table}_tbl" if table in RESERVED_TABLES else table
        if table not in tables and table != handoff:
            tables.append(table)
    tables.append(handoff)
    criteria = [sentence(c, "") for c in f.get("success_criteria") or []]
    goal = cut(next((c for c in criteria if c), ""), LONG, f"{name} completes")
    return {
        "skill_metadata": {
            "macro_category": cut(macro.get("macro_category"), SHORT, "MS01_Macro"),
            "skill_id": "MS01.1_Skill",
            "skill_name": name,
        },
        "isatvon_definition": {
            "i_instructions": {
                "statement": (
                    f"Triggered by {trigger}. Action: {action}. Check: {check}. "
                    f"Bound: Up to {n} passes, then {exhausted}."
                ),
                "trigger": trigger,
                "action": action,
                "check": check,
                "bound": f"Up to {n} passes, then {exhausted}",
                "user_role": {
                    "level": "Operations user",
                    "persona": "A person of the customer's team who runs this step",
                    "authority": "Reviews the result and decides on an escalation",
                },
                "task": {
                    "goal": goal,
                    "method": "Run the action tool, then verify with the independent check tool",
                    "steps": [action, check],
                },
                "context": {
                    "background": cut(
                        macro.get("description"), LONG, "Part of the automated process"
                    ),
                    "topic": cut(macro.get("name"), LONG, name),
                },
            },
            "s_source": {"required_inputs": inputs, "fresh_state_parameters": []},
            "a_automation": {
                "orchestration_layer": "BuLLM_DMR",
                "trigger_mode": "HTTP_POST_Payload_plus_Variables",
                "action_step": action,
                "acceptance_check": check,
                "srim_metadata": f"FastMCP_Execution_Engine with PostgreSQL state in {handoff}",
            },
            "t_tech_stack": {
                "execution_layer": "FastMCP",
                "action_tool": action_tool,
                "fixed_check_tool": check_tool,
                "libraries": [
                    {"package": "fastmcp", "version_constraint": ">=2.0"},
                    {"package": "pydantic"},
                ],
            },
            "v_variables": {
                "max_iterations": n,
                "success_gate": "check_passed == True",
                "no_op_condition": "max_iterations < 1",
                "escalation_condition": "status == 'Escalated'",
                "budget_limit": "5000ms timeout per pass",
                "tables": tables,
                "secrets": [],
            },
            "o_outcome": {
                "json_schema": {
                    "status": ["Done", "Escalated"],
                    "result_summary": "string",
                    "check_passed": "boolean",
                },
                "state_handoff_file": {
                    "table": handoff,
                    "mode": "append_only",
                    "required_fields": list(OUTPUT_FIELDS),
                    "description": "One row per pass: the status, the summary and the check result",
                },
                "success_criteria": goal,
            },
            "n_notification": {
                "ui_updates": [f"Looping [Pass 1/{n}]: {name}", f"Completed: {name}"],
                "database_updates": [f"Append one row to {handoff} for every pass"],
                "alerts": [f"Escalated: {exhausted}"],
                "next": None,
            },
        },
    }


# --- sbam-codegen (#914): bodies, DDL and UI text derived from the Sub-Skill data in the prompt -----------

CODEGEN_PROMPTS = ("codegen-bodies", "schema-ddl", "ui-copy")
GATE_PAIR = re.compile(
    r"(\w+)\s*(?:==|\bis\b)\s*(True|False|None|'[^']*'|\"[^\"]*\"|-?\d+(?:\.\d+)?)"
)
GATE_LITERALS = {"True": True, "False": False, "None": None}
MARKUP = re.compile(r"[<>`]|https?:|wss?:|//\w|\bwww\.", re.IGNORECASE)  # what the UI step refuses
SQL_TYPES = {"boolean": "boolean", "integer": "integer", "number": "numeric"}


def codegen_answer(prompt_id: str, messages: list[Any]) -> str | None:
    blocks = data_blocks(messages)
    answer = {
        "codegen-bodies": codegen_bodies_answer,
        "schema-ddl": schema_ddl_answer,
        "ui-copy": ui_copy_answer,
    }[prompt_id](blocks)
    return None if answer is None else dump(answer)


def literal(text: str) -> Any:
    if text in GATE_LITERALS:
        return GATE_LITERALS[text]
    if text[0] in "'\"":
        return text[1:-1]
    return float(text) if "." in text else int(text)


def gate_values(gates: dict[str, Any]) -> dict[str, Any]:
    """What the success gate compares each name with (`check_passed == True` -> True): returning
    these satisfies the gate. A gate with `OR` / `NOT` is not read: its names get the type's default."""
    gate = str(gates.get("success_gate") or "")
    if re.search(r"\b(?:OR|NOT)\b", gate):
        return {}
    return {name: literal(text) for name, text in GATE_PAIR.findall(gate)}


def py(value: Any) -> str:
    """`value` as source in black's spelling: a string in double quotes (JSON strings are Python's)."""
    return json.dumps(value) if isinstance(value, str) else repr(value)


def spec_value(spec: Any) -> Any:
    """A value of the ISA14 short form of an output type: the first allowed word, or the type's zero."""
    if isinstance(spec, list) and spec:
        return spec[0]
    if isinstance(spec, dict):
        spec = spec.get("type")
    return {"boolean": True, "integer": 0, "number": 0, "array": [], "object": {}}.get(
        str(spec), "ok"
    )


def codegen_bodies_answer(blocks: dict[str, str]) -> dict[str, Any] | None:
    """Bodies that return what the loop's gates ask for and append the handoff row: trivially correct,
    free of every deny-listed import, loop and call. A fresh-state name gets a query only when the
    Workflow's tables hold a column of that name (else it is left out, and the pre-check says so)."""
    manifest = json_block(blocks, "manifest")
    if not isinstance(manifest, dict):
        return None
    gates = json_block(blocks, "loop_gates")
    return bodies_for(manifest, gates if isinstance(gates, dict) else {}, blocks)


def bodies_for(
    manifest: dict[str, Any], gates: dict[str, Any], blocks: dict[str, str]
) -> dict[str, Any]:
    schema = gates.get("output_schema")
    schema = schema.get("properties", schema) if isinstance(schema, dict) else {}
    wanted = gate_values(gates)
    inputs = [str(f["name"]) for f in manifest.get("inputs") or [] if isinstance(f, dict)]
    outputs = {
        str(f["name"]): f.get("type") for f in manifest.get("outputs") or [] if isinstance(f, dict)
    }

    def value(name: str) -> str:
        """The expression a tool returns for `name`: the literal the success gate compares it with
        when every input is filled (`ok`), the opposite when one is empty, else the type's zero."""
        if name in wanted:
            expected = wanted[name]
            if expected is True:
                return "ok"
            if expected is False:
                return "not ok"
            return f"{py(expected)} if ok else None"
        return py(spec_value(schema[name] if name in schema else outputs.get(name, "boolean")))

    handoff = [str(f) for f in manifest.get("required_fields") or []]

    def field(name: str) -> str:
        if name in inputs:
            return name
        if name == "iteration_pass":
            return "1"
        return value(name) if name in outputs or name in schema or name in wanted else "None"

    # A Sub-Skill passes when every input it is given is filled, so a test with an empty input
    # ends in an escalation and one with all of them filled in a success.
    ok_line = ["ok = all(", "    str(v).strip()", "    for v in ["]
    ok_line += [f"        {i}," for i in inputs] + ["    ]", ")"]
    lines = [*ok_line, "state_handoff.append("] + [f"    {f}={field(f)}," for f in handoff] + [")"]
    # the suite requires a non-empty `state_handoff_id` (assertions.state_handoff_id, and the output schema types it)
    returned = {n: ('"handoff"' if n == "state_handoff_id" else value(n)) for n in outputs}
    lines += dict_lines(returned)
    gate_outputs = [str(n) for n in manifest.get("gate_outputs") or []]
    check = [*ok_line, *dict_lines({n: value(n) for n in gate_outputs})]
    return {
        "action_body": "\n".join(lines) + "\n",
        "check_body": "\n".join(check) + "\n",
        "state_queries": state_queries(manifest, blocks.get("workflow_tables", ""), inputs),
        "helpers": "",
    }


def dict_lines(expressions: dict[str, str]) -> list[str]:
    """`return {...}` of name -> expression, one entry per line (black keeps it so)."""
    if not expressions:
        return ["return {}"]
    return ["return {", *[f"    {json.dumps(n)}: {v}," for n, v in expressions.items()], "}"]


def state_queries(manifest: dict[str, Any], tables: str, inputs: list[str]) -> dict[str, str]:
    """`SELECT <name> FROM <table> WHERE <key> = %s` for each fresh-state name some table has a column
    for; the key is the first input that table has a column for."""
    found: dict[str, list[str]] = {}
    for line in tables.splitlines():
        head, _, rest = line.partition("(")
        cols = [c.strip().split(" ")[0] for c in rest.rstrip(")").split(",") if c.strip()]
        if head.strip() and cols:
            found[head.strip()] = cols
    queries: dict[str, str] = {}
    for name in manifest.get("fresh_state") or []:
        for table, cols in found.items():
            key = next((i for i in inputs if i in cols), None)
            if name in cols and key is not None:
                queries[str(name)] = f"SELECT {name} FROM {table} WHERE {key} = %s"
                break
    return queries


def schema_ddl_answer(blocks: dict[str, str]) -> dict[str, Any] | None:
    """`CREATE TABLE` for each requested table: the handoff tables with the columns platform code writes
    (`skill_id`, `payload`) and one nullable column per required field, the others with the Sub-Skill's
    inputs and fresh state as text columns."""
    tables = json_block(blocks, "tables")
    handoff = json_block(blocks, "handoff")
    sub = json_block(blocks, "sub_skill")
    if not isinstance(tables, list) or not tables or not all(isinstance(t, str) for t in tables):
        return None
    definition = sub.get("isatvon_definition", {}) if isinstance(sub, dict) else {}
    source = definition.get("s_source", {})
    shape = definition.get("o_outcome", {}).get("json_schema", {})
    shape = shape.get("properties", shape) if isinstance(shape, dict) else {}
    handoff = handoff if isinstance(handoff, dict) else {}
    own = [*source.get("required_inputs", []), *source.get("fresh_state_parameters", [])]
    statements = []
    for table in sorted(tables):
        columns = ["id bigserial PRIMARY KEY", "created_at timestamptz NOT NULL DEFAULT now()"]
        if table in handoff:
            columns += [
                "skill_id text NOT NULL DEFAULT ''",
                "payload jsonb NOT NULL DEFAULT '{}'::jsonb",
            ]
            names = [str(f) for f in handoff[table]]
        else:
            names = [str(f) for f in own]
        seen = {"id", "created_at", "skill_id", "payload"}
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            kind = shape.get(name)
            kind = kind.get("type") if isinstance(kind, dict) else kind
            columns.append(f"{name} {SQL_TYPES.get(str(kind), 'text')}")
        statements.append(f"CREATE TABLE {table} (\n  " + ",\n  ".join(columns) + "\n)")
    return {"sql": ";\n".join(statements) + ";"}


def plain(text: Any, limit: int) -> str:
    """Text for a screen: no markup, no address, within `limit`."""
    return cut(MARKUP.sub(" ", str(text or "")), limit, "")


def ui_copy_answer(blocks: dict[str, str]) -> dict[str, Any] | None:
    """A summary for every Sub-Skill from its own `instructions`, a review note for every skill. Only ids
    the workflow holds; a Sub-Skill whose text would be empty is left out (the platform falls back)."""
    spec = json_block(blocks, "workflow")
    skills = spec.get("skills") if isinstance(spec, dict) else None
    if not isinstance(skills, list) or not skills:
        return None
    subs: dict[str, Any] = {}
    notes: dict[str, str] = {}
    for skill in skills:
        if not isinstance(skill, dict) or not skill.get("id"):
            continue
        notes[str(skill["id"])] = "Check the results of this skill before you approve the review."
        for sub in skill.get("sub_skills") or []:
            if isinstance(sub, dict) and sub.get("skill_id"):
                text = plain(sub.get("instructions") or sub.get("name"), 300)
                if text:
                    subs[str(sub["skill_id"])] = {"summary": text, "field_help": {}}
    return {"sub_skills": subs, "review_notes": notes}


# --- sbam-testgen (#914): test cases derived from the Sub-Skill's input schema ----------------------------

TESTGEN_PROMPTS = ("testgen",)
SAMPLES = {"integer": 1, "number": 1.5, "boolean": True, "array": [], "object": {}}


def sample_value(name: str, spec: Any, text: str) -> Any:
    kind = spec.get("type") if isinstance(spec, dict) else None
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    return text if kind in (None, "string") else SAMPLES.get(str(kind), text)


def testgen_answer(prompt_id: str, messages: list[Any]) -> dict[str, Any] | None:
    """Three cases the generated bodies of the `codegen` mode behave to: every input filled passes on the
    first pass (PASS_FIRST), an empty text input fails every pass and escalates (ESCALATION), and a long
    text is a boundary that still passes (EDGE). No seed SQL: the Sub-Skill reads no fresh state."""
    blocks = data_blocks(messages)
    schema = json_block(blocks, "input_schema")
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict) or not props:
        return None
    required = [str(n) for n in schema.get("required") or props]
    texts = [
        n for n in required if n in props and props[n].get("type", "string") in ("string", None)
    ]
    if not texts:  # nothing an empty value can fail: no ESCALATION case can be written
        return None

    def case(name: str, kind: str, terminal: str, text: str, empty: bool = False) -> dict[str, Any]:
        values = {
            n: ("" if empty and n in texts else sample_value(n, props[n], text))
            for n in required
            if n in props
        }
        return {
            "name": name,
            "kind": kind,
            "input": values,
            "initial_state": [],
            "state_script": [],
            "expected_terminal": terminal,
            "expected_output": None,
            "assertions": [],
        }

    return {
        "cases": [
            case("Every input filled passes", "PASS_FIRST", "SUCCESS", "sample"),
            case("An empty input escalates", "ESCALATION", "ESCALATED", "sample", empty=True),
            case("A long input still passes", "EDGE", "SUCCESS", "long " * 40),
        ]
    }


def testgen_answer_text(prompt_id: str, messages: list[Any]) -> str | None:
    answer = testgen_answer(prompt_id, messages)
    return None if answer is None else dump(answer)


# --- sbam-corrector, sbam-reviewer, sbam-relevance, sbam-repo-scout (#914) --------------------------------------------------

GATE_WORDS = frozenset({"AND", "OR", "NOT", "True", "False", "None", "is"})
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def gate_names(text: Any) -> set[str]:
    """The names of a gate expression (its quoted strings and its words of the grammar left out)."""
    return {n for n in re.findall(r"[A-Za-z_]\w*", QUOTED.sub(" ", str(text or ""))) if n not in GATE_WORDS}


def manifest_of(sub: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The manifest fields and the loop's gates the codegen mode reads, from a stored Sub-Skill."""
    definition = sub.get("isatvon_definition")
    if not isinstance(definition, dict):
        return None
    source, variables, outcome = (definition.get(k) or {} for k in ("s_source", "v_variables", "o_outcome"))
    shape = outcome.get("json_schema")
    if not isinstance(shape, dict) or not source.get("required_inputs"):
        return None
    shape = shape.get("properties", shape)
    fresh = [str(n) for n in source.get("fresh_state_parameters") or []]
    known = {*map(str, source["required_inputs"]), "max_iterations", *fresh}
    known |= {str(p.get("name")) for p in variables.get("parameters") or [] if isinstance(p, dict)}
    used = gate_names(variables.get("success_gate")) | gate_names(variables.get("escalation_condition"))
    handoff = outcome.get("state_handoff_file") or {}
    manifest = {
        "inputs": [{"name": str(n)} for n in source["required_inputs"]],
        "outputs": [{"name": str(n), "type": shape[n]} for n in sorted(shape)]
        + [{"name": "state_handoff_id", "type": "string"}],
        "gate_outputs": sorted(used - known),
        "required_fields": handoff.get("required_fields") or [],
        "fresh_state": fresh,
    }
    gates = {"success_gate": variables.get("success_gate"), "output_schema": shape}
    return manifest, gates


def corrector_answer(prompt_id: str, messages: list[Any]) -> str | None:
    """The correction: the bodies the `codegen` mode writes for the Sub-Skill, and no ISATVON patch."""
    blocks = data_blocks(messages)
    sub = json_block(blocks, "isatvon")
    built = manifest_of(sub) if isinstance(sub, dict) else None
    if built is None:
        return None
    manifest, gates = built
    return dump(
        {
            "isatvon_patch": None,
            "bodies": bodies_for(manifest, gates, blocks),
            "rationale": "Wrote both bodies again from the gates, inputs and handoff fields of the Sub-Skill.",
        }
    )


def reviewer_answer(prompt_id: str, messages: list[Any]) -> str | None:
    """A pass: the mock reads no code, so it finds nothing to report. The spec must be in the prompt."""
    if not isinstance(json_block(data_blocks(messages), "spec"), dict):
        return None
    return dump({"verdict": "PASS", "findings": []})


def relevance_answer(prompt_id: str, messages: list[Any]) -> str | None:
    """Relevance by the share of the goal's words (four letters or more) the document holds."""
    blocks = data_blocks(messages)
    if "goal" not in blocks or "document" not in blocks:
        return None
    words = {w for w in WORD.findall(blocks["goal"].lower()) if len(w) >= 4}
    held = {w for w in WORD.findall(blocks["document"].lower()) if len(w) >= 4}
    if not blocks["document"].strip():
        return dump({"level": "LOW", "score": 0, "reason": "The document has no text."})
    shared = len(words & held)
    share = shared / len(words) if words else 0.0
    if share >= 0.5:
        level, score = "HIGH", 67 + int(33 * min(share, 1.0))
    elif share >= 0.2:
        level, score = "MEDIUM", 34 + int(32 * share)
    else:
        level, score = "LOW", int(33 * share)
    reason = f"The document holds {shared} of the {len(words)} key words of the goal."
    return dump({"level": level, "score": score, "reason": reason})


def verify_answer(prompt_id: str, messages: list[Any]) -> str | None:
    """Five Verify pairs (#1487) from the prompt's own material: one per entity block (`Type: Name`
    and its first relation), then one per passage, so every answer is grounded in what was sent."""
    blocks = data_blocks(messages)
    if "entities" not in blocks or "passages" not in blocks:
        return None
    pairs: list[dict[str, str]] = []
    for block in re.split(r"\n(?=\S)", blocks["entities"].strip()):
        lines = [x.strip() for x in block.splitlines() if x.strip()]
        if not lines or ": " not in lines[0]:
            continue
        kind, name = lines[0].split(": ", 1)
        answer = f"{name} is a {kind} in the project material."
        if len(lines) > 1:
            answer += f" It is linked: {name} {lines[1]}."
        pairs.append({"question": f"What is {name}?"[:300], "answer": answer[:1500]})
        if len(pairs) == 5:
            break
    for passage in (p.strip() for p in blocks["passages"].split("---")):
        if len(pairs) == 5:
            break
        if passage:
            question = f"What does the material say in passage {len(pairs) + 1}?"
            pairs.append({"question": question, "answer": " ".join(passage.split())[:200]})
    if not pairs:
        pairs.append({"question": "What does the material cover?", "answer": "The material holds no entities or text."})
    return dump({"pairs": pairs})


def repo_scout_answer(prompt_id: str, messages: list[Any]) -> str | None:
    """One score per candidate in the prompt: the share of the candidate's own words (four letters or
    more: notes, url, agent name) that the goal and the Sub-Skill also hold. Advice only, like the model's."""
    blocks = data_blocks(messages)
    candidates = json_block(blocks, "candidates")
    if not isinstance(candidates, list):
        return None
    asked = (blocks.get("goal", "") + " " + blocks.get("sub_skill", "")).lower()
    wanted = {w for w in WORD.findall(asked) if len(w) >= 4}
    scores: list[dict[str, Any]] = []
    for c in candidates:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str):
            return None
        text = " ".join(str(c.get(k) or "") for k in ("notes", "url", "agent_name")).lower()
        own = {w for w in WORD.findall(text) if len(w) >= 4}
        shared = len(own & wanted)
        score = round(min(1.0, shared / len(own)), 2) if own else 0.0
        reason = f"Shares {shared} of its {len(own)} key words with the goal and the Sub-Skill."
        scores.append({"candidate_id": c["id"], "score": score, "reasons": [reason]})
    return dump({"scores": scores})


# mode -> (the prompt ids it answers, the function that answers an unseen prompt: text, or None)
DERIVED: dict[str, tuple[tuple[str, ...], Any]] = {
    "isatvon": (ISATVON_PROMPTS, isatvon_answer),
    "codegen": (CODEGEN_PROMPTS, codegen_answer),
    "testgen": (TESTGEN_PROMPTS, testgen_answer_text),
    "corrector": (("correct-code",), corrector_answer),
    "reviewer": (("review-diff",), reviewer_answer),
    "relevance": (("score-relevance",), relevance_answer),
    "verify": (("verify-knowledge",), verify_answer),
    "repo-scout": (("repo-scout",), repo_scout_answer),
}


def generated_answer(body: dict[str, Any]) -> str:
    """A schema-valid answer for an unseen input (Cognee's `sbam-knowledge`)."""
    messages = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    schema = request_schema(body, messages)
    if schema is None:
        return PLAIN_ANSWER
    text = " ".join(
        str(m.get("content", "")) for m in messages if m.get("role") == "user"
    )
    return dump(instance(schema, schema, entities(text)))


def request_schema(body: dict[str, Any], messages: list[Any]) -> dict[str, Any] | None:
    fmt = body.get("response_format") or {}
    if isinstance(fmt, dict) and isinstance(fmt.get("json_schema"), dict):
        schema = fmt["json_schema"].get("schema")
        if isinstance(schema, dict):
            return schema
    for message in messages:
        for block in SCHEMA_BLOCK.findall(str(message.get("content", ""))):
            try:
                parsed = json.loads(block)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return None


def entities(text: str) -> list[str]:
    """Up to MAX_ENTITIES distinct capitalised words or codes (`Mouser`, `ZEBRA-7731`)."""
    found = list(dict.fromkeys(ENTITY.findall(text)))
    return found[:MAX_ENTITIES] or ["Document"]


def instance(schema: Any, root: dict[str, Any], names: list[str], depth: int = 0) -> Any:
    """A minimal value valid for `schema`; a `nodes` + `edges` object becomes a graph."""
    if not isinstance(schema, dict) or depth > 8:
        return None
    if "$ref" in schema:
        return instance(resolve(schema, root), root, names, depth + 1)
    for key in ("anyOf", "oneOf", "allOf"):
        options = [o for o in schema.get(key) or [] if o.get("type") != "null"]
        if options:
            return instance(options[0], root, names, depth + 1)
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    props = schema.get("properties") or {}
    if kind == "object" or props:
        if {"nodes", "edges"} <= set(props):
            return graph(props, root, names, depth)
        return {
            name: instance(props[name], root, names, depth + 1)
            for name in schema.get("required", list(props))
            if name in props
        }
    if kind == "array":
        items = [instance(schema.get("items", {}), root, names, depth + 1)]
        return items * max(1, int(schema.get("minItems", 1)))
    if kind == "integer":
        return int(schema.get("minimum", 0))
    if kind == "number":
        return float(schema.get("minimum", 0))
    if kind == "boolean":
        return False
    if kind == "null":
        return None
    return "mock " + names[0]


def graph(
    props: dict[str, Any], root: dict[str, Any], names: list[str], depth: int
) -> dict[str, Any]:
    """Cognee's KnowledgeGraph: one node per entity, edges linking them in order."""
    node_schema = resolve(resolve(props["nodes"], root).get("items", {}), root)
    edge_schema = resolve(resolve(props["edges"], root).get("items", {}), root)
    nodes = [_fill(node_schema, root, names, depth, name, None) for name in names]
    pairs = itertools.pairwise(names)
    edges = [_fill(edge_schema, root, names, depth, a, b) for a, b in pairs]
    return {"nodes": nodes, "edges": edges}


def resolve(schema: Any, root: dict[str, Any]) -> dict[str, Any]:
    """Follow a local `$ref` (`#/$defs/Node`); anything else is returned as is."""
    ref = schema.get("$ref", "") if isinstance(schema, dict) else ""
    if not ref.startswith("#/"):
        return schema if isinstance(schema, dict) else {}
    target: Any = root
    for part in ref[2:].split("/"):
        target = target.get(part, {}) if isinstance(target, dict) else {}
    return target if isinstance(target, dict) else {}


def _fill(
    schema: dict[str, Any],
    root: dict[str, Any],
    names: list[str],
    depth: int,
    name: str,
    target: str | None,
) -> dict[str, Any]:
    """A node (`target` None) or an edge from `name` to `target`, field by field."""
    props = schema.get("properties") or {}
    out: dict[str, Any] = {}
    for field in schema.get("required", list(props)):
        lower = field.lower()
        if target is not None and "source" in lower:
            out[field] = name
        elif target is not None and "target" in lower:
            out[field] = target
        elif target is not None and ("relation" in lower or "name" in lower):
            out[field] = "related_to"
        elif lower in ("id", "name"):
            out[field] = name
        elif lower == "type":
            out[field] = "Entity"
        elif lower == "description":
            out[field] = f"{name}, mentioned in the document"
        else:
            out[field] = instance(props.get(field, {}), root, names, depth + 1)
    return out


def fixture_content(fixture: dict[str, Any], force_invalid: bool) -> str:
    if force_invalid:
        invalid = fixture.get("invalid_response")
        return INVALID_BODY if invalid is None else dump(invalid)
    if "response_text" in fixture:
        return str(fixture["response_text"])
    return dump(fixture["response"])


def dump(value: Any) -> str:
    # No sort_keys: key order can be part of a contract (SowDocument sections), and the fixture file already
    # fixes the order, so the output stays byte-identical.
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def make_handler(mock: Mock) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "sbam-llm-mock"
        sys_version = ""

        def _send(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", 0))
            parsed = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(parsed, dict):
                raise ValueError("body must be a JSON object")
            return parsed

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, {"status": "ok"})
            elif self.path == "/v1/models":
                ids = [
                    f"{a}-{r}"
                    for a in sorted(mock.aliases)
                    for r in ("primary", "fallback")
                ]
                self._send(
                    200,
                    {
                        "object": "list",
                        "data": [{"id": i, "object": "model"} for i in ids],
                    },
                )
            elif self.path == "/v1/auth/key":
                self._send(200, {"data": {"label": "mock"}})
            elif self.path == "/__mock/state":
                self._send(200, {"scenarios": mock.scenarios, "calls": mock.calls})
            else:
                self._send(*error(404, "NOT_FOUND", "not found"))

        def do_DELETE(self) -> None:
            if self.path == "/__mock/state":
                mock.reset()
                self._send(200, {"status": "reset"})
            else:
                self._send(*error(404, "NOT_FOUND", "not found"))

        def do_PUT(self) -> None:
            if self.path != "/__mock/scenario":
                self._send(*error(404, "NOT_FOUND", "not found"))
                return
            try:
                body = self._json_body()
                mock.set_scenario(
                    str(body.get("alias", "*")), str(body.get("scenario", ""))
                )
            except ValueError as exc:
                self._send(*error(400, "MOCK_BAD_REQUEST", str(exc)))
                return
            self._send(200, {"status": "ok", "scenarios": mock.scenarios})

        def do_POST(self) -> None:
            routes = {"/v1/chat/completions": mock.chat, "/v1/embeddings": mock.embeddings}
            if self.path not in routes:
                self._send(*error(404, "NOT_FOUND", "not found"))
                return
            try:
                body = self._json_body()
            except ValueError as exc:
                self._send(*error(400, "MOCK_BAD_REQUEST", str(exc)))
                return
            self._send(*routes[self.path](body))

        def log_message(self, fmt: str, *args: object) -> None:
            line = {"level": "INFO", "logger": "sbam_llm_mock", "msg": fmt % args}
            print(json.dumps(line), flush=True)

    return Handler


def build(fixtures_dir: Path, aliases_file: Path) -> Mock:
    specs: dict[str, dict[str, str]] = json.loads(aliases_file.read_text())
    return Mock(
        load_fixtures(fixtures_dir),
        set(specs),
        generated=frozenset(a for a, s in specs.items() if s.get("mock") == "generated"),
        embedding=frozenset(a for a, s in specs.items() if s.get("kind") == "embedding"),
        ocr=frozenset(a for a, s in specs.items() if s.get("mock") == "ocr"),
        rubric=frozenset(a for a, s in specs.items() if s.get("mock") == "rubric"),
        sow=frozenset(a for a, s in specs.items() if s.get("mock") == "sow"),
        derived={a: s["mock"] for a, s in specs.items() if s.get("mock") in DERIVED},
    )


def main() -> None:
    check_env(
        os.environ.get("ENV", "development"), os.environ.get("LLM_PROVIDER", "mock")
    )
    mock = build(
        Path(os.environ.get("LLM_MOCK_FIXTURES", "/fixtures")),
        Path(os.environ.get("LLM_MOCK_ALIASES", "/app/aliases.json")),
    )
    print(
        json.dumps({"level": "INFO", "msg": f"{len(mock.fixtures)} fixtures loaded"}),
        flush=True,
    )
    ThreadingHTTPServer((HOST, PORT), make_handler(mock)).serve_forever()


if __name__ == "__main__":
    main()
