"""Frozen additive revision identity and metadata linkage, without a database."""

import ast
import importlib
from pathlib import Path

from alembic.script import ScriptDirectory
from sbam_api.db.central_security import central_security_ddl
from sbam_api.db.migrate import config

NAME = "sbam_api.migrations.versions.0085_customer_session_authority"


def test_auth_schema_revision_is_single_child_of_coordinated_project_root() -> None:
    scripts = ScriptDirectory.from_config(config())
    assert len(scripts.get_heads()) == 1  # one authoritative chain (later revisions extend it)
    children = [
        r.revision
        for r in scripts.walk_revisions()
        if r.down_revision == "0085_customer_session_authority"
    ]
    assert children == ["0086_object_source_scope"]  # exactly one child: no parallel branch
    assert (
        scripts.get_revision("0085_customer_session_authority").down_revision
        == "0084_project_tenant_root"
    )


def test_auth_schema_frozen_trigger_ddl_matches_reviewed_provider() -> None:
    module = importlib.import_module(NAME)
    assert [" ".join(s.split()) for s in module._SECURITY_DDL] == [
        " ".join(s.split()) for s in central_security_ddl()
    ]


def test_auth_schema_has_no_import_of_mutable_application_models() -> None:
    module = importlib.import_module(NAME)
    assert module.__file__ is not None
    tree = ast.parse(Path(module.__file__).read_text())
    imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert not any(name and name.startswith("sbam_api") for name in imports)
    assert len(module.TABLES) == 11 and len(set(module.TABLES)) == 11


def test_auth_schema_model_discovery_contains_all_frozen_new_tables() -> None:
    importlib.import_module("sbam_api.identity.models")
    from sbam_api.db.base import Base

    module = importlib.import_module(NAME)
    assert all("sbam." + name in Base.metadata.tables for name in module.TABLES)
