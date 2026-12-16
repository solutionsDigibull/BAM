# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""Platform ADMIN-WRITE authority (migration 0108): the super-admin Filetype import through the reviewed
`bam_platform.filetype_import_v1` on the operator-session LOGIN, on real PostgreSQL. Operator authority is verified
INSIDE the routine; rows + one platform audit + one journal row are written in one transaction; a retry answers the
recorded result; nobody but the operator-session login can execute it."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import DSN, ISSUER, SUB_A, UA, A, World, as_login, w

pytest_plugins = ("test_project_tenant_root_postgres",)
OPS, OP, PJ = "bam_ops_adm", "bam_op_adm", "bam_pj_adm"
ROLES = ("bam_platform_owner", OPS, OP, PJ)
FT = "SELECT bam_platform.filetype_import_v1(%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb)"
OP_SUB = "op-sub-adm"


@pytest.fixture
def adm(w: World):  # type: ignore[no-untyped-def]
    from sbam_api.tenancy.provisioning import (
        install_operator_authority,
        install_platform_admin_authority,
        install_platform_interface,
    )

    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    for role in ROLES:
        with psycopg.connect(DSN or "", autocommit=True) as root:
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
    try:
        with engine.begin() as conn:
            install_platform_interface(conn, job_login=PJ, password="j")
            install_operator_authority(
                conn, operator_login=OP, password="o", session_login=OPS, session_password="s"
            )
            install_platform_admin_authority(conn, login=OPS)
        with as_login(w, OP) as c:  # an operator exists and has a grant
            c.execute(
                "SELECT bam_platform.operator_register_issuer_v1(%s,'policy','tester')", (ISSUER,)
            )
            c.execute("SELECT bam_platform.operator_grant_v1(%s,%s,'tester')", (ISSUER, OP_SUB))
        yield w
    finally:
        engine.dispose()
        with psycopg.connect(w.db, autocommit=True) as c:
            for role in ROLES:
                c.execute(f'DROP OWNED BY "{role}" CASCADE')
        with psycopg.connect(DSN or "", autocommit=True) as root:
            for role in ROLES:
                root.execute(f'DROP ROLE IF EXISTS "{role}"')


def _admit_operator(w: World, sid: str) -> None:
    with as_login(w, OPS) as s:
        row = s.execute(
            "SELECT * FROM bam_platform.operator_admit_v1(%s,%s,%s,%s::timestamptz,300,14400,true)",
            (ISSUER, OP_SUB, sid, datetime.now(UTC) - timedelta(seconds=5)),
        ).fetchone()
        assert row[0] == "ALLOW", row


def _rows(*labels: str) -> str:
    return json.dumps([{"row_label": lbl, "payload": {"tier": 3, "note": lbl}} for lbl in labels])


def _import(
    w: World,
    sid: str,
    key: str,
    rows: str,
    sha: str = "sha256:" + "a" * 64,
    label: str | None = "BAM 0.3",
) -> int:
    with as_login(w, OPS) as s:
        row = s.execute(
            FT, (ISSUER, OP_SUB, sid, key, sha, label, rows, json.dumps({}), json.dumps([]))
        ).fetchone()
    assert row is not None
    return int(row[0])


def _count(w: World, sql: str, *params: Any) -> int:
    with w.root() as r:
        return int(r.execute(sql, params).fetchone()[0])


def test_fa01_an_admitted_operator_writes_rows_audit_and_journal_once(adm: World) -> None:
    _admit_operator(adm, "op-sid-1")
    assert _import(adm, "op-sid-1", "import-key-0001", _rows("Filetype #7", "Filetype #8")) == 2
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.filetype_row_versions WHERE workbook_sha256=%s AND version=2",
            "sha256:" + "a" * 64,
        )
        == 2
    )
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.audit_log WHERE action='FILETYPE_VERSION_IMPORTED' AND tenant_id IS NULL AND entity_id=%s",
            "sha256:" + "a" * 64,
        )
        == 1
    )
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.platform_operations WHERE operation_kind='FILETYPE_IMPORT' AND request_key='import-key-0001'",
        )
        == 1
    )
    # a retry with the same key and intent answers the recorded result and writes NOTHING more
    assert _import(adm, "op-sid-1", "import-key-0001", _rows("Filetype #7", "Filetype #8")) == 2
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.filetype_row_versions WHERE workbook_sha256=%s",
            "sha256:" + "a" * 64,
        )
        == 2
    )
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.audit_log WHERE action='FILETYPE_VERSION_IMPORTED' AND entity_id=%s",
            "sha256:" + "a" * 64,
        )
        == 1
    )
    # another intent under the same key is refused
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        _import(adm, "op-sid-1", "import-key-0001", _rows("Filetype #9"))
    # the next import of the same row is the next version
    assert (
        _import(adm, "op-sid-1", "import-key-0002", _rows("Filetype #7"), sha="sha256:" + "b" * 64)
        == 1
    )
    assert (
        _count(
            adm,
            "SELECT version FROM sbam.filetype_row_versions WHERE workbook_sha256=%s",
            "sha256:" + "b" * 64,
        )
        == 3
    )


