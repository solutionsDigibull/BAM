# ruff: noqa: E501
"""Joined-command acceptance: admin LLM cache invalidation (real PostgreSQL, restricted COMMAND login)."""

import threading
import time

from joined_pg_harness import (
    World,
    _gated,
    _token,
    assert_command_evidence,
    assert_no_command_evidence,
    joined,
    key,
    scalar,
    world,
)

PATH = "/admin/llm-cache/invalidate"


def _admin(world: World, sid: str) -> str:
    token = _token(world, sid)
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200
    return token


def test_llm01_invalidate_by_prompt_commits_audit_and_journal_then_replays(world: World) -> None:
    time.sleep(1.2)
    token = _admin(world, "llm01")
    with joined(world):
        k = key("op-llm01")
        res = _gated(
            world,
            "POST",
            PATH,
            token,
            json={"prompt_id": "p-none", "prompt_version": "1"},
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 200, res.text
        assert res.json()["invalidated"] == 0  # nothing cached for it: a normal 200
        assert_command_evidence(world, "llm_cache_invalidate", k)
        assert (
            scalar(
                world,
                "SELECT count(*) FROM sbam.audit_log WHERE action='LLM_DERIVATIVE_INVALIDATED' AND correlation_id=%s",
                (k,),
            )
            == 1
        )
        again = _gated(
            world,
            "POST",
            PATH,
            token,
            json={"prompt_id": "p-none", "prompt_version": "1"},
            headers={"Idempotency-Key": k},
        )
        assert again.status_code == 409, again.text


def test_llm02_unknown_cache_key_is_the_same_404_and_leaves_no_audit(world: World) -> None:
    time.sleep(1.2)
    token = _admin(world, "llm02")
    with joined(world):
        res = _gated(
            world,
            "POST",
            PATH,
            token,
            json={"cache_key": "a" * 64},
            headers={"Idempotency-Key": key("op-llm02")},
        )
        assert res.status_code == 404, res.text
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='LLM_DERIVATIVE_INVALIDATED' AND entity_id=%s",
            ("a" * 64,),
        )
        == 0
    )


def test_llm03_revoked_session_changes_nothing(world: World) -> None:
    time.sleep(1.2)
    token = _admin(world, "llm03")
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    with joined(world):
        k = key("op-llm03")
        res = _gated(
            world,
            "POST",
            PATH,
            token,
            json={"prompt_id": "p-none", "prompt_version": "1"},
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 401, res.text
    assert_no_command_evidence(world, "llm_cache_invalidate", k)


def test_llm04_concurrent_identical_key_invalidates_exactly_once(world: World) -> None:
    time.sleep(1.2)
    token = _admin(world, "llm04")
    k = key("op-llm04")
    barrier, out, errors = threading.Barrier(4), [], []

    def go() -> None:
        try:
            barrier.wait(timeout=10)
            out.append(
                _gated(
                    world,
                    "POST",
                    PATH,
                    token,
                    json={"prompt_id": "p-none", "prompt_version": "1"},
                    headers={"Idempotency-Key": k},
                )
            )
        except BaseException as exc:
            errors.append(exc)

    with joined(world):
        threads = [threading.Thread(target=go) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not errors, errors
        codes = sorted(r.status_code for r in out)
        assert set(codes) <= {200, 409, 503} and 200 in codes, codes
        assert_command_evidence(world, "llm_cache_invalidate", k)
        assert (
            scalar(
                world,
                "SELECT count(*) FROM sbam.audit_log WHERE action='LLM_DERIVATIVE_INVALIDATED' AND correlation_id=%s",
                (k,),
            )
            == 1
        )
        retried = _gated(
            world,
            "POST",
            PATH,
            token,
            json={"prompt_id": "p-none", "prompt_version": "1"},
            headers={"Idempotency-Key": k},
        )
        assert retried.status_code == 409, retried.text
