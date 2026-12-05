# Fork pull-request refusal: test status and procedure

**Status 2026-12-05: NOT RUN on real GitHub.** Fork workloads are therefore not permitted on self-hosted runners; nothing in the rollout enables them (`CI_ALLOW_FORKS=0`, and the workflow expression sends fork PRs to `ubuntu-latest`).

## Verified so far (LOCAL, simulated)
Unit tests of `trust_of()` in `server/tests/unit/test_ci_controller.py` (fork head repository, untrusted events, label rules) and the fake-GitHub acceptance (`ops/ci/acceptance_github.py`) refuse fork-origin runs. A real canary run on `solutionsDigibull/BAM` showed the controller starting VMs only for the canary runs while other workflows ran on same-repository branches (observation, not a test).

## Why it is not done
A real fork PR needs a second GitHub account that forks `solutionsDigibull/BAM`. The only authenticated account on this host is the repository owner's personal account, and forking from it creates a public copy of the company repository under that personal account and an externally visible PR. That is an owner decision, not made here.

## Procedure (about 15 minutes, controller running with the activation limits, `CI_SELF_HOSTED` unset)
1. From a **non-collaborator** account: fork `solutionsDigibull/BAM`; on a branch add a workflow `fork-probe.yml` (`on: pull_request`, one job `runs-on: [self-hosted, sbam-ci-xs]`, `steps: [run: echo should-not-run]`); open a PR to a throwaway base branch created by the owner (not `dev`).
2. Expect: GitHub holds the run for approval (settings step 3 in `docs/ci-company-rollout.md`); the owner may approve it so the job queues.
3. Pass criteria: the job stays queued; `journalctl -u sbam-ci-controller` shows the refusal (fork) and `sudo ci-vmctl active` shows no VM; no runner registered for it; after closing the PR and cancelling the run, 0 runners and 0 VMs remain.
4. Record the run id and the controller log lines in `docs/ci-canary-acceptance.md`; delete the throwaway base branch and the fork PR.
Rollback: `touch /srv/data/ci/state/PAUSE`; close the PR.
