"""Agent package mode: the test generator is told the format of the string inputs.

The inputs are plain strings in the manifest, so the generator wrote placeholders ("Lead_001") that
no package could score. `InputFormats` reads the package modules and the model describes each input;
the text reaches the generator as an `input_format` block, structure only.
"""

import asyncio
import json
import uuid
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any

from sbam_contracts.build import BuildStageInput
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import LlmScope
from sbam_workers.test.input_format import (
    InputFormat,
    InputFormatAnswer,
    InputFormats,
    format_scope,
    package_source,
    render,
)
from sbam_workers.test.testgen import (
    LEGACY_PROMPT_VERSION,
    generate,
    request_context,
    tagged_fingerprint,
)
from test_e13_4_testgen import sample


def _answer() -> InputFormatAnswer:
    return InputFormatAnswer(
        inputs=[
            InputFormat(
                name="validated_lead_data",
                format="JSON text with lead_id, full_name and job_title",
                valid_example='{"lead_id": "LD-1", "full_name": "A Tester", "job_title": "CTO"}',
                invalid_example="Lead_001",
            )
        ]
    )


def test_pkg_fmt_t01_package_source_keeps_only_package_modules() -> None:
    files: dict[str, bytes | str] = {
        "pkg_action_main.py": b"def run(): ...\n",
        "pkg_shared_x.py": "X = 1\n",
        "action_tool.py": b"glue\n",
        "state.py": b"template\n",
    }
    text = package_source(files)
    assert "### pkg_action_main.py" in text and "### pkg_shared_x.py" in text
    assert "glue" not in text and "template" not in text
    assert package_source({"action_tool.py": b"x"}) == ""


def test_pkg_fmt_t02_package_source_is_capped() -> None:
    big: dict[str, bytes] = {"pkg_shared_big.py": b"x = 1\n" * 100_000}
    assert len(package_source(big)) <= 150_000


def test_pkg_fmt_t03_render_lists_format_and_both_examples() -> None:
    text = render(_answer())
    assert text.startswith("input: validated_lead_data")
    assert "valid example: " in text and "invalid example: Lead_001" in text


def test_pkg_fmt_t04_tagged_fingerprint_is_stable_and_differs() -> None:
    plain = "a" * 64
    assert tagged_fingerprint(plain) == tagged_fingerprint(plain)
    assert tagged_fingerprint(plain) != plain and len(tagged_fingerprint(plain)) == 64


def test_pkg_fmt_t04b_a_changed_action_text_changes_the_tagged_fingerprint() -> None:
    plain = "a" * 64
    old, new = "Read submitted_at.", "Read created_at."
    assert tagged_fingerprint(plain, old) == tagged_fingerprint(plain, old)
    assert tagged_fingerprint(plain, old) != tagged_fingerprint(plain, new)


def test_pkg_fmt_t05_request_context_adds_the_block_only_when_given() -> None:
    isatvon = sample()
    assert "input_format" not in request_context(isatvon)
    assert request_context(isatvon, "", "input: x")["input_format"] == "input: x"


def test_pkg_fmt_t06_prompts_are_registered_with_the_testgen_alias() -> None:
    registry = PromptRegistry()
    assert registry.get("input-format").alias == "sbam-testgen"
    latest = registry.get("testgen")
    assert latest.version == "1.2.0" and "input_format" in latest.text
    assert registry.get("testgen", "1.1.0").version == "1.1.0"  # released: untouched


class _Client:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run(
        self, alias: str, prompt: str, output: type, context: Mapping[str, str], scope: LlmScope
    ) -> Any:
        self.calls.append(
            {"alias": alias, "prompt": prompt, "context": dict(context), "scope": scope}
        )
        return SimpleNamespace(output=_answer())


class _Formats(InputFormats):
    def __init__(self, files: Mapping[str, bytes], client: _Client) -> None:
        super().__init__(None, None, client)  # type: ignore[arg-type]
        self._given = files

    def _files(self, inp: BuildStageInput) -> Mapping[str, bytes]:
        return self._given


def _scope() -> LlmScope:
    return LlmScope(
        tenant_id=None,  # type: ignore[arg-type]
        project_id=None,  # type: ignore[arg-type]
        correlation_id="c",
        temporal_workflow_id="wf",
        activity_id="generate_tests:x",
    )


def _describe(files: Mapping[str, bytes], names: Sequence[str]) -> tuple[str, _Client]:
    client = _Client()
    out = asyncio.run(_Formats(files, client).describe(None, _scope(), names))  # type: ignore[arg-type]
    return out, client


def test_pkg_fmt_t07_describe_asks_the_model_with_code_and_input_names() -> None:
    out, client = _describe(
        {"pkg_action_main.py": b"def run(validated_lead_data): ...\n"}, ["validated_lead_data"]
    )
    assert out.startswith("input: validated_lead_data")
    [call] = client.calls
    assert call["alias"] == "sbam-testgen" and call["prompt"] == "input-format"
    assert json.loads(call["context"]["inputs"]) == ["validated_lead_data"]
    assert "### pkg_action_main.py" in call["context"]["code"]
    assert call["scope"].activity_id == format_scope(_scope()).activity_id


def test_pkg_fmt_t08_no_package_or_no_inputs_means_no_model_call() -> None:
    out, client = _describe({"action_tool.py": b"glue"}, ["validated_lead_data"])
    assert out == "" and client.calls == []
    out, client = _describe({"pkg_action_main.py": b"x = 1\n"}, [])
    assert out == "" and client.calls == []


class _SpyClient:
    """Records the prompt version each `run` asks for."""

    def __init__(self) -> None:
        self.versions: list[str | None] = []

    async def run(self, *args: Any, **kwargs: Any) -> Any:
        self.versions.append(kwargs.get("prompt_version"))
        return SimpleNamespace()


def test_pkg_fmt_t07_the_testgen_prompt_is_pinned_unless_an_input_format_is_given() -> None:
    spy = _SpyClient()
    scope = LlmScope(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        correlation_id="c",
        temporal_workflow_id="build-x-1",
        activity_id="generate_tests:x:1:7:0",
    )
    isatvon = sample()
    asyncio.run(generate(spy, scope, isatvon))  # type: ignore[arg-type]
    asyncio.run(generate(spy, scope, isatvon, input_format="input: x"))  # type: ignore[arg-type]
    # no format (every deployment but agent mode): the prompt used before 1.2.0 existed;
    # with a format: the newest, which is the one that reads it
    assert spy.versions == [LEGACY_PROMPT_VERSION, None]
    assert LEGACY_PROMPT_VERSION == "1.1.0"
    registry = PromptRegistry()
    assert registry.get("testgen", LEGACY_PROMPT_VERSION).version == "1.1.0"
    assert registry.get("testgen").version == "1.2.0"
