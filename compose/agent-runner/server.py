"""Local agent sidecar: runs the Claude Code CLI for one build job and returns the files it wrote.

Why it exists: in agent mode the build stage of a Sub-Skill (`generate_bodies`, and the corrector) asks
this service for the Sub-Skill's code instead of asking a model for slot bodies. The service holds the
only copy of the Claude seat token (from its own environment, never a file or a log line) and runs the
CLI in a throwaway directory with a short tool list. It never sees the worker's database or storage:
the worker sends everything the agent needs as files, and gets the agent's files back.

    POST /v1/generate   X-Agent-Token: <secret>
        {"job_id": "...", "mode": "generate" | "correct",
         "files": {"manifest.json": "...", "sow.md": "...", "docs/x.md": "...", "schema.sql": "...",
                   "findings.json": "...", "previous/pkg_action_main.py": "..."}}
      -> {"status": "ok", "files": {"pkg_action_main.py": "...", ...}, "state_queries": {...},
          "notes": "...", "cli": {"turns": n, "cost_usd": x, "duration_ms": n}}
       | {"status": "failed", "reason": "..."}
    GET /healthz        -> 200

One job at a time (the seat has its own rate limits); a second request waits for the first. The
platform's bundle limits (file count, bytes per file, total bytes) apply to what the agent returns; the
agent is told them in INTERFACE.md, and the build refuses a bigger bundle.
"""

import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SECRET = os.environ.get("AGENT_RUNNER_SECRET", "")
MODEL = os.environ.get("AGENT_RUNNER_MODEL", "claude-sonnet-5-5")
TIMEOUT_S = int(os.environ.get("AGENT_RUNNER_TIMEOUT_S", "2400"))
PORT = int(os.environ.get("AGENT_RUNNER_PORT", "8099"))
IN_NAME = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
OUT_NAME = re.compile(r"^(pkg_(shared|action|check)_[a-z0-9_]{1,50}\.py|state_queries\.json|NOTES\.md)$")
HOME = os.environ.get("HOME", "/home/node")
# Scoped rules, never bare tool names. A bare `Read`, `Edit` or `Write` in --allowedTools also pre-approves paths
# OUTSIDE the working directory (Claude Code permissions doc), so an instruction injected through a document
# could read the process environment (the seat token) or write outside the job. Paths are relative to the job
# directory, which is the CLI's working directory; Glob and Grep stay inside it by default. Bash is limited to the
# exact gate commands INTERFACE.md section 5 prescribes, with the config files the platform supplies in in/gates
# (the agent cannot write there): no other command, no other config (a mypy plugin would run code with this
# process's environment), and none of the three can print the environment.
TOOLS = ",".join((
    "Read(./in/**)", "Read(./out/**)", "Glob", "Grep", "Edit(./out/**)", "Write(./out/**)",
    "Bash(ruff check --no-cache --config in/gates/ruff.toml out)",
    "Bash(mypy --cache-dir=/tmp/.mypy_cache --config-file in/gates/mypy.ini out)",
    "Bash(black --check -l 100 -t py312 out)",
    "Bash(black -l 100 -t py312 out)",
))  # fmt: skip
# Denied whatever else matches: the web, and the places a credential could be read from (`//` is an absolute
# path in a rule: the process environment, system files, and the CLI's own home with its saved login).
DENIED = ",".join((
    "WebFetch", "WebSearch", "NotebookEdit",
    "Read(//proc/**)", "Read(//sys/**)", "Read(//etc/**)", f"Read(/{HOME}/**)",
    f"Edit(/{HOME}/**)", f"Write(/{HOME}/**)",
))  # fmt: skip
# The file tools refuse any path outside the job directory, in every permission mode.
SETTINGS = json.dumps(
    {"permissions": {"blockReadsOutsideWorkingDirectories": True, "blockWritesOutsideWorkingDirectories": True}}
)
LOCK = threading.Lock()

CORRECTION = """

# Correction round
`out/` already holds your previous modules, copied from `in/previous/`. The platform's findings on them
are in `in/findings.json` (each: the gate, a code, the file, the line, a message). Edit the modules in
place: fix exactly what the findings say and change nothing that was not criticised. Re-run the gates.
Add a "Correction" section to `out/NOTES.md` saying what you changed and why.
"""


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)  # never a token, a path with a secret or file content


