# Baked dependency cache in the golden image: design and measured lifecycle (2026-12-05)

**Status: built and benchmarked as a CANDIDATE image; NOT promoted to `current`** (promotion needs the real-workflow canary, see "Open").

## Design
* `sudo ops/ci/golden-deps.sh build <checkout-of-a-public-ref>` boots the current golden image once, installs uv, Node (major from `client/.nvmrc`), pnpm (version from `package.json`), clones the **public** repo at that ref, runs `make install` (fills `~/.cache/uv` and the pnpm store), deletes the checkout, flattens the disk into `golden-<ts>-deps`. It never becomes `current` by itself and registers a manifest: lockfile sha256s, Node/pnpm versions, arch, repo ref and `cache_key = sha256(uv.lock | pnpm-lock | node | pnpm | arch)`.
* Invalidation: any lockfile, toolchain version or arch change changes `cache_key`; a stale image only misses (uv/pnpm fetch what the lock needs), it never serves wrong content, because uv and pnpm verify every artifact against the lockfile hashes.
* Poisoning/leakage: (1) the cache exists before any job; the bake VM sees no token, no git credential, no controller environment, only a public clone; (2) every job gets a fresh copy-on-write disk and the image is mode 0444, so nothing a job writes (including a malicious PR) can reach another job; (3) only the operator-run bake builds the image, from a named ref, not from PR content; (4) content-addressed stores plus lock hashes defeat entry substitution. Verified locally: the same properties the existing `fresh`/`separation` acceptance gates already prove for the image.
* Candidate boot is possible only through `ci-vmctl selftest` with `CI_GOLDEN_CANDIDATE` (name-validated, selftest mode only); `start` always boots `current`.

## Measured (LOCAL, 3 alternating pairs, 4 vCPU / 4 GiB VM, `ops/ci/workloads/install-only.sh`, evidence `docs/evidence/ci-2026-12-05/cache-lifecycle/`)
| | cold (current golden) | warm (deps candidate) |
|---|---|---|
| tools (uv, node, pnpm) | 4.6-6.0 s | 0.7-0.8 s |
| `make install` | 35.1-37.5 s | 5.1-5.4 s |
| clone | 4.0-4.3 s | 3.8-4.9 s |
| VM wall time incl. boot, whole run | 81.3-87.4 s | 46.7-50.8 s |
| boot to first guest line (wall minus phases) | ~37-39 s | ~37 s (**no startup penalty**) |
| image file | 4.11 GB (parent) | 3.10 GB (different compression run: not comparable) |
| guest disk in use after the run | 5,860 MB | 5,862 MB (the cold run also leaves the caches behind; warm starts ~2.9 GB fuller: uv 1,709 MB, pnpm 975 MB, Node 225 MB) |
Net: about 36 s saved per job that installs dependencies (about 42 % of this lifecycle), zero cost at boot. Costs: a ~5 minute bake per lockfile change and one more 3-4 GB image on disk (349 GB free). **Not measured**: whether the real workflows' `setup-uv`/`setup-node`/`cache` actions read these directories (they use the runner's own cache paths and `actions/cache`), the hit behaviour on GitHub's cache service (sizes 2.7 GB exceed typical cache budgets), and the staleness cost after lockfile churn.

## Open
Adopt only if the canary shows the workflow actions pick up the baked directories; otherwise point `UV_CACHE_DIR`/`pnpm store-dir` at them in the jobs (a D1 change). Promotion command (owner/CI workstream): `ln -sfn golden-<ts>-deps.qcow2 current.qcow2` (atomic via `.current.new`), rollback `golden.sh rollback`.
