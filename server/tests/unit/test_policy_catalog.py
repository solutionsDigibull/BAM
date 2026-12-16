"""D05 static catalogue coverage vs actual model declarations and pure plan refusals."""

import importlib
import importlib.util
import pkgutil
from typing import Any

import pytest
import sbam_api
from sbam_api.db.base import Base
from sbam_api.tenancy import policy_catalog as pc
from sbam_api.tenancy.policy_catalog import (
    CATALOG,
    KNOWN,
    PROPOSED_AUTH_0085,
    PROTOTYPE_RELATIONS,
    Classification,
    Gate,
    UnclassifiedRelationError,
    barrier_targets,
    coverage_gaps,
    policy_for,
)
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.privilege_repository import (
    PrivilegePlan,
    PrivilegePlanError,
    RoutineAccess,
    RoutineGrant,
    ViewGrant,
    revoke_statements,
    validate_plan,
)
from sbam_api.tenancy.tenant_policy_repository import TenantPolicyTarget


def _live() -> dict[str, object]:
    for info in pkgutil.iter_modules(sbam_api.__path__):
        if info.ispkg and importlib.util.find_spec(f"sbam_api.{info.name}.models"):
            importlib.import_module(f"sbam_api.{info.name}.models")
    return {t.name: t for t in Base.metadata.tables.values()}


def test_cat01_every_live_table_classified_and_nothing_fabricated() -> None:
    live = _live()
    assert coverage_gaps(set(live)) == (set(), set())
    assert not PROTOTYPE_RELATIONS & set(live)
    assert not PROTOTYPE_RELATIONS & CATALOG.keys()


def test_cat02_locators_match_actual_columns_and_no_hidden_owner_dimension() -> None:
    for name, table in _live().items():
        columns = {c.name for c in table.columns}  # type: ignore[attr-defined]
        policy = KNOWN[name]
        for locator in (policy.tenant_locator, policy.project_locator, policy.actor_locator):
            assert locator is None or locator in columns
        # Every real scope/owner column is declared, so none is silently unprotected.
        if "tenant_id" in columns:
            assert policy.tenant_locator == "tenant_id"
        if "project_id" in columns:
            assert policy.project_locator == "project_id"
        if "user_id" in columns:
            assert policy.actor_locator == "user_id"


def test_cat03_unknown_prototype_and_foreign_schema_fail_closed() -> None:
    for schema, table in (
        ("sbam", "brand_new_table"),
        ("sbam", "placement_cells"),
        ("public", "projects"),
        ("bam_guard", "principal_bindings"),
    ):
        with pytest.raises(UnclassifiedRelationError):
            policy_for(schema, table)


def test_cat04_private_security_and_barrier_gates() -> None:
    for name in ("assistant_threads", "notifications", "email_outbox", "invitations"):
        p = CATALOG[name]
        assert p.classification is Classification.PRIVATE_ACTOR
        assert Gate.ACTOR_CONTRACT in p.gates
        assert p.allowed_purposes == {PrincipalPurpose.PRIVATE}
    for name, p in CATALOG.items():
        if p.classification is Classification.SECURITY_AUTHORITY:
            assert not p.allowed_purposes
        if p.project_locator:
            assert Gate.PROJECT_AUTHORIZATION in p.gates
        if p.tenant_locator is None:
            assert not p.barrier_capable and Gate.TENANT_BARRIER not in p.gates, name
        # Tenant RLS never stands in for actor/private access.
        assert (
            p.classification is not Classification.PRIVATE_ACTOR or Gate.TENANT_BARRIER in p.gates
        )
    assert CATALOG["tenants"].tenant_locator == "id"


def test_cat05_barrier_targets_valid_for_reused_installer_target() -> None:
    targets = barrier_targets()
    assert {t[1] for t in targets} == {n for n, p in CATALOG.items() if p.tenant_locator}
    for schema, table, column in targets:
        TenantPolicyTarget(schema, table, column)
    assert pc.PURPOSES[Classification.PRIVATE_ACTOR] == {PrincipalPurpose.PRIVATE}


R = "a" * 64
BASE = dict(
    owners=("owner_x",),
    revoke_roles=("generic_a",),
    relations=("projects",),
    writers_drained=True,
)


def _plan(**kw: object) -> PrivilegePlan:
    return PrivilegePlan(**{**BASE, **kw})  # type: ignore[arg-type]


def test_plan01_minimal_plan_valid_and_unknown_relation_refused() -> None:
    validate_plan(_plan())
    with pytest.raises(UnclassifiedRelationError):
        validate_plan(_plan(relations=("projects", "mystery")))
    with pytest.raises(PrivilegePlanError):
        validate_plan(_plan(relations=("projects", "projects")))


@pytest.mark.parametrize(
    "kw",
    [
        dict(revoke_roles=("sbam_app",)),
        dict(revoke_roles=("public",)),
        dict(revoke_roles=("Bad Role",)),
        dict(revoke_roles=('x"; DROP',)),
        dict(owners=("owner_x",), revoke_roles=("owner_x",)),
        dict(default_acl_owners=("other_owner",)),
        dict(owners=()),
        dict(relations=()),
    ],
)
def test_plan02_reserved_hostile_or_overlapping_roles_refused(kw: dict[str, object]) -> None:
    with pytest.raises((PrivilegePlanError, ValueError)):
        validate_plan(_plan(**kw))


