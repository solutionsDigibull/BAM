# Public exposure record: personal-repository push, 2026-12-05

Both repositories are PUBLIC. `manishp-wk/BAM` already held the full BAM code base before this work; whether the company authorizes that copy is the owner's decision and is **not** confirmed here.

## What was published, and when
* 2026-12-05 about 10:20 +0530: branch `infra/self-hosted-ci` (tip `22bed2eb`, redacted rewrite, 681 files against `main`, about 190k added lines, of which 496 files / 15 MB raw evidence) and `canary/baseline-hosted` (tip `0d1d80b3`) pushed to `manishp-wk/BAM`.
* Redacted before the push: the tailnet name, three tailnet addresses, one LAN address and gateway. Scan result: no credentials (the `ghp_` strings are test fakes).
* Left in on purpose and therefore public: host name `DigiBullServer1`, paths (`/srv/data`, `/etc/digibull`, `/home/admin` in 13 evidence files), service account names, container-bridge addresses, docker service names, CubeSandbox and Instant Shell mentions. None is a secret; together they describe the infrastructure layout.
* 2026-12-05: five canary branches on `solutionsDigibull/BAM` (one small commit each on `dev`; workflow plus three files, no infrastructure detail); runs 47487850324, 47490814491, 47491036507, 47491321978, 47491609609.

## Remediation done (2026-12-05)
Seven branches deleted with exact-SHA leases: `manishp-wk/BAM` `infra/self-hosted-ci` (`22bed2eb`) and `canary/baseline-hosted` (`0d1d80b3`); `solutionsDigibull/BAM` `canary/run1-selfhosted` (`e36a3dd8`), `run2-install-selfhosted` (`2e7ace11`), `run3-install-selfhosted` (`fbaa10db`), `run4-install-selfhosted` (`47f1894d`), `run5-selfhosted` (`e58ce993`). No PR referenced them; no run was active; the personal canary credential file and installer were removed from the host. The company canary commits carry no sensitive content and need nothing more.

## What deletion did NOT do (verified)
The two personal commits are **still fetchable by SHA** after the branches were deleted (`gh api repos/manishp-wk/BAM/commits/<sha>` returns them), and GitHub keeps unreferenced objects, cached views and any clones or forks. At the time of writing the repository has zero forks. Deleting a branch is not a recall.
Owner decision, if the layout detail is considered sensitive: ask GitHub Support to remove the dangling commits and cached views (sensitive-data removal request naming the two SHAs), and treat the layout detail as known (rename nothing that cannot be renamed; the host name and paths are not credentials). No credentials were exposed, so no rotation is needed for this push.

## Existing exposure that is not from this work
`digibullserver1.<tailnet>.ts.net` and tailnet addresses are in public `main` (`ops/cubesandbox/cubesandbox.env.example`, `docs/runbooks/cubesandbox-local-host.md`, `shared-infra-relocation.md`, one evidence file). Remediation belongs to that workstream: replace with placeholders in a normal PR; a history rewrite or tailnet rename if the owner treats the name as sensitive; cached copies cannot be recalled.

## Rule going forward
The company integration branch holds only CI-owned paths and **no raw evidence** (`docs/evidence` stays on the host, local commits only). Anything published is scanned for IP addresses, tailnet names, key patterns and `/home` paths first. No further pushes to personal repositories.
