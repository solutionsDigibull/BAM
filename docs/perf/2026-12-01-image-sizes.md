# Image sizes, 2026-12-01 (lean worker split)

Measured on Docker Desktop 29.5.2 (containerd store), `dev @ e454d541`. "Compressed" is
`docker image inspect -f {{.Size}}` (what a pull moves); "venv" is `du -sm /opt/venv` in the image.

| Image | Before | After | Note |
|---|---|---|---|
| sbam-worker (full, `EXTRAS=knowledge`, the default) | 815 MB, venv 2018 MB | 815 MB, venv 2018 MB | unchanged; worker-knowledge runs it |
| sbam-worker lean (`EXTRAS=""`) | n/a | **373 MB, venv 700 MB** | the other five workers (ingest, llm, build, test, certify) |
| sbam-api | 145 MB | 145 MB | already small |
| sbam-web | 78 MB | — | already small |
| sbam-toolchain | 87 MB | — | already small |
| sbam-promptfoo | 309 MB | — | Node + promptfoo, not touched |
| skill-runtime | 217 MB | — | CubeSandbox template base, not touched |
| sbam-proxy | 44 MB | — | already small |
| sbam-mock-api / sbam-llm-mock / egress-proxy | 48 MB each | — | already small |

No image was over 1 GB compressed. The worker was over 2 GB unpacked: its dependency layer is 2.1 GB, and about
1.3 GB of it is the Cognee stack (lance, lancedb, pyarrow, litellm, pandas, sympy, onnxruntime, numpy, …), 96
packages that only `cognee` pulls in. Only worker-knowledge runs Cognee (#449), and every Cognee import was already
lazy (inside functions), so the five other workers never load it.

## What changed

- `cognee` moved to the `knowledge` extra of `sbam-workers`. The workspace root depends on `sbam-workers[knowledge]`,
  so `uv sync --locked` (dev, CI) still installs everything and every test still runs. `uv.lock` changed only in the
  extra's metadata: no version moved.
- `server.Dockerfile`: `ARG EXTRAS=knowledge` (workers package only). A build with no `EXTRAS` is exactly today's image,
  so CI's image matrix and `scripts/check-images.sh` are unchanged. `EXTRAS=""` builds the lean worker. The Ladybug
  extension prefetch runs only with the extra.
- The knowledge preflight refuses `sbam-knowledge` when Cognee is not installed (`COGNEE_MISCONFIGURED`), so a lean
  image wired to the knowledge queue stops before it polls (test `test_lean_worker_t01_*`).
- Local compose: `sbam-worker:local` is the lean image (built once by worker-build, shared by four workers);
  worker-knowledge builds `sbam-worker-knowledge:local`.
- Deploy: optional `SBAM_WORKER_LEAN_IMAGE` for the five non-knowledge workers. Unset = every worker runs
  `SBAM_WORKER_IMAGE`, as before; worker-knowledge always does.

## Validation

- Lean image: `import sbam_workers.bootstrap` and `registry.load_all()` succeed, `import cognee` fails,
  `sbam-healthcheck` present, `--queues sbam-knowledge` exits with
  `health FAILED COGNEE_MISCONFIGURED: cognee is not installed …`.
- Full image: `import cognee` succeeds; the knowledge preflight passes the install check and reaches the env checks.
- `ruff check .`, `black --check .`, `mypy` (1274 files) clean; `pytest tests/unit -k "bootstrap or preflight or
  knowledge or cognee or e1_7 or e1_17 or e16_3 or compose or image or lean"`: 545 passed, 33 skipped (compose/make
  not in the test container).
- `scripts/compose_lint.py` on the host: the same single R9 finding (`dev/sbam-llm-mock` source mount) as on `dev`.
- Deploy render: lean var unset → all six workers `sbam-worker@…`; set → five `sbam-worker-lean@…`, knowledge
  `sbam-worker@…`.

## Follow-up (CI, owner D1)

Publishing the lean image needs `.github/workflows/ci.yml`: a matrix entry next to `:186`
(`sbam-worker-lean`, `args: "PACKAGE=sbam-workers\nROLE=worker\nEXTRAS="`), its size budget at `:223`, the name in
the release loop at `:316`, then `SBAM_WORKER_LEAN_IMAGE` in the release file. `scripts/check-images.sh` can build it too.

## Rollback

Revert the commit. Image names are unchanged (`sbam-worker` stays the full image); only the local
`sbam-worker-knowledge:local` tag is new.