def view_grant(
    name: str, cols: tuple[str, ...], bases: tuple[str, ...], roles: tuple[str, ...], **kw: Any
) -> ViewGrant:
    return ViewGrant(name, cols, bases, roles, **{"receipt_sha256": R, **kw})


def routine_grant(
    sig: str, bases: tuple[str, ...], roles: tuple[str, ...], access: RoutineAccess, **kw: Any
) -> RoutineGrant:
    return RoutineGrant(sig, bases, roles, access, **{"receipt_sha256": R, **kw})


def test_plan03_view_requires_columns_bases_and_actor_contract() -> None:
    ok = view_grant(
        "projects_v",
        ("id",),
        ("projects",),
        ("reader_a",),
        aggregate_contract="tenant.project_count_aggregate",
    )
    assert validate_plan(_plan(views=(ok,)))["view:projects_v"]
    contract = dict(actor_contract="joined.private_thread_read")
    for bad in (
        view_grant("projects_v", (), ("projects",), ("reader_a",)),
        view_grant("projects_v", ("id",), (), ("reader_a",)),
        view_grant("projects_v", ("id",), ("projects",), ()),
        view_grant("projects_v", ("id;x",), ("projects",), ("reader_a",)),
        view_grant("projects_v", ("id",), ("expense_events",), ("reader_a",)),
        view_grant("users_v", ("id",), ("users",), ("reader_a",)),  # security: no purpose
        view_grant("t_v", ("id",), ("assistant_threads",), ("reader_a",)),  # no actor contract
        view_grant("t_v", ("id",), ("assistant_threads",), ("reader_a",), actor_contract="x"),
        view_grant(
            "t_v",
            ("id",),
            ("assistant_threads",),
            ("reader_a",),
            actor_contract="00000000-0000-0000-0000-000000000001",
        ),  # invented UUID
        # redaction-gated bases never expose tenant-only
        view_grant("a_v", ("id",), ("audit_log",), ("reader_a",)),
        view_grant("n_v", ("id",), ("notification_outbox",), ("reader_a",)),
        view_grant("d_v", ("id",), ("llm_derivatives",), ("job_a",)),
        # missing / malformed owner-approved definition receipt
        view_grant("projects_v", ("id",), ("projects",), ("reader_a",)),  # no aggregate contract
        view_grant(
            "projects_v",
            ("id",),
            ("projects",),
            ("reader_a",),
            aggregate_contract="x",
            receipt_sha256="",
        ),
        view_grant("projects_v", ("id",), ("projects",), ("reader_a",), receipt_sha256="AB" * 32),
        view_grant(
            "t_v", ("id",), ("assistant_threads",), ("priv_a",), **contract, receipt_sha256="z"
        ),
    ):
        with pytest.raises((PrivilegePlanError, UnclassifiedRelationError)):
            validate_plan(_plan(views=(bad,)))
    private = view_grant("t_v", ("id",), ("assistant_threads",), ("priv_a",), **contract)
    assert validate_plan(_plan(views=(private,)))["view:t_v"] == {PrincipalPurpose.PRIVATE}
    audited = view_grant(
        "a_v", ("id",), ("audit_log",), ("reader_a",), redaction_contract="audit.redacted"
    )
    assert validate_plan(_plan(views=(audited,)))["view:a_v"] == {PrincipalPurpose.READ}


def test_plan04_routine_signature_access_and_contract_rules() -> None:
    sig = "sbam.read_projects(uuid)"
    access = RoutineAccess
    ok = routine_grant(sig, ("tenant_licenses",), ("reader_a",), access.TENANT_READ)
    assert validate_plan(_plan(routines=(ok,)))
    cases = [
        routine_grant("read_projects(uuid)", ("projects",), ("r",), access.TENANT_READ),
        routine_grant("public.f(uuid)", ("projects",), ("r",), access.TENANT_READ),
        routine_grant("sbam.f(uuid);DROP", ("projects",), ("r",), access.TENANT_READ),
        routine_grant(sig, ("projects",), ("r",), "admin"),  # type: ignore[arg-type]
        routine_grant(sig, ("projects",), ("r",), access.TENANT_COMMAND),  # no contract
        routine_grant(sig, ("assistant_threads",), ("r",), access.TENANT_READ),
        routine_grant(
            sig,
            ("assistant_threads",),
            ("r",),
            access.TENANT_JOB,
            actor_contract="joined.private_x",
        ),
        routine_grant(
            sig, ("projects",), ("r",), access.TENANT_READ, receipt_sha256=""
        ),  # no receipt
    ]
    for bad in cases:
        with pytest.raises((PrivilegePlanError, UnclassifiedRelationError)):
            validate_plan(_plan(routines=(bad,)))
    command = routine_grant(
        sig, ("projects",), ("cmd",), access.TENANT_COMMAND, actor_contract="joined.project_command"
    )
    assert validate_plan(_plan(routines=(command,)))["routine:" + sig] == {PrincipalPurpose.COMMAND}


