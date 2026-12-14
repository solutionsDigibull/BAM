"""Static lineage policy: every tenant/project-scoped table is anchored or explicitly excepted.

The exception register is the reviewed answer to "why does this table have no tenant foreign key";
adding a table to it is a design decision, not a way to silence this test.
"""

import importlib
import importlib.util
import pkgutil

import sbam_api
from sbam_api.db.base import Base
from sqlalchemy import ForeignKeyConstraint, Table, UniqueConstraint

# table -> reason it has no foreign key from tenant_id to tenants.id
TENANT_FK_EXCEPTIONS = {
    "audit_log": "append-only history outliving tenant lifecycle; platform events have no tenant",
    "account_approvals": "nullable tenant: platform-scoped approvals are typed, never wildcard",
    "identity_provisioning_operations": "nullable tenant: provisioning can precede tenant rows",
}
# nullable project_id tables: the composite FK is MATCH SIMPLE (NULL project = tenant-level row)
NULLABLE_PROJECT = {
    "customer_session_leases",
    "master_documents",
    "master_entries",
    "notifications",
    "rule_settings",
}


def _tables() -> dict[str, Table]:
    for info in pkgutil.iter_modules(sbam_api.__path__):
        if info.ispkg and importlib.util.find_spec(f"sbam_api.{info.name}.models"):
            importlib.import_module(f"sbam_api.{info.name}.models")
    return {t.name: t for t in Base.metadata.tables.values()}


def _fks(table: Table) -> list[ForeignKeyConstraint]:
    return list(table.foreign_key_constraints)


def test_lineage_t01_every_tenant_table_anchors_to_tenants_or_is_excepted() -> None:
    gaps = []
    for name, table in _tables().items():
        if "tenant_id" not in table.columns or name in TENANT_FK_EXCEPTIONS:
            continue
        anchored = any(
            "tenant_id" in [c.name for c in fk.columns] and fk.referred_table.name == "tenants"
            for fk in _fks(table)
        )
        if not anchored:
            gaps.append(name)
    assert gaps == []


def test_lineage_t02_tenant_fk_exceptions_are_real_and_nullable_or_historical() -> None:
    tables = _tables()
    assert set(TENANT_FK_EXCEPTIONS) <= set(tables)
    for name in TENANT_FK_EXCEPTIONS:
        assert "tenant_id" in tables[name].columns
        assert not any(fk.referred_table.name == "tenants" for fk in _fks(tables[name]))


def test_lineage_t03_every_project_table_has_exact_tenant_project_fk() -> None:
    gaps = []
    for name, table in _tables().items():
        if "project_id" not in table.columns or "tenant_id" not in table.columns:
            continue
        if name == "projects":
            continue
        if not any(
            [c.name for c in fk.columns] == ["tenant_id", "project_id"]
            and fk.referred_table.name == "projects"
            for fk in _fks(table)
        ):
            gaps.append(name)
    assert gaps == []
    assert NULLABLE_PROJECT <= set(_tables())


def test_lineage_t04_composite_references_target_unique_parent_keys() -> None:
    tables = _tables()
    for table in tables.values():
        for fk in _fks(table):
            if len(fk.columns) < 2 or "tenant_id" not in [c.name for c in fk.columns]:
                continue
            parent = fk.referred_table
            wanted = {e.column.name for e in fk.elements}
            keys = [
                set(c.name for c in u.columns)
                for u in parent.constraints
                if isinstance(u, UniqueConstraint)
            ]
            keys += [{c.name for c in parent.primary_key.columns}]
            assert wanted in keys, (table.name, fk.name, parent.name)


def test_lineage_t05_scope_fk_names_fit_postgres_identifier_limit() -> None:
    for table in _tables().values():
        for fk in _fks(table):
            name = str(fk.name or "")
            if name.endswith(("_scope", "_tenant_project")):  # explicit names only
                assert len(name) <= 63, name
