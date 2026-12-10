"""Static surface checks; actual SQL/roles/barriers require independent PG execution."""

import pytest
from sbam_api.db.auth_identity_sql import IDENTITY_SIGNATURE, IDENTITY_SQL, identity_ddl


def test_identity_sql_order_and_no_caller_raw_grants() -> None:
    body = IDENTITY_SQL
    markers = [
        "FROM bam_auth.assert_credential_v1(",
        "FROM sbam.identity_issuers",
        "FROM sbam.global_principals",
        "FROM sbam.principal_identities",
        "FROM sbam.global_session_families",
    ]
    assert [body.index(m) for m in markers] == sorted(body.index(m) for m in markers)
    assert body.count("FOR SHARE") == 4
    assert body.index("checked_clock := clock_timestamp();", body.index(markers[-1])) > body.index(
        markers[-1]
    )
    assert all("TO bam_auth_owner" in grant for grant in identity_ddl()[:-1])
    assert not any("GRANT EXECUTE" in item for item in identity_ddl())
    assert "CREATE OR REPLACE" not in body and "current_setting" not in body
    assert "COMMIT" not in body and "INSERT INTO" not in body


@pytest.mark.parametrize(
    "clause",
    [
        "SECURITY DEFINER",
        "SET search_path=pg_catalog,pg_temp",
        "FROM PUBLIC",
        "principal_row.principal_security_epoch IS DISTINCT FROM p_principal_epoch",
        "identity_row.principal_id IS DISTINCT FROM p_principal",
        "family_row.subject IS DISTINCT FROM p_subject",
        "family_row.keycloak_sid IS DISTINCT FROM p_sid",
        "family_row.family_generation IS DISTINCT FROM p_family_generation",
        "checked_clock >= credential.binding_valid_until",
        "checked_clock >= p_permit_until",
        "p_permit_until > checked_clock + interval '60 seconds'",
        "USING ERRCODE='28000'",
    ],
)
def test_identity_sql_has_exact_postwait_identity_and_fence_checks(clause: str) -> None:
    assert clause in IDENTITY_SQL


def test_identity_sql_signature_stays_exact_and_no_defaulted_identity_args() -> None:
    assert IDENTITY_SIGNATURE == (
        "bam_auth.lock_identity_v1(uuid,bigint,text,oid,text,uuid,uuid,uuid,text,text,text,"
        "bigint,bigint,timestamptz)"
    )
    assert " DEFAULT " not in IDENTITY_SQL
