#!/usr/bin/env python3
"""Developer smoke test for the shared CubeSandbox host: run it from your own machine.

You need only the SDK (`pip install cubesandbox==0.7.3`) and a token from the platform owner. Nothing
else is installed locally, and hosted BAM is not involved. Set (values from your onboarding message):

  CUBE_API_URL=http://<host>:23000        CUBE_API_KEY=<your token>
  CUBE_PROXY_NODE_IP=<host>               CUBE_PROXY_PORT_HTTP=23080
  CUBE_TEMPLATE_ALIAS=sbam-rt-<56 hex>    (the current alias is in docs/runbooks/cubesandbox-local-host.md)

It creates one sandbox, uploads a job, runs it as the unprivileged user `sbam`, reads the result back, checks
that outbound internet is blocked, and always destroys the sandbox. Exit 0 means the whole path works.
Optional: DEV_JOB=<path to your own python file> runs your code instead of the built-in job.
"""

from __future__ import annotations

import os
import sys
import time

BUILTIN_JOB = """
import json, os
total = sum(i * i for i in range(2_000_000))
with open('/work/out/result.json', 'w') as fh:
    json.dump({'total': total, 'uid': os.getuid()}, fh)
print('job done', total)
"""


def need(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is not set (see the docstring of this file)")
    return value


def main() -> int:
    import cubesandbox as cs  # the only dependency

    alias = need("CUBE_TEMPLATE_ALIAS")
    need("CUBE_API_KEY")
    config = cs.Config()  # reads the CUBE_* variables
    job = BUILTIN_JOB
    if os.environ.get("DEV_JOB"):
        with open(os.environ["DEV_JOB"], encoding="utf-8") as fh:
            job = fh.read()
    started = time.monotonic()
    box = cs.Sandbox.create(alias, timeout=180, allow_internet_access=False, config=config)
    print(f"sandbox {box.sandbox_id} created in {time.monotonic() - started:.2f}s")
    failures = 0
    try:
        box.files.write("/work/job.py", job, user="sbam")
        uid = box.commands.run("id -u", user="sbam")
        print("run user uid:", uid.stdout.strip())
        failures += uid.stdout.strip() != "10001"
        result = box.commands.run("mkdir -p /work/out && python /work/job.py", user="sbam", timeout=120)
        print("job exit:", result.exit_code, "|", result.stdout.strip()[:200])
        failures += result.exit_code != 0
        if os.environ.get("DEV_JOB") is None:
            print("result file:", box.files.read("/work/out/result.json", user="sbam"))
        net = box.commands.run(
            "python -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\"", user="sbam", timeout=20
        )
        print("internet blocked:", net.exit_code != 0)
        failures += net.exit_code == 0
    finally:
        box.kill()
        print("sandbox destroyed")
    print("RESULT:", "OK" if failures == 0 else f"{failures} check(s) failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
