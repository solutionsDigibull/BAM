"""SqlCallStore's derived_publication writers (add, derivative, put_derivative, claim, extend,
release) under the restricted_identity pattern: the tenant and project always come from the scope,
never from a caller's values; one tenant cannot read, hit, extend or release another's rows; only
a key's owner can extend or release it. SQLite with the real tables. Concurrency (claim race, racing
first writes, the publication fence under locks) is proven on PostgreSQL by
test_419_llm_inflight_postgres, test_llm_derivatives_postgres and test_derivative_lineage_postgres.
"""

import uuid
from typing import Any

from llm_db import FakeBifrost, make_client, scope
from sbam_api.llm.models import LlmCall, LlmDerivative
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

OTHER_TENANT, OTHER_PROJECT = uuid.uuid4(), uuid.uuid4()
KEY = "k" * 64


def store() -> tuple[SqlCallStore, sessionmaker[Session]]:
    client, sessions = make_client(FakeBifrost([]))
    store = client.store
    assert isinstance(store, SqlCallStore)
    return store, sessions


def other(**over: Any) -> LlmScope:
    return scope(tenant_id=OTHER_TENANT, project_id=OTHER_PROJECT, **over)


def call_values(**over: Any) -> dict[str, Any]:
    return {
        "alias": "sbam-sow",
        "model": "sbam-sow-primary",
        "prompt_id": "smoke",
        "prompt_version": "1",
        "prompt_sha256": "0" * 64,
        "attempt": 1,
        "status": "SUCCEEDED",
        "trace_id": "t" * 16,
        "output": {"count": 1, "label": "x"},
        **over,
    }


def derivative_values(**over: Any) -> dict[str, Any]:
    return {
        "cache_key": KEY,
        "alias": "sbam-sow",
        "prompt_id": "smoke",
        "prompt_version": "1",
        "output": {"count": 1, "label": "x"},
        **over,
    }


# --- add ---------------------------------------------------------------------------------------


def test_add_writes_exactly_one_row_for_the_scope_and_names_the_worker() -> None:
    s, sessions = store()
    sc = scope()
    row_id = s.add(sc, call_values())
    with sessions() as session:
        row = session.scalars(select(LlmCall)).one()
    assert row.id == row_id
    assert (row.tenant_id, row.project_id, row.created_by) == (
        sc.tenant_id,
        sc.project_id,
        "sbam-worker",
    )
    assert (row.temporal_workflow_id, row.activity_id) == (sc.temporal_workflow_id, sc.activity_id)


def test_add_takes_tenant_and_project_from_the_scope_never_from_the_values() -> None:
    s, sessions = store()
    sc = scope()
    s.add(sc, call_values(tenant_id=OTHER_TENANT, project_id=OTHER_PROJECT))
    with sessions() as session:
        row = session.scalars(select(LlmCall)).one()
    assert (row.tenant_id, row.project_id) == (sc.tenant_id, sc.project_id)


# --- derivative / put_derivative ---------------------------------------------------------------


def test_a_derivative_is_private_to_its_tenant_and_a_hit_never_touches_another_tenants_row() -> (
    None
):
    s, sessions = store()
    mine, theirs = scope(), other()
    assert s.put_derivative(mine, derivative_values()) is True
    assert s.derivative(theirs, KEY) is None  # same key, other tenant: nothing
    with sessions() as session:
        assert session.scalars(select(LlmDerivative.hits)).one() == 0  # their miss hit nothing
    assert s.derivative(mine, KEY) == {"count": 1, "label": "x"}
    with sessions() as session:
        assert session.scalars(select(LlmDerivative.hits)).one() == 1


def test_put_derivative_takes_the_tenant_from_the_scope_never_from_the_values() -> None:
    s, sessions = store()
    sc = scope()
    assert s.put_derivative(sc, derivative_values(tenant_id=OTHER_TENANT)) is True
    with sessions() as session:
        row = session.scalars(select(LlmDerivative)).one()
    assert (row.tenant_id, row.project_id, row.created_by) == (
        sc.tenant_id,
        sc.project_id,
        "sbam-worker",
    )


def test_the_same_key_in_two_tenants_is_two_rows_and_a_second_put_in_one_loses() -> None:
    s, sessions = store()
    assert s.put_derivative(scope(), derivative_values()) is True
    assert s.put_derivative(scope(), derivative_values()) is False  # first writer wins
    assert s.put_derivative(other(), derivative_values()) is True  # the key is per tenant
    with sessions() as session:
        assert {r.tenant_id for r in session.scalars(select(LlmDerivative))} == {
            scope().tenant_id,
            OTHER_TENANT,
        }


# --- claim / extend / release ------------------------------------------------------------------


def test_a_claim_has_one_holder_per_tenant_and_key() -> None:
    s, _ = store()
    assert s.claim(scope(), KEY, "owner-a", 30.0) is True
    assert s.claim(scope(), KEY, "owner-b", 30.0) is False  # held, lease live
    assert s.claim(other(), KEY, "owner-b", 30.0) is True  # another tenant's key is its own


def test_only_the_owner_can_extend_or_release_a_claim() -> None:
    s, _ = store()
    assert s.claim(scope(), KEY, "owner-a", 30.0) is True
    assert s.extend(scope(), KEY, "owner-b", 30.0) is False
    s.release(scope(), KEY, "owner-b")  # a no-op for a non-owner
    assert s.claim(scope(), KEY, "owner-c", 30.0) is False  # owner-a still holds it
    assert s.extend(scope(), KEY, "owner-a", 30.0) is True
    s.release(scope(), KEY, "owner-a")
    assert s.claim(scope(), KEY, "owner-c", 30.0) is True  # released by its owner


def test_another_tenant_cannot_extend_or_release_a_claim_even_with_the_owner_name() -> None:
    s, _ = store()
    assert s.claim(scope(), KEY, "owner-a", 30.0) is True
    assert s.extend(other(), KEY, "owner-a", 30.0) is False
    s.release(other(), KEY, "owner-a")
    assert s.claim(scope(), KEY, "owner-b", 30.0) is False  # still held by tenant A's owner
