"""Email-domain policy P2: static checks of the provisioning routines (no database)."""

from sbam_api.db import auth_provisioning_sql as m


def _body(name: str) -> str:
    start = m.ROUTINES_SQL.index(f"CREATE FUNCTION bam_auth.{name}(")
    end = m.ROUTINES_SQL.index("END $$;", start)
    return m.ROUTINES_SQL[start:end]


def test_p2_r01_source_ok_checks_the_policy_after_every_other_condition() -> None:
    body = _body("provisioning_source_ok_v1")
    assert "bam_auth.email_policy_eligible_v1(p_tenant, mail)" in body
    # last conjunct: the shared policy lock is only taken when the rest of the authority holds
    assert body.rindex("email_policy_eligible_v1") > body.rindex("'sbam-admin' = ANY")


def test_p2_r02_approval_ok_checks_the_policy_for_create_and_promote() -> None:
    body = _body("provisioning_approval_ok_v1")
    assert body.count("bam_auth.email_policy_eligible_v1(p_tenant, mail)") == 2
    create, promote = body.split("target := (snap->>'target_user_id')::uuid;")
    assert "email_policy_eligible_v1" in create and "email_policy_eligible_v1" in promote


def test_p2_r03_routines_that_take_the_policy_lock_are_volatile_never_stable() -> None:
    for name in (
        "provisioning_source_ok_v1",
        "provisioning_approval_ok_v1",
        "apply_provisioning_authorize_v1",
    ):
        header = _body(name).split("AS $$")[0]
        assert "VOLATILE" in header and "STABLE" not in header, name


def test_p2_r04_every_mirror_step_still_asks_the_two_authority_checks() -> None:
    # the policy rides inside source_ok/approval_ok, which gate CREATE_INVITED and ACTIVATE
    mirror = _body("apply_provisioning_mirror_v1")
    assert "provisioning_source_ok_v1(op.id, t)" in mirror
    approval = _body("apply_approval_mirror_v1")
    assert "provisioning_approval_ok_v1(op.id, t)" in approval
    assert "NOT authority_ok" in mirror


def test_p2_r05_the_maintenance_installer_replaces_the_installed_provisioning_routines() -> None:
    import inspect

    from sbam_api.tenancy import provisioning

    src = inspect.getsource(provisioning.install_email_policy_authority)
    assert "auth_provisioning_sql.ROUTINES_SQL" in src and "replace_sql(" in src
    # whitespace-stripped: black is free to wrap this call across lines (it currently does, for the
    # trailing comment), and the check is for the call existing, not its line layout
    stripped = "".join(src.split())
    assert "present(auth_provisioning_sql.MIRROR_SIGNATURE)" in stripped