def cli_env() -> dict[str, str]:
    """The CLI's environment: what it needs, and nothing else of this process's. (Claude Code's
    CLAUDE_CODE_SUBPROCESS_ENV_SCRUB is not used: on Linux it needs bubblewrap, and so user namespaces, which this
    no-capability container does not have; the exact-command Bash rules above are what keep the token away.)"""
    return {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "CLAUDE_CODE_OAUTH_TOKEN", "LANG")}


def generate_command(prompt: str) -> list[str]:
    """The coding-agent command: file tools scoped to the job directory, unattended (dontAsk: anything not
    allowed is refused, nothing waits for a person)."""
    return [
        "claude", "-p", prompt, "--model", MODEL, "--output-format", "json",
        "--permission-mode", "dontAsk", "--allowedTools", TOOLS, "--disallowedTools", DENIED,
        "--permission-prompts", "none", "--settings", SETTINGS,
    ]  # fmt: skip


def run_job(job_id: str, mode: str, files: dict[str, str]) -> dict[str, Any]:
    job = Path(tempfile.mkdtemp(prefix="job-", dir="/tmp"))
    try:
        for name, text in files.items():
            if not IN_NAME.fullmatch(name) or ".." in name.split("/"):
                return {"status": "failed", "reason": "bad input file name"}
            target = job / "in" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        (job / "in" / "gates").mkdir(parents=True, exist_ok=True)
        for gate in ("ruff.toml", "mypy.ini"):
            shutil.copy(HERE / "gates" / gate, job / "in" / "gates" / gate)
        shutil.copy(HERE / "INTERFACE.md", job / "in" / "INTERFACE.md")
        (job / "out").mkdir()
        if mode == "correct":
            for previous in (job / "in" / "previous").glob("*"):
                shutil.copy(previous, job / "out" / previous.name)
        prompt = (HERE / "PROMPT.md").read_text(encoding="utf-8") + (CORRECTION if mode == "correct" else "")
        command = generate_command(prompt)
        env = cli_env()
        log(f"job {job_id} ({mode}): starting the CLI, {len(files)} input file(s)")
        try:
            done = subprocess.run(command, cwd=job, env=env, capture_output=True, text=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return {"status": "failed", "reason": f"the CLI did not finish in {TIMEOUT_S} s"}
        cli: dict[str, Any] = {}
        try:
            data = json.loads(done.stdout or "{}")
            cli = {"turns": data.get("num_turns"), "cost_usd": data.get("total_cost_usd"), "duration_ms": data.get("duration_ms")}
            if data.get("is_error"):
                return {"status": "failed", "reason": "the CLI reported an error", "cli": cli}
        except ValueError:
            pass
        if done.returncode != 0:
            return {"status": "failed", "reason": f"the CLI exited with {done.returncode}", "cli": cli}
        out: dict[str, str] = {}
        for path in sorted((job / "out").iterdir()):
            if path.is_file() and OUT_NAME.fullmatch(path.name):
                out[path.name] = path.read_text(encoding="utf-8")
        if "pkg_action_main.py" not in out or "pkg_check_main.py" not in out:
            return {"status": "failed", "reason": "the agent did not write pkg_action_main.py and pkg_check_main.py", "cli": cli}
        queries: Any = {}
        if "state_queries.json" in out:
            try:
                queries = json.loads(out.pop("state_queries.json"))
            except ValueError:
                return {"status": "failed", "reason": "state_queries.json is not JSON", "cli": cli}
        notes = out.pop("NOTES.md", "")
        log(f"job {job_id}: done, {len(out)} module(s)")
        return {"status": "ok", "files": out, "state_queries": queries, "notes": notes, "cli": cli}
    finally:
        shutil.rmtree(job, ignore_errors=True)


ASK_TIMEOUT_S = int(os.environ.get("AGENT_RUNNER_ASK_TIMEOUT_S", "600"))
ASK_MODEL = os.environ.get("AGENT_RUNNER_ASK_MODEL", MODEL)
ASK_DENIED = "Bash,Read,Edit,Write,Glob,Grep,WebFetch,WebSearch,NotebookEdit,Task,TodoWrite"
ASK_LOCK = threading.Lock()  # its own lock: a review must not wait behind a 10-minute coding job
ROLES = ("system", "user", "assistant")


def render_messages(messages: list[dict[str, Any]]) -> tuple[str, str]:
    """(system text, prompt text) from chat messages. One user turn is sent as it is; a re-ask (user,
    assistant, user) is sent as a labelled transcript."""
    system = "\n\n".join(str(m["content"]) for m in messages if m["role"] == "system")
    turns = [m for m in messages if m["role"] != "system"]
    if len(turns) == 1:
        return system, str(turns[0]["content"])
    labelled = "\n\n".join(f"{m['role'].capitalize()}:\n{m['content']}" for m in turns)
    return system, labelled + "\n\nReply to the last User message with only what it asks for."


def run_ask(job_id: str, messages: list[dict[str, Any]], model: str) -> dict[str, Any]:
    """One model answer from the CLI with every tool switched off: no file, no shell, no web."""
    system, prompt = render_messages(messages)
    job = Path(tempfile.mkdtemp(prefix="ask-", dir="/tmp"))
    try:
        command = [
            "claude", "-p", "--model", model, "--output-format", "json", "--max-turns", "3",
            "--tools", "", "--allowedTools", "", "--disallowedTools", ASK_DENIED,
        ]  # fmt: skip
        if system:
            command += ["--system-prompt", system]
        env = cli_env()
        log(f"ask {job_id}: {len(prompt)} prompt char(s)")
        try:
            done = subprocess.run(command, input=prompt, cwd=job, env=env, capture_output=True, text=True, timeout=ASK_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return {"status": "failed", "reason": f"the CLI did not answer in {ASK_TIMEOUT_S} s"}
        try:
            data = json.loads(done.stdout or "{}")
        except ValueError:
            return {"status": "failed", "reason": f"the CLI answered with unreadable output (exit {done.returncode})"}
        if data.get("is_error") or done.returncode != 0 or not isinstance(data.get("result"), str):
            # the CLI's own message (an auth, limit or prompt error), never the prompt we sent
            detail = (data.get("result") if isinstance(data.get("result"), str) else "") or (done.stderr or "")[-300:]
            if not detail:  # a tool-use stop has no result text; name why the CLI stopped
                detail = f"stop_reason={data.get('stop_reason')} subtype={data.get('subtype')}"
            detail = " ".join(str(detail).split())[:240]
            log(f"ask {job_id}: failed, exit {done.returncode}: {detail}")
            return {"status": "failed", "reason": f"the CLI reported an error (exit {done.returncode}): {detail}"}
        usage = data.get("usage") or {}
        tokens_in = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        return {
            "status": "ok", "text": data["result"], "model": model,
            "tokens_in": tokens_in, "tokens_out": int(usage.get("output_tokens") or 0),
            "cost_usd": float(data.get("total_cost_usd") or 0.0),
        }  # fmt: skip
    finally:
        shutil.rmtree(job, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class name
        return  # no access log: URLs and headers carry nothing we need

    def _send(self, code: int, body: dict[str, Any] | None = None) -> None:
        raw = json.dumps(body or {}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        self._send(200 if self.path == "/healthz" else 404)

    def _ask(self) -> None:
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            job_id, messages = str(body["job_id"]), list(body["messages"])
            ok = all(isinstance(m, dict) and m.get("role") in ROLES and isinstance(m.get("content"), str) for m in messages)
        except (ValueError, KeyError, TypeError):
            return self._send(400, {"status": "failed", "reason": "bad request"})
        if not ok or not messages or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", job_id):
            return self._send(400, {"status": "failed", "reason": "bad request"})
        with ASK_LOCK:
            result = run_ask(job_id, messages, ASK_MODEL)
        self._send(200, result)

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in ("/v1/generate", "/v1/ask"):
            return self._send(404)
        if not hmac.compare_digest(self.headers.get("X-Agent-Token", ""), SECRET):
            return self._send(401, {"status": "failed", "reason": "bad token"})
        if self.path == "/v1/ask":
            return self._ask()
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            job_id, mode, files = str(body["job_id"]), body.get("mode", "generate"), dict(body["files"])
        except (ValueError, KeyError, TypeError):
            return self._send(400, {"status": "failed", "reason": "bad request"})
        if mode not in ("generate", "correct") or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", job_id):
            return self._send(400, {"status": "failed", "reason": "bad request"})
        with LOCK:  # one job at a time
            result = run_job(job_id, mode, files)
        self._send(200, result)


def main() -> None:
    if not SECRET:
        sys.exit("AGENT_RUNNER_SECRET is not set: refusing to start")
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        log("warning: CLAUDE_CODE_OAUTH_TOKEN is not set; jobs will fail until it is")
    log(f"agent-runner listening on :{PORT}, model {MODEL}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()  # noqa: S104 - internal network only


if __name__ == "__main__":
    main()