def test_fa02_a_caller_that_is_not_a_current_admitted_operator_writes_nothing(adm: World) -> None:
    sha = "sha256:" + "c" * 64
    # never admitted: no family/operator session
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        _import(adm, "never-admitted", "import-key-0003", _rows("Filetype #7"), sha=sha)
    # an ordinary tenant user is not an operator
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(
            FT,
            (
                ISSUER,
                SUB_A,
                "tenant-sid",
                "import-key-0004",
                sha,
                None,
                _rows("Filetype #7"),
                "{}",
                "[]",
            ),
        )
    # an operator whose SESSION was revoked, or whose GRANT was revoked, is refused too
    _admit_operator(adm, "op-sid-2")
    with as_login(adm, OPS) as s:
        s.execute("SELECT bam_platform.operator_revoke_session_v1(%s,%s)", (ISSUER, "op-sid-2"))
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        _import(adm, "op-sid-2", "import-key-0005", _rows("Filetype #7"), sha=sha)
    assert (
        _count(adm, "SELECT count(*) FROM sbam.filetype_row_versions WHERE workbook_sha256=%s", sha)
        == 0
    )
    assert _count(adm, "SELECT count(*) FROM sbam.audit_log WHERE entity_id=%s", sha) == 0
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.platform_operations WHERE request_key LIKE 'import-key-000%%' AND request_key IN ('import-key-0003','import-key-0004','import-key-0005')",
        )
        == 0
    )


def test_fa03_the_shape_is_bounded(adm: World) -> None:
    _admit_operator(adm, "op-sid-3")
    for bad in (
        _rows("Filetype #44"),
        _rows("Filetype #0"),
        _rows("not a label"),
        "[]",
        '[{"row_label":"Filetype #7","payload":5}]',
    ):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            _import(
                adm,
                "op-sid-3",
                "import-key-" + str(abs(hash(bad)))[:6].ljust(8, "0"),
                bad,
                sha="sha256:" + "d" * 64,
            )
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.filetype_row_versions WHERE workbook_sha256=%s",
            "sha256:" + "d" * 64,
        )
        == 0
    )


def test_fa04_only_the_operator_session_login_can_execute_it(adm: World) -> None:
    args = (
        ISSUER,
        OP_SUB,
        "s",
        "import-key-0009",
        "sha256:x",
        None,
        _rows("Filetype #7"),
        "{}",
        "[]",
    )
    with (
        adm.as_("a_cmd") as t,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):  # a tenant principal
        t.execute(FT, args)
    with (
        as_login(adm, OP) as o,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):  # the operator-OPERATIONS login
        o.execute(FT, args)
    with (
        as_login(adm, PJ) as j,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):  # the platform-job login
        j.execute(FT, args)
    with (
        as_login(adm, OPS) as s,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):  # the internal helper is nobody's
        s.execute("SELECT bam_platform.operator_authorize_v1(%s,%s,%s)", (ISSUER, OP_SUB, "s"))


