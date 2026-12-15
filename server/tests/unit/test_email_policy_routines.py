"""Email policy routines: what can be proven WITHOUT a database (source, grants, wiring).

Behaviour on PostgreSQL: test_email_policy_postgres.py (skip-gated) and the tester run."""

import importlib
import re

import pytest
from sbam_api.db import (
    auth_mirror_sql,
    platform_accept_sql,
    platform_membership_sql,
)
from sbam_api.db import (
    platform_email_policy_sql as m,
)
from sbam_api.db.routine_registry import reviewed_routines
from sbam_api.email_policy.models import DOMAIN_CHECK
from sbam_contracts.email_policy import DOMAIN_SHAPE

NAMES = {
    ("bam_platform", "email_policy_eligible_v1"),
    ("bam_auth", "email_policy_eligible_v1"),
    ("bam_auth", "email_policy_check_v1"),
    ("bam_auth", "email_policy_update_v1"),
    ("bam_auth", "email_policy_read_v1"),
    ("bam_auth", "email_policy_impact_v1"),
}


def test_every_routine_is_in_the_reviewed_registry() -> None:
    assert NAMES <= set(reviewed_routines())


@pytest.mark.parametrize(
    "source",
    [m.ELIGIBLE_SQL, m.AUTH_ELIGIBLE_SQL, m.CHECK_SQL, m.UPDATE_SQL, m.READ_SQL, m.IMPACT_SQL],
)
def test_each_routine_is_security_definer_with_a_fixed_search_path(source: str) -> None:
    assert "SECURITY DEFINER SET search_path=pg_catalog,pg_temp" in source
    assert source.count("CREATE FUNCTION") == 1


def test_the_two_eligibility_copies_are_one_template() -> None:
    assert m.ELIGIBLE_SQL.replace("bam_platform", "X") == m.AUTH_ELIGIBLE_SQL.replace(
        "bam_auth", "X"
    )


def test_the_sql_domain_shape_is_the_contracts_shape() -> None:
    plain = DOMAIN_SHAPE.pattern.replace("(?:", "(")  # SQL uses capturing groups; same language
    assert m._SHAPE == plain
    assert plain in DOMAIN_CHECK.replace("\\\\", "\\")


def test_tenant_comes_from_the_principal_never_an_argument() -> None:
    for source in (m.CHECK_SQL, m.UPDATE_SQL, m.READ_SQL, m.IMPACT_SQL):
        assert "bam_auth.caller_tenant_v1()" in source
        assert "p_tenant" not in source


def test_the_eligibility_check_orders_denylist_first_and_takes_the_shared_lock() -> None:
    body = m.ELIGIBLE_SQL
    assert body.index("platform_email_policy") < body.index("tenant_email_policy")
    assert "pg_advisory_xact_lock_shared" in body and "FOR SHARE" in body
    assert "pg_advisory_xact_lock(" in m.UPDATE_SQL and "FOR UPDATE" in m.UPDATE_SQL
    # one lock key everywhere: the update and the checks serialise on the same tenant key
    key = "hashtextextended('bam.email_policy:' || "
    assert key in body and key in m.UPDATE_SQL


def test_the_update_is_if_match_audited_and_one_opaque_refusal() -> None:
    assert "p_expected_version" in m.UPDATE_SQL and "EMAIL_POLICY_UPDATED" in m.UPDATE_SQL
    assert "INSERT INTO sbam.audit_log" in m.UPDATE_SQL
    assert set(re.findall(r"ERRCODE='(\w+)'", m.UPDATE_SQL)) == {"SBAUT"}
    assert set(re.findall(r"RAISE EXCEPTION '([^']+)'", m.UPDATE_SQL)) == {"authority refused"}


def test_no_routine_is_granted_to_public_and_only_the_command_group_gets_execute() -> None:
    ddl = " ".join(m.email_policy_ddl() + m.platform_eligibility_ddl())
    assert "TO PUBLIC" not in ddl
    for signature in m.SIGNATURES:
        assert f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC" in ddl
    grants = "\n".join(m.execute_grants("grp"))
    granted = set(re.findall(r"EXECUTE ON FUNCTION (\S+) TO grp", grants))
    assert granted == {m.CHECK_SIGNATURE, m.UPDATE_SIGNATURE, m.READ_SIGNATURE, m.IMPACT_SIGNATURE}
    assert m.ELIGIBLE_SIGNATURE not in granted and m.AUTH_ELIGIBLE_SIGNATURE not in granted


