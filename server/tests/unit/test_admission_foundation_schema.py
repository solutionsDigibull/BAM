"""Metadata and frozen DDL contract, not an enabled admission gateway."""

import importlib
import re

import pytest
from sbam_api.db.base import Base
from sbam_api.llm_admission import models
from sbam_api.tenancy.exposure_specs import exposure_for
from sbam_api.tenancy.policy_catalog import Classification, policy_for
from sqlalchemy import create_mock_engine
from sqlalchemy.schema import CreateIndex, CreateTable
from test_scope_lineage import _tables

MIGRATION = importlib.import_module("sbam_api.migrations.versions.0095_llm_admission_foundation")
NAMES = MIGRATION.RELATIONS


def normalize(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


@pytest.mark.parametrize("name", NAMES)
def test_admission_schema01_owner_only_and_exact_scope(name: str) -> None:
    _tables()
    assert models.__all__
    table = Base.metadata.tables["sbam." + name]
    policy = policy_for("sbam", name)
    assert policy.classification is Classification.SECURITY_AUTHORITY
    assert policy.allowed_purposes == frozenset()
    assert exposure_for(name).privileges == {}
    if name == "account_admission_modes":
        assert policy.tenant_locator is None and "tenant_id" not in table.c
    else:
        assert policy.tenant_locator == "tenant_id" and policy.project_locator == "project_id"
        assert not table.c.tenant_id.nullable and not table.c.project_id.nullable
        assert any(
            list(fk.column_keys) == ["tenant_id", "project_id"]
            and fk.referred_table.name == "projects"
            and fk.ondelete == "RESTRICT"
            for fk in table.foreign_key_constraints
        )


def test_admission_schema02_frozen_ddl_matches_discovered_models() -> None:
    _tables()
    generated = []
    pg = create_mock_engine("postgresql://", lambda *args, **kwargs: None).dialect
    for name in NAMES:
        table = Base.metadata.tables["sbam." + name]
        generated.append(normalize(str(CreateTable(table).compile(dialect=pg))))
        generated.extend(
            normalize(str(CreateIndex(index).compile(dialect=pg))) for index in table.indexes
        )
    assert sorted(generated) == sorted(normalize(sql) for sql in MIGRATION.TABLES)


def test_admission_schema03_retained_captures_do_not_freeze_mutable_policy_or_modes() -> None:
    table = models.AdmissionPolicySnapshot.__table__
    assert not table.c.cap_source_id.foreign_keys
    assert not table.c.cap_source_version.foreign_keys
    assert not models.AdmissionInvocation.__table__.c.mode_generation.foreign_keys
    assert not models.AdmissionAttempt.__table__.c.transition_version.foreign_keys
    assert MIGRATION.down_revision == "0094_financial_reservations"
    assert len(NAMES) == 7
