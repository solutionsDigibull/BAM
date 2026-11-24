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
The scenarios apply to all of them.
"""

import hashlib
import itertools
import json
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
        isatvon: frozenset[str] = frozenset(),
    ):
        self.fixtures = fixtures
        self.aliases = aliases
        self.generated = generated  # unseen inputs are answered from the request's schema
        self.embedding = embedding  # served on /v1/embeddings only
        self.ocr = ocr  # unseen inputs get a page of mock text for the page asked for
        self.rubric = rubric  # unseen inputs get Promptfoo's grading JSON
        self.sow = sow  # unseen inputs get a SowDocument citing the prompt's chunks
        self.isatvon = isatvon  # unseen ISATVON prompts are answered from the SOW data in them
        self.scenarios: dict[str, str] = {}
        self.calls: list[dict[str, str]] = []
        self.timeout_s = float(os.environ.get("LLM_MOCK_TIMEOUT_S", "65"))
        self._lock = threading.Lock()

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
            and not (alias in self.isatvon and prompt_id in ISATVON_PROMPTS)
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
            elif alias in self.isatvon:
                built = isatvon_answer(prompt_id, messages)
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
                "roles": [{"role": "FDE", "decision_rights": "Reviews and approves the SOW"}],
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
    inputs: list[str] = []
    for text in f.get("inputs_state") or []:
        field = snake(text, "request_id")
        field = f"{field}_in" if field in OUTPUT_FIELDS else field
        if field not in inputs:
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
        isatvon=frozenset(a for a, s in specs.items() if s.get("mock") == "isatvon"),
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
