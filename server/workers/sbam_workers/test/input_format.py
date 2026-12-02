"""Input formats of a code package (agent mode): what a test case's string inputs must look like.

A Sub-Skill's inputs are plain strings in the manifest, so the contract says nothing about their
structure. The coding agent chooses one (for example JSON text with named fields) and parses it.
`sbam-testgen` sees only the ISATVON, so it invented placeholders such as "Lead_001" that no code
could score, and every generated case failed in the sandbox.

This step reads the assembled package modules and asks the model for the format of each input and
one valid and one invalid example. The answer goes to the test generator as an `input_format` data
block. It carries the format only: the generator still derives the expected outcomes from the
ISATVON, so the tests do not copy the code's behaviour. A bundle without package modules (a classic
build) gives an empty text and the generator behaves as before.
"""

import asyncio
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Final

from pydantic import BaseModel, ConfigDict, Field
from sbam_api.storage.base import StorageBackend
from sbam_contracts.build import BuildStageInput
from sqlalchemy.orm import Session, sessionmaker

from sbam_workers.build.gates.stored_bundle import find_assembled, read_verified
from sbam_workers.llm.client import LlmClient
from sbam_workers.llm.store import LlmScope

log = logging.getLogger(__name__)

ALIAS: Final = "sbam-testgen"
PROMPT_ID: Final = "input-format"
PACKAGE_PREFIX: Final = "pkg_"
MAX_CODE_CHARS: Final = 150_000
MAX_INPUTS: Final = 50


class InputFormat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=100)
    format: str = Field(max_length=1_500)
    valid_example: str = Field(max_length=3_000)
    invalid_example: str = Field(max_length=3_000)


class InputFormatAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: list[InputFormat] = Field(max_length=MAX_INPUTS)


def package_source(files: Mapping[str, bytes | str]) -> str:
    """The package modules as one text, file by file, capped. Empty when there are none."""
    parts: list[str] = []
    for name in sorted(files):
        if not (name.startswith(PACKAGE_PREFIX) and name.endswith(".py")):
            continue
        raw = files[name]
        text = raw if isinstance(raw, str) else raw.decode("utf-8", errors="replace")
        parts.append(f"### {name}\n{text}")
    return "\n\n".join(parts)[:MAX_CODE_CHARS]


def render(answer: InputFormatAnswer) -> str:
    """The answer as the text block the test generator reads."""
    lines: list[str] = []
    for item in answer.inputs:
        lines += [
            f"input: {item.name}",
            f"format: {item.format}",
            f"valid example: {item.valid_example}",
            f"invalid example: {item.invalid_example}",
            "",
        ]
    return "\n".join(lines).strip()


def format_scope(scope: LlmScope) -> LlmScope:
    """Its own replay key, so the dataset's call is never confused with this one."""
    return replace(scope, activity_id=f"{scope.activity_id}:input-format")


class InputFormats:
    """`describe(inp, scope, names)` -> the text block, or "" when there is no package to read."""

    def __init__(
        self, sessions: sessionmaker[Session], storage: StorageBackend, client: LlmClient
    ) -> None:
        self.sessions = sessions
        self.storage = storage
        self.client = client

    def _files(self, inp: BuildStageInput) -> Mapping[str, bytes]:
        try:
            assembled = find_assembled(self.sessions, inp)
            return read_verified(self.storage, assembled).files
        except Exception:
            log.warning("input format: no readable bundle for the Sub-Skill's attempt")
            return {}

    async def describe(self, inp: BuildStageInput, scope: LlmScope, names: Sequence[str]) -> str:
        source = package_source(await asyncio.to_thread(self._files, inp))
        if not source or not names:
            return ""
        result = await self.client.run(
            ALIAS,
            PROMPT_ID,
            InputFormatAnswer,
            {"code": source, "inputs": json.dumps(list(names))},
            format_scope(scope),
        )
        return render(result.output)
