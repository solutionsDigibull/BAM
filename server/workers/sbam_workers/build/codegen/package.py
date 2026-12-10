"""Agent package mode (template fastmcp-loopy 1.1.0): the platform-written glue around the
agent's code.

The coding agent writes whole modules (`pkg_shared_*`, `pkg_action_*`, `pkg_check_*`; see
`bundle.PKG_FILE`), within the bundle's file-count and byte caps. The skeleton keeps everything
the platform pins: tool names, signatures, the handoff call, the checks' return keys. This module
writes the two slot bodies of `action_tool.py` / `check_tool.py` from the manifest alone, with no
model text in them:

    action:  result = pkg_action_main.run(<every input, by keyword>)
             state_handoff.append(<every required field, by keyword, from result>)
             return {<every declared output, from result; state_handoff_id None>}
    check:   result = pkg_check_main.run(<every input, by keyword>)
             return {<every gate output, from result>}

The agent's contract is therefore two functions: `pkg_action_main.run(**inputs) -> dict` holding
every
declared output (except `state_handoff_id`, which the platform fills) and every handoff field, and
`pkg_check_main.run(**inputs) -> dict` holding every gate output. Everything else is the agent's
design.
The glue imports inside the function so the shared `helpers` slot (one text for both files)
stays empty
and the check side never imports the action side.
"""

import os
from collections.abc import Mapping
from typing import Any, Final

from sbam_workers.build.codegen.render import identifier

MODE_ENV: Final = "SBAM_CODEGEN_MODE"


def agent_mode() -> bool:
    """True when this worker builds Sub-Skill code as package modules written by the Claude Code CLI
    agent (SBAM_CODEGEN_MODE=agent, local development only, ADR 0052) instead of with the model."""
    return os.environ.get(MODE_ENV, "") == "agent"


ACTION_ENTRY: Final = "pkg_action_main"
CHECK_ENTRY: Final = "pkg_check_main"
HANDOFF_ID: Final = "state_handoff_id"


def _kwargs(names: list[str]) -> str:
    return ", ".join(f"{n}={n}" for n in names)


def glue_bodies(
    params: Mapping[str, Any], state_queries: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """A `CodeBodies`-shaped dict whose action and check bodies call the agent's two entry points.

    `state_queries` maps each fresh-state parameter to its single-key SELECT (the existing
    mechanism); it must name exactly `params["fresh_state"]`. With none declared it is empty.
    """
    inputs = [identifier(f["name"]) for f in params["inputs"]]
    outputs = [identifier(f["name"]) for f in params["outputs"]]
    required = [identifier(n) for n in params["required_fields"]]
    gate = [identifier(n) for n in params["gate_outputs"]]
    fresh = [identifier(n) for n in params["fresh_state"]]
    queries = dict(state_queries or {})
    if sorted(queries) != sorted(fresh):
        raise ValueError(
            f"state_queries must name exactly the fresh-state parameters {sorted(fresh)}, "
            f"got {sorted(queries)}"
        )
    # `result` is assigned only when something reads it: an unused variable fails Ruff (F841).
    wants_id = HANDOFF_ID in outputs
    uses_result = bool(required) or any(n != HANDOFF_ID for n in outputs)
    call = f"{ACTION_ENTRY}.run({_kwargs(inputs)})"
    action = ["import hashlib", "import json", "", f"from . import {ACTION_ENTRY}", ""]
    action.append(f"result = {call}" if uses_result else call)
    prefix = "handoff = " if wants_id else ""
    if required:
        action.append(f"{prefix}state_handoff.append(")
        action += [f"    {n}=result[{n!r}]," for n in required]
        action.append(")")
    else:
        action.append(f"{prefix}state_handoff.append()")
    if wants_id:
        # The handoff row has no database id the tool can read back, so the id is a content hash
        # of the row's fields: stable, and the same fields always give the same id.
        action += [
            "digest = hashlib.sha256(json.dumps(handoff, sort_keys=True, default=str).encode())",
            'handoff_id = "HO-" + digest.hexdigest()[:16]',
        ]
    action.append("return {")
    action += [
        f"    {n!r}: handoff_id," if n == HANDOFF_ID else f"    {n!r}: result[{n!r}],"
        for n in outputs
    ]
    action.append("}")
    check_call = f"{CHECK_ENTRY}.run({_kwargs(inputs)})"
    check = [f"from . import {CHECK_ENTRY}", ""]
    if gate:
        check.append(f"result = {check_call}")
        check.append("return {" + ", ".join(f"{n!r}: result[{n!r}]" for n in gate) + "}")
    else:
        check += [check_call, "return {}"]
    return {
        "action_body": "\n".join(action),
        "check_body": "\n".join(check),
        "helpers": "",
        "state_queries": queries,
    }
