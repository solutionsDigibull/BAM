# Skipped tests, classified (2026-12-08)

## Interim-session tests retired on central-authority cutover (2026-12-08, claude/central-authority-impl)

Objective #8 (safely retire the interim `user_sessions`/`SessionEnforcer` implementation) removed the
`UserSession` ORM model. Two tests that bound to it were retired, with coverage preserved:

| Retired test | Covered now by |
|---|---|
| `tests/unit/test_session_enforcement.py` (SQLite `SessionEnforcer` policy: polling/idle/absolute/logout-all/binding/auth_time) | `tests/unit/test_central_authority_postgres.py` pg05 (idle+absolute terminal), pg06 (polling no-extend), pg07 (deactivated denied), pg10 (logout-all one epoch), pg13 (binding retirement); `test_unified_session_policy.py` t01-t17 (pure policy: strictest role, classify, caps, binding, clock); `session_gate` auth_time refusal |
| `tests/unit/test_session_locks_postgres.py` (interim PG two-connection locks on `UserSession`) | `tests/unit/test_central_authority_postgres.py` pg08/pg09/pg11 (real restricted-LOGIN two-connection revoke/admit races on `global_session_families`) |

The surviving pure helpers (`limits_for`, `classify`, `roles_to_policy`, `strictest`) remain and are
exercised by `test_unified_session_policy.py`. Retirement + mapping is flagged for the mandatory
independent security review.


A skipped test is not a passed test. Two exact counts, never added together:

- **CI `unit` job** at `8694083e` (run 47896486224): 10,687 passed, 2 failed (ADR 0049 status line,
  since fixed), **244 skipped**, 1 xfailed.
- **Local full server run** at `e31d2e5c` (`tests/unit tests/api tests/contract tests/temporal
  tests/security`, real PostgreSQL socket available, no owned fixtures): 14,800 passed, 1 failed
  (`test_719_t09`, my DIG-14 change, since fixed), **275 skipped**, 1 xfailed.

The earlier figure of 1,152 skipped came from a larger selection on a different commit and is not
comparable with either number above; it is not used.

| Skips (CI / local) | Reason | Class | How it runs |
|---|---|---|---|
| 86 / 108 | no owned fixed-login qualification DSN | Needs an owned PostgreSQL with the fixed-login fixture (`BAM_FIXED_LOGIN_TEST_DSN`) | Locally by the DB owner; **not in CI** |
| 68 / 68 | explicit owned inbox PostgreSQL fixture required | Same family (`BAM_INBOX_TEST_DSN`) | Locally; **not in CI** |
| 50 / 50 | owned Unix-socket fixture only (got a TCP/socket DSN) | The guard refuses a shared CI database on purpose | Locally; **not in CI** |
| 17 / 17 | independently owned terminal PostgreSQL fixture required | 9adc59's terminal-finance qualification | Locally; **not in CI** |
| 21 / 21 | `RECORD_HISTORY=1` to re-record | Temporal replay histories are recorded, not replayed, when this is set; the replay job (`replay`) runs the recorded ones | Not a coverage gap |
| 0 / 8 | `SBAM_VALIDATE_PROXY=1` (builds the proxy image) | Docker image validation | Opt-in job |
| 1 / 1 | `SBAM_PERF=1` | Performance budget | Opt-in |
| 1 / 1 | `fastmcp` not installed | Optional dependency | Contract test needs the extra |
| 0 / 1 | `sbam_app` exists on this instance | The bare-cluster case needs a cluster without the role; CI has one | Runs in CI |

## The owned-fixture suites, run on this branch's head

The suites CI skips were run against a disposable owned PostgreSQL 16.15 container (`bam-impl-pg`,
markers `bam.fixed_login_fixture` / `bam.inbox_fixture`, removed afterwards) at `4d4f99f0`:
**264 passed + 58 passed in the `integration` marker = 322 passed, 0 failed**. Still skipped:
17 terminal-finance tests (9adc59's independent fixture) and 5 that need the Compose stack. These
322 are NOT part of any CI job and are not combined with the counts above.

## What this means

- **221 of CI's 244 skips are security-critical PostgreSQL suites** (fixed-login principals, inbox,
  admission, GUC-policy removal, terminal finance). They run only where the DB owner has the owned
  fixtures. A CI pass therefore proves nothing about them. They passed on the owner's fixtures at
  the commits recorded in `docs/database/*` and `docs/implementation/register.json`, and were NOT
  re-run on this branch's head in this pass. Moving them into CI needs a decision by the DB owner
  (the owned-socket guard exists to stop a shared database being used by accident).
- Everything else skipped is opt-in tooling (proxy image, perf, re-record) or an optional dependency.