def test_plan07_writer_drain_attestation_required() -> None:
    with pytest.raises(PrivilegePlanError):
        validate_plan(_plan(writers_drained=False))


def test_plan06_public_revoke_requires_global_default_handling_per_owner() -> None:
    with pytest.raises(PrivilegePlanError):
        validate_plan(_plan(revoke_public=True))
    with pytest.raises(PrivilegePlanError):
        validate_plan(
            _plan(
                revoke_public=True, owners=("owner_x", "owner_y"), default_acl_owners=("owner_x",)
            )
        )
    validate_plan(_plan(revoke_public=True, default_acl_owners=("owner_x",)))


def test_cat06_projects_have_a_project_gate_and_redaction_gated_relations() -> None:
    assert Gate.PROJECT_AUTHORIZATION in CATALOG["projects"].gates
    redacted = {n for n, p in CATALOG.items() if p.redacted}
    assert redacted == {
        "audit_log",
        "notification_outbox",
        "embedding_cache",
        "llm_derivatives",
        "llm_derivative_sources",
        "llm_source_epochs",
        "llm_inflight",
    }
    assert all(Gate.REDACTION_CONTRACT in CATALOG[n].gates for n in redacted)


def test_plan05_revoke_sql_is_quoted_and_public_only_when_requested() -> None:
    plain = revoke_statements(("generic_a",), "projects", ("id", 'we"ird'), public=False)
    assert all("PUBLIC" not in s for s in plain)
    assert '"sbam"."projects"' in plain[0] and '"we""ird"' in plain[1]
    for needed in ("TRUNCATE", "REFERENCES", "TRIGGER", "INSERT", "UPDATE", "DELETE", "SELECT"):
        assert needed in plain[0]
    assert (
        'FROM "generic_a",PUBLIC'
        in revoke_statements(("generic_a",), "projects", ("id",), public=True)[0]
    )
    assert revoke_statements((), "projects", ("id",), public=False) == []


AUTH_0085 = {
    # table: (tenant_locator, project_locator, actor_locator) from migration 0085 columns
    "customer_security_epochs": ("tenant_id", None, "actor_id"),
    "customer_session_admissions": ("tenant_id", None, "actor_id"),
    "customer_session_challenges": ("tenant_id", None, "actor_id"),
    "customer_session_leases": ("tenant_id", "project_id", "actor_id"),
    "customer_session_operations": ("tenant_id", None, "actor_id"),
    "tenant_principal_bindings": ("tenant_id", None, "user_id"),
    "global_principals": (None, None, None),
    "global_security_operations": (None, None, None),
    "global_session_families": (None, None, None),
    "identity_issuers": (None, None, None),
    "principal_identities": (None, None, None),
    "operator_grants": (None, None, None),
    "operator_sessions": (None, None, None),
    "account_sessions": (None, None, None),  # migration 0107
    "platform_operations": (None, None, None),  # migration 0108
}


def test_auth01_proposed_auth_tables_are_deny_only_security_authority() -> None:
    assert set(PROPOSED_AUTH_0085) == set(AUTH_0085)
    assert not PROPOSED_AUTH_0085.keys() & CATALOG.keys()  # not claimed as current/deployed
    for name, (tenant, project, actor) in AUTH_0085.items():
        p = PROPOSED_AUTH_0085[name]
        assert p.classification is Classification.SECURITY_AUTHORITY
        assert not p.allowed_purposes  # zero generic exposure
        assert (p.tenant_locator, p.project_locator, p.actor_locator) == (tenant, project, actor)
        assert not p.barrier_capable or p.tenant_locator == "tenant_id"
        assert policy_for("sbam", name) is p
    assert not {t[1] for t in barrier_targets()} & PROPOSED_AUTH_0085.keys()
    with pytest.raises(PrivilegePlanError):  # no view/routine can be granted over them
        validate_plan(
            _plan(
                views=(
                    view_grant(
                        "pb_v", ("tenant_id",), ("tenant_principal_bindings",), ("reader_a",)
                    ),
                )
            )
        )


def test_auth02_coverage_is_honest_for_either_inventory() -> None:
    current = set(CATALOG)
    assert coverage_gaps(current) == (set(), set())
    merged = current | set(AUTH_0085)
    assert coverage_gaps(merged) == (set(), set())
    # Partial discovery of the proposed set is a gap, never silent coverage.
    partial = current | {"identity_issuers"}
    unclassified, missing = coverage_gaps(partial)
    assert not unclassified and missing == set(AUTH_0085) - {"identity_issuers"}
    assert coverage_gaps(merged - {"customer_session_leases"})[1] == {"customer_session_leases"}
    assert coverage_gaps(current | {"brand_new_table"})[0] == {"brand_new_table"}
    assert coverage_gaps(merged | {"brand_new_table"})[0] == {"brand_new_table"}
    assert coverage_gaps(current - {"projects"})[1] == {"projects"}
