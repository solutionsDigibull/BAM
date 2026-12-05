# Fork and untrusted-workload boundary: review (2026-12-05)

Scope: `solutionsDigibull/BAM` is PUBLIC; the self-hosted runners are single-job ephemeral VMs. The controller's fork filter is **one** layer, not the boundary. Status words: VERIFIED (code + unit test here), REVIEWED (read in the workflows), OWNER (GitHub setting, not readable with the available credentials, must be confirmed), OPEN.

## Layers
| # | Layer | Enforced by | Status |
|---|---|---|---|
| L1 | Fork PR workflows need approval ("all outside collaborators"), read-only token, no secrets to forks | GitHub repository settings | **OWNER** (the available account cannot read Actions settings: HTTP 403) |
| L2 | Workflow `runs-on` falls back to hosted for fork PRs and when `CI_SELF_HOSTED` is unset | the 7 routed jobs | REVIEWED. Not a boundary: a fork edits its own copy of the workflow (for `pull_request` GitHub uses the PR's file), so a fork can ask for any label |
| L3 | Controller `trust_of`: event allow-list (`pull_request`, `push`, `schedule`, `workflow_dispatch`), head repository must equal the repository, otherwise fork; ambiguous profile labels refused; release label never for PRs | `ci_controller.py` | VERIFIED. **Fixed today:** a missing `head_repository` (deleted fork) used to default to "same repository" (fail open); it is now a fork (fail closed), comparison case-insensitive |
| L4 | **Runner theft guard (new):** GitHub gives a queued job to ANY idle runner whose labels cover it, not to the runner minted for it. A refused queued job that such a runner could take (fork, forbidden event, or a bare `runs-on: self-hosted`) now **holds minting for that runner label** until its run is cancelled or denied | controller `candidates()` | VERIFIED (unit tests). Before this, a refused fork job could be picked up by the VM booted for a trusted job. The VM still contained it (L5), but "fork code never runs here" was not true |
| L5 | Blast radius if code still ran: one-job ephemeral KVM VM, read-only golden image, fresh COW disk, egress filter (DNS + public 80/443 only; no host, tailnet, LAN, bridges, metadata), no GitHub PAT or JIT token beyond the single-use one in the VM, destroyed after the job | `ci-vmctl`, nft, units | VERIFIED LOCAL (acceptance suite) |
| L6 | Default `GITHUB_TOKEN` is `contents: read` in every workflow; the 7 routed jobs use no secrets and check out with `persist-credentials: false` | workflows | REVIEWED (checked job by job) |
| L7 | Optional hardening, owner decision: an organization-level runner group restricted to named workflows, which makes GitHub itself refuse a job from a fork's workflow file regardless of labels (needs the controller to register runners at organization level, an organization-scoped token) | GitHub org | OPEN (not built; the repository is in the owner's organization, whose settings this host cannot read) |

## Specific vectors
* **`pull_request_target`:** not used by any workflow (one comment mentions it). The controller refuses the event anyway.
* **`workflow_run`:** only `deploy.yml`, which stays on hosted runners, acts only when the triggering run was a **push** that succeeded, and is not in the routed set. The controller refuses the event.
* **Reusable workflows:** only `deploy-env.yml` (`workflow_call`), called from `deploy.yml`, hosted. A reusable workflow runs under the caller's event, so the event allow-list applies to it as well. No routed job calls a reusable workflow.
* **Label spoofing:** labels are free text chosen by whoever writes the workflow. Defences: L3 decides on event and origin, never on the label alone; a job asking for two sizes is refused; a job asking for the release label from a PR or fork is refused; L4 closes the "take someone else's runner" path; L5 bounds the rest.
* **Untrusted checkout paths:** no routed job checks out PR head from a privileged trigger; `pull_request` jobs get a read-only token and no secrets; `persist-credentials: false` keeps the token out of `.git`. Same-repository PRs (write access) can run workflow code on a VM by design; that is the accepted risk of the model and is bounded by L5.
* **Same-repository collaborators:** trusted to the extent of write access. A compromised collaborator can already change workflows; the VM boundary is what limits the damage.

## What is still not proven
Real fork-PR refusal on GitHub: **not run** (needs a second account; no public fork or public copy is created). Prepared instead: `CI_DRY_RUN=1` (the controller decides and logs, never mints a runner or starts a VM; unit-tested) and the isolated procedure in `docs/ci-fork-refusal-test.md`. Until that passes and L1 is confirmed by the owner, fork workloads stay excluded and `CI_SELF_HOSTED` stays unset.