def test_owners_get_only_the_columns_they_need() -> None:
    ddl = "\n".join(m.platform_eligibility_ddl())
    assert (
        "INSERT" not in ddl and "DELETE" not in ddl
    )  # the platform owner only reads (+ a lock column)
    assert "UPDATE (updated_at)" in ddl


def test_the_three_activation_routines_recheck_at_the_final_transition() -> None:
    accept = platform_accept_sql.ROUTINES_SQL
    check = "bam_platform.email_policy_eligible_v1(r.tenant_id, r.email)"
    assert check in accept
    assert accept.index(check) < accept.index("SET state='ACCEPTED'")  # before anything is consumed
    membership = platform_membership_sql.ROUTINES_SQL
    assert check in membership and membership.index(check) < membership.index(
        "INSERT INTO sbam.users"
    )
    mirror = auth_mirror_sql.MIRROR_SQL
    needle = "bam_auth.email_policy_eligible_v1(t, x.email)"
    assert needle in mirror and mirror.index(needle) < mirror.index("did_act := FOUND")


def test_the_installers_carry_the_policy_with_each_routine_family() -> None:
    import inspect

    from sbam_api.tenancy import provisioning

    assert "_install_auth_email_policy(connection)" in inspect.getsource(
        provisioning.install_mirror_login
    )
    for installer in (
        provisioning.install_invitation_accept,
        provisioning.install_membership_accept,
    ):
        assert "_install_platform_eligibility(connection)" in inspect.getsource(installer)
    assert callable(provisioning.install_email_policy_authority)


def test_the_migration_follows_0119_and_ships_an_empty_denylist() -> None:
    mod = importlib.import_module("sbam_api.migrations.versions.0120_tenant_email_policy")
    assert mod.down_revision == "0119_project_domain_tags"
    source = inspect_source(mod)
    assert "INSERT INTO" not in source  # the platform denylist ships empty
    assert "DROP TABLE sbam.tenant_email_policy" in source


def inspect_source(mod: object) -> str:
    import inspect

    return inspect.getsource(mod)  # type: ignore[arg-type]


def test_a_numeric_top_level_label_is_refused_in_every_layer() -> None:
    assert r"d ~ '\.[0-9]+$'" in m.ELIGIBLE_SQL
    assert r"\.[0-9]+$" in m.UPDATE_SQL
    assert r"domain !~ '\.[0-9]+$'" in DOMAIN_CHECK
    assert "domain !~" in inspect_source(
        importlib.import_module("sbam_api.migrations.versions.0120_tenant_email_policy")
    )


def test_read_routine_casts_varchar_columns_to_the_declared_text_types() -> None:
    # PL/pgSQL RETURN QUERY is strict: varchar columns must be cast to the RETURNS TABLE text types
    for expr in ("coalesce(p.mode, 'any')::text", "d.domain::text", "d.kind::text"):
        assert expr in m.READ_SQL


def test_the_policy_tables_are_read_only_exposures_for_tenant_principals() -> None:
    from sbam_api.tenancy.exposure_specs import exposure_for
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose

    for table in ("tenant_email_policy", "tenant_email_domain"):
        grants = exposure_for(table).privileges
        assert set(grants[PrincipalPurpose.COMMAND]) == {"SELECT"}  # writes only via the routine
        assert set(grants[PrincipalPurpose.READ]) == {"SELECT"}
    # the denylist is a read-only platform catalog (the direct path reads it); never writable by a
    # tenant
    denylist = exposure_for("platform_email_policy")
    for purpose in (PrincipalPurpose.READ, PrincipalPurpose.COMMAND):
        assert set(denylist.for_purpose(purpose)) == {"SELECT"}


def test_an_empty_local_part_is_never_eligible() -> None:
    assert "p_email !~ '^.+@[^@]*$'" in m.ELIGIBLE_SQL
    assert m.ELIGIBLE_SQL.index("p_email !~ '^.+@[^@]*$'") < m.ELIGIBLE_SQL.index(
        "platform_email_policy"
    )


def test_routed_check_no_ops_on_sqlite_instead_of_calling_the_postgres_routine() -> None:
    """`routed_check` is Postgres only (bam_auth.email_policy_check_v1 does not exist elsewhere):
    same shape as `lock_tenant`'s existing dialect guard in the same file. The routine's own default
    (no policy row, or `any` mode) is admit, so the non-Postgres no-op must agree with that, not raise
    trying the real routine (regression: this previously crashed every joined-router caller under
    SQLite with `sqlite3.OperationalError: near "(": syntax error`)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from sbam_api.email_policy.repository import routed_check

    engine = create_engine("sqlite://")
    with Session(engine) as session:
        assert routed_check(session, "someone@example.test") is True
    engine.dispose()