def test_fa05_the_activation_gate_checks_grants_table_and_reviewed_bodies(adm: World) -> None:
    from sbam_api.tenancy.activate_routing import platform_admin_authority_problems

    engine = create_engine(
        adm.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.connect() as conn:
            assert platform_admin_authority_problems(conn) == []
        with psycopg.connect(adm.db, autocommit=True) as root:
            root.execute(
                "GRANT EXECUTE ON FUNCTION bam_platform.operator_authorize_v1(text,text,text) TO "
                + PJ
            )
        with engine.connect() as conn:
            assert any(
                "internal routine callable" in p for p in platform_admin_authority_problems(conn)
            )
        with psycopg.connect(adm.db, autocommit=True) as root:
            root.execute(
                "REVOKE EXECUTE ON FUNCTION bam_platform.operator_authorize_v1(text,text,text) FROM "
                + PJ
            )
            root.execute(
                "GRANT EXECUTE ON FUNCTION bam_platform.filetype_import_v1(text,text,text,text,text,text,jsonb,jsonb,jsonb) TO PUBLIC"
            )
        with engine.connect() as conn:
            assert any("granted to PUBLIC" in p for p in platform_admin_authority_problems(conn))
    finally:
        engine.dispose()


CUR = "SELECT row_label, version, payload FROM bam_platform.filetype_current_v1(%s,%s,%s)"
QUAR = "SELECT bam_platform.filetype_quarantine_v1(%s,%s,%s,%s,%s,%s)"


def test_fa06_filetype_current_returns_the_newest_versions_to_an_admitted_operator_only(
    adm: World,
) -> None:
    _admit_operator(adm, "op-sid-6")
    assert (
        _import(
            adm,
            "op-sid-6",
            "import-key-0061",
            _rows("Filetype #7", "Filetype #8"),
            sha="sha256:" + "e" * 64,
        )
        == 2
    )
    assert (
        _import(adm, "op-sid-6", "import-key-0062", _rows("Filetype #7"), sha="sha256:" + "f" * 64)
        == 1
    )
    with as_login(adm, OPS) as s:
        rows = {r[0]: (r[1], r[2]) for r in s.execute(CUR, (ISSUER, OP_SUB, "op-sid-6")).fetchall()}
    assert set(rows) == {
        "Filetype #7",
        "Filetype #8",
    }  # the count is not hardcoded: whatever has a stored version
    assert rows["Filetype #7"][0] == 3 and rows["Filetype #8"][0] == 2  # the NEWEST version of each
    # authorization is verified inside SQL: never admitted / ordinary tenant user / revoked session
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(CUR, (ISSUER, OP_SUB, "never-admitted")).fetchall()
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(CUR, (ISSUER, SUB_A, "tenant-sid")).fetchall()
    with as_login(adm, OPS) as s:
        s.execute("SELECT bam_platform.operator_revoke_session_v1(%s,%s)", (ISSUER, "op-sid-6"))
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(CUR, (ISSUER, OP_SUB, "op-sid-6")).fetchall()


def test_fa07_quarantine_evidence_is_one_platform_audit_row_written_only_for_an_admitted_operator(
    adm: World,
) -> None:
    sha = "sha256:" + "9" * 64
    with (
        as_login(adm, OPS) as s,
        pytest.raises(psycopg.errors.InvalidParameterValue),
    ):  # not admitted: nothing written
        s.execute(
            QUAR, (ISSUER, OP_SUB, "never-admitted", sha, "Eicar-Test", "quarantine/platform/x")
        )
    assert _count(adm, "SELECT count(*) FROM sbam.audit_log WHERE entity_id=%s", sha) == 0
    _admit_operator(adm, "op-sid-7")
    with as_login(adm, OPS) as s:
        assert (
            s.execute(
                QUAR, (ISSUER, OP_SUB, "op-sid-7", sha, "Eicar-Test", "quarantine/platform/x")
            ).fetchone()[0]
            is not None
        )
    assert (
        _count(
            adm,
            "SELECT count(*) FROM sbam.audit_log WHERE action='FILETYPE_IMPORT_REJECTED' AND tenant_id IS NULL AND entity_id=%s",
            sha,
        )
        == 1
    )
    with (
        as_login(adm, OPS) as s,
        pytest.raises(psycopg.errors.InvalidParameterValue),
    ):  # bounded shape
        s.execute(QUAR, (ISSUER, OP_SUB, "op-sid-7", sha, "x" * 201, "k"))


def test_fa08_the_new_routines_are_executable_by_the_operator_session_login_alone(
    adm: World,
) -> None:
    cur_args = (ISSUER, OP_SUB, "s")
    quar_args = (ISSUER, OP_SUB, "s", "sha256:x", "sig", "key")
    for login in ("a_cmd", OP, PJ):
        ctx = adm.as_(login) if login == "a_cmd" else as_login(adm, login)
        with ctx as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(CUR, cur_args).fetchall()
        ctx = adm.as_(login) if login == "a_cmd" else as_login(adm, login)
        with ctx as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(QUAR, quar_args)
    assert (
        _count(
            adm,
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='bam_platform' AND p.proname IN ('filetype_current_v1','filetype_quarantine_v1') AND has_function_privilege('public',p.oid,'EXECUTE')",
        )
        == 0
    )
    # the operator-session login holds no table privilege on the catalog: routines only
    assert (
        _count(
            adm,
            f"SELECT count(*) FROM (SELECT has_table_privilege('{OPS}','sbam.filetype_row_versions','SELECT') AS ok) x WHERE ok",
        )
        == 0
    )


SMTP = "SELECT ok, at, error_class FROM bam_platform.smtp_health_v1(%s,%s,%s)"


def _outbox(
    w: World, state: str, last_error: str | None, to: str = "secret.person@example.test"
) -> None:
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.email_outbox(id,tenant_id,kind,to_email,subject,template,state,last_error,sent_at,idempotency_key,attempt_count,legal_hold,row_version) "
            "VALUES(gen_random_uuid(),%s,'INVITATION',%s,'Top secret subject','invitation',%s,%s,now(),%s,1,false,1)",
            (A, to, state, last_error, "k-" + uuid.uuid4().hex),
        )


