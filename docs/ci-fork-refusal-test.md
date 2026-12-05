# Fork pull-request refusal: test status and procedure

**Status 2026-12-05: NOT RUN on real GitHub.** Fork workloads stay excluded from self-hosted runners (`CI_ALLOW_FORKS=0`; layers in `docs/ci-fork-security-review.md`). No public fork or public copy of the company repository is created for this test.

## Verified so far (LOCAL, simulated)
Unit tests of `trust_of()` (fork, missing head repository, case, forbidden events, release label), of the runner-theft hold and of `CI_DRY_RUN` in `server/tests/unit/test_ci_controller.py`; fake-GitHub acceptance (`ops/ci/acceptance_github.py`).

## Why a real test needs the owner
A fork PR needs a **second GitHub account** (a fork cannot belong to the base repository's owner), and a fork of a PUBLIC repository is always public. The only authenticated account on this host cannot read Actions settings and is the owner's personal one. So the faithful test uses a **private, isolated repository**, not the company repository:

## Isolated test design (private repository; about 30 minutes; nothing touches `solutionsDigibull/BAM`)
1. Owner creates a **private** repository for the test (for example `ci-boundary-test` in the same organization, private forking enabled for the organization), containing one workflow `probe.yml` (`on: pull_request`, `permissions: {}`, one job `runs-on: [self-hosted, sbam-ci-xs]`, step `echo should-not-run`).
2. A second account (or a collaborator) forks it privately, adds a commit and opens a PR to the test repository's default branch. A same-repository branch PR is opened as the control.
3. Owner creates a fine-grained token for **that repository only** (Administration write, Actions read), stored as a separate file for a **second controller instance**: a temporary systemd unit `sbam-ci-boundary-test` with its own environment file: `CI_GITHUB_REPO=<test repository>`, `CI_TOKEN_FILE=<that token>`, `CI_DATA_ROOT=<a separate empty directory>`, `CI_NODE_ID=boundary`, `CI_ALLOW_FORKS=0`, **`CI_DRY_RUN=1`** (it can never mint a runner or start a VM), `CI_PROFILES_FILE=/etc/digibull/ci-profiles.json`. The production controller and its token are not touched, and nothing on the host is bound to any repository other than for this one-hour instance.
4. Expected: the fork job is refused (`journalctl -u sbam-ci-boundary-test` shows `refusing job ...: fork pull request`), the control job logs `dry-run: ... WOULD be served`, no runner is registered, no VM exists. Repeat with the fork's workflow requesting only `[self-hosted]`, and with the control queued at the same time to see the label hold (`holding runner label`).
5. Stop and remove the unit, token file and data directory; delete the test repository or leave it private. Record run ids and log lines in `docs/ci-canary-acceptance.md`.
Rollback: `systemctl stop sbam-ci-boundary-test`; revoke the token.

## Decision for the owner
Provide the private test repository, the second account and the repository-scoped token (steps 1 to 3); everything else is ready and the instance is dry-run only. Alternatively accept L1 + L3 + L4 + L5 without the real test and keep fork workloads excluded permanently (the recommended default).
