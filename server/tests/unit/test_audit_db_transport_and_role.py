"""Audit R3 and R10: verified TLS to PostgreSQL when deployed, and no privileged runtime role."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_api.core.settings import Settings, SettingsError, load_settings
from sbam_api.db.role_guard import assert_plain_runtime_role, privilege_problems
from sbam_api.db.transport_security import tls_problem, tls_required
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

GOOD = "postgresql://sbam_app:pw@postgres:5432/sbam?sslmode=verify-full&sslrootcert=/ca.pem"


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        (GOOD, True),
        ("postgresql://u:pw@postgres:5432/sbam", False),  # no sslmode at all
        ("postgresql://u:pw@postgres:5432/sbam?sslmode=require", False),  # encrypts, no verify
        ("postgresql://u:pw@postgres:5432/sbam?sslmode=verify-ca&sslrootcert=/c", False),
        ("postgresql://u:pw@postgres:5432/sbam?sslmode=verify-full", False),  # no root cert
        ("postgresql://u:pw@postgres:5432/sbam?sslmode=disable", False),
        ("postgresql+psycopg://u:pw@/sbam?host=/var/run/postgresql", True),  # Unix socket
        ("sqlite:///x.db", True),  # not PostgreSQL
    ],
)
def test_tls_policy(url: str, ok: bool) -> None:
    assert (tls_problem(url) is None) is ok


def test_tls_problem_never_echoes_the_url_or_password() -> None:
    problem = tls_problem("postgresql://u:s3cretpw@postgres:5432/sbam?sslmode=require")
    assert problem and "s3cretpw" not in problem and "postgres:5432" not in problem


def test_off_is_refused_when_deployed_and_auto_follows_the_environment() -> None:
    assert tls_required("auto", True) and not tls_required("auto", False)
    assert tls_required("required", False)
    with pytest.raises(ValueError):
        tls_required("off", True)


def _settings(tmp_path: Path, **kw: object) -> Settings:
    base: dict[str, object] = {
        "database_url": GOOD,
        "sbam_env": "production",
        "db_routing": "on",  # a deployed environment requires per-tenant routing (A3)
        "joined_commands": "required",  # a deployed environment requires the joined command path
        "storage_root": tmp_path,
        "temporal_host": "127.0.0.1:1",
        "keycloak_issuer": "http://127.0.0.1:1/realms/sbam",
        "keycloak_audience": "sbam-api",
        "tusd_public_url": "https://portal.example.com/files/",  # DIG-5: never localhost deployed
    }
    base.update(kw)
    return load_settings(_env_file=None, **base)  # only the TLS rule may complain here


def test_deployed_settings_refuse_an_unverified_database_url(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="verify-full"):
        _settings(tmp_path, database_url="postgresql://u:pw@postgres:5432/sbam?sslmode=require")


def test_deployed_settings_refuse_tls_off(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="not allowed"):
        _settings(tmp_path, db_tls="off")


def test_development_settings_do_not_need_tls(tmp_path: Path) -> None:
    s = _settings(
        tmp_path, database_url="postgresql://u:pw@postgres:5432/sbam", sbam_env="development"
    )
    assert s.db_tls == "auto"


DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN", "")


@pytest.fixture
def pg_roles() -> Iterator[tuple[dict[str, str], str]]:
    if not DSN:
        pytest.skip("needs SCHEMA_CHECK_TEST_DSN (an owned PostgreSQL superuser DSN)")
    admin = create_engine(
        DSN.replace("postgresql://", "postgresql+psycopg://"), isolation_level="AUTOCOMMIT"
    )
    suffix = uuid.uuid4().hex[:8]
    names = {k: f"t_{k}_{suffix}" for k in ("plain", "owner", "super", "bypass")}
    with admin.connect() as c:
        made = c.execute(
            text("SELECT NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='sbam')")
        ).scalar_one()
        c.execute(text("CREATE SCHEMA IF NOT EXISTS sbam"))
        for n in names.values():
            c.execute(text(f'DROP ROLE IF EXISTS "{n}"'))
        c.execute(text(f"CREATE ROLE \"{names['plain']}\" LOGIN PASSWORD 'x' NOSUPERUSER"))
        c.execute(text(f"CREATE ROLE \"{names['owner']}\" LOGIN PASSWORD 'x' NOSUPERUSER"))
        c.execute(text(f"CREATE ROLE \"{names['super']}\" LOGIN PASSWORD 'x' SUPERUSER"))
        c.execute(text(f"CREATE ROLE \"{names['bypass']}\" LOGIN PASSWORD 'x' BYPASSRLS"))
        c.execute(text(f'GRANT USAGE ON SCHEMA sbam TO "{names["plain"]}"'))
        c.execute(text(f"CREATE TABLE IF NOT EXISTS sbam.rg_{suffix} (id int)"))
        c.execute(text(f'ALTER TABLE sbam.rg_{suffix} OWNER TO "{names["owner"]}"'))
    yield names, suffix
    with admin.connect() as c:
        c.execute(text(f"DROP TABLE IF EXISTS sbam.rg_{suffix}"))
        for n in names.values():
            c.execute(text(f'DROP OWNED BY "{n}"'))
            c.execute(text(f'DROP ROLE IF EXISTS "{n}"'))
        if made:  # leave a shared proof database exactly as found
            c.execute(text("DROP SCHEMA IF EXISTS sbam"))


def _as(role: str) -> Engine:
    url = DSN.replace("postgresql://", "postgresql+psycopg://")
    from sqlalchemy.engine import make_url

    synthetic = "x"  # the throwaway role's password, in a throwaway database
    return create_engine(make_url(url).set(username=role, password=synthetic))


def test_plain_role_passes_and_privileged_roles_are_named(
    pg_roles: tuple[dict[str, str], str],
) -> None:
    names, _ = pg_roles
    with _as(names["plain"]).connect() as c:
        assert privilege_problems(c) == []
    assert_plain_runtime_role(_as(names["plain"]))
    for key, expect in (
        ("owner", "owner of objects"),
        ("super", "superuser"),
        ("bypass", "BYPASSRLS"),
    ):
        with _as(names[key]).connect() as c:
            assert any(expect in p for p in privilege_problems(c)), key
        with pytest.raises(RuntimeError, match="too privileged"):
            assert_plain_runtime_role(_as(names[key]))


def test_deployed_s3_storage_must_be_encrypted(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="S3_SSE=none"):
        _settings(tmp_path, storage_backend="s3", s3_bucket="b", s3_sse="none")
    default = _settings(tmp_path, sbam_env="development", storage_backend="s3", s3_bucket="b")
    assert default.s3_sse == "AES256"  # encrypted unless someone opts out
    dev = _settings(
        tmp_path, sbam_env="development", storage_backend="s3", s3_bucket="b", s3_sse="none"
    )
    assert dev.s3_sse == "none"  # a local MinIO may opt out