def test_fa09_smtp_health_is_operator_only_sanitized_and_unknown_without_evidence(
    adm: World,
) -> None:
    _admit_operator(adm, "op-sid-9")
    with as_login(adm, OPS) as s:
        assert (
            s.execute(SMTP, (ISSUER, OP_SUB, "op-sid-9")).fetchall() == []
        )  # no finished delivery: unknown (no row)
    _outbox(adm, "SENT", None)
    with as_login(adm, OPS) as s:
        ok, at, cls = s.execute(SMTP, (ISSUER, OP_SUB, "op-sid-9")).fetchone()
    assert ok is True and at is not None and cls is None
    _outbox(adm, "DEAD", "permanent:rejected:550")
    with as_login(adm, OPS) as s:
        row = s.execute(SMTP, (ISSUER, OP_SUB, "op-sid-9")).fetchone()
    assert (
        row[0] is False and row[2] == "permanent:rejected"
    )  # reduced to kind:reason, the status code dropped
    _outbox(
        adm, "DEAD", "550 5.1.1 <secret.person@example.test> user unknown"
    )  # raw provider text with an address
    with as_login(adm, OPS) as s:
        row = s.execute(SMTP, (ISSUER, OP_SUB, "op-sid-9")).fetchone()
    assert row[2] == "other" and "secret" not in str(row)  # never arbitrary text
    # operator authority is verified inside SQL: never admitted / tenant user / revoked session
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(SMTP, (ISSUER, OP_SUB, "never-admitted")).fetchall()
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(SMTP, (ISSUER, SUB_A, "tenant-sid")).fetchall()
    with as_login(adm, OPS) as s:
        s.execute("SELECT bam_platform.operator_revoke_session_v1(%s,%s)", (ISSUER, "op-sid-9"))
    with as_login(adm, OPS) as s, pytest.raises(psycopg.errors.InvalidParameterValue):
        s.execute(SMTP, (ISSUER, OP_SUB, "op-sid-9")).fetchall()


def test_fa10_smtp_health_execute_is_the_operator_session_login_only_and_columns_are_narrow(
    adm: World,
) -> None:
    for login in ("a_cmd", OP, PJ):
        ctx = adm.as_(login) if login == "a_cmd" else as_login(adm, login)
        with ctx as c, pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(SMTP, (ISSUER, OP_SUB, "s")).fetchall()
    assert (
        _count(
            adm,
            "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='bam_platform' AND p.proname='smtp_health_v1' AND has_function_privilege('public',p.oid,'EXECUTE')",
        )
        == 0
    )
    with adm.root() as c:
        for column, expected in (
            ("last_error", True),
            ("state", True),
            ("to_email", False),
            ("subject", False),
            ("rendered_body", False),
            ("context", False),
        ):
            assert (
                c.execute(
                    "SELECT has_column_privilege('bam_platform_owner','sbam.email_outbox',%s,'SELECT')",
                    (column,),
                ).fetchone()[0]
                is expected
            ), column
        assert (
            c.execute(
                f"SELECT has_table_privilege('{OPS}','sbam.email_outbox','SELECT')"
            ).fetchone()[0]
            is False
        )
