"""MODEL-T04: independent real PostgreSQL owners, SKIP LOCKED and stale fences."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from identity_persistence import NOW, TENANT, operation
from sbam_api.db.repository import TenantContext
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from .test_1375_identity_schema_db import _stack_up as _stack_up
from .test_1375_identity_schema_db import database as database

pytestmark = pytest.mark.integration


def test_model_t04_skip_locked_claims_and_stale_worker_fencing(database: Engine) -> None:
    with Session(database) as session:
        row = ProvisioningRepository(session, TenantContext(TENANT)).add(operation())
        operation_id = row.id
        session.commit()
    owner = uuid4()
    with Session(database) as first:
        repo = ProvisioningRepository(first, TenantContext(TENANT))
        claimed = repo.claim(NOW, owner, timedelta(seconds=10))
        assert claimed is not None
        fence = claimed.lease_fence

        def compete() -> ProvisioningOperation | None:
            with Session(database) as second:
                result = ProvisioningRepository(second, TenantContext(TENANT)).claim(
                    NOW, uuid4(), timedelta(seconds=10)
                )
                second.commit()
                return result

        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(compete).result(timeout=10) is None
        first.commit()
    with Session(database) as session:
        repo = ProvisioningRepository(session, TenantContext(TENANT))
        replacement_owner = uuid4()
        replacement = repo.claim(
            NOW + timedelta(seconds=11), replacement_owner, timedelta(seconds=10)
        )
        assert replacement is not None and replacement.lease_fence > fence
        session.commit()
    with Session(database) as session:
        assert not ProvisioningRepository(session, TenantContext(TENANT)).checkpoint(
            operation_id,
            owner=owner,
            fence=fence,
            now=NOW + timedelta(seconds=12),
            state="PREPARED",
            subject="late-subject",
        )
    with Session(database) as session:
        repo = ProvisioningRepository(session, TenantContext(TENANT))
        assert repo.checkpoint(
            operation_id,
            owner=replacement_owner,
            fence=fence + 1,
            now=NOW + timedelta(seconds=12),
            state="PREPARED",
            subject="owned-subject",
        )
        session.commit()
        current = repo.get(operation_id)
        assert current is not None and current.idp_subject == "owned-subject"


def test_model_t01_checkpoint_upgrade_preserves_known_progress(database: Engine) -> None:
    from alembic import command
    from sbam_api.db.migrate import config

    with Session(database) as session:
        row = ProvisioningRepository(session, TenantContext(TENANT)).add(
            operation(state="PREPARED", idp_subject="owned")
        )
        identifier = row.id
        session.commit()
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url", database.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    command.downgrade(cfg, "0079_account_provisioning")
    command.upgrade(cfg, "head")
    with Session(database) as session:
        restored = ProvisioningRepository(session, TenantContext(TENANT)).get(identifier)
        assert restored is not None
        assert (restored.checkpoint, restored.idp_subject) == ("PREPARED", "owned")


def test_model_t01_ambiguous_failed_upgrade_requires_explicit_reconciliation(
    database: Engine,
) -> None:
    from alembic import command
    from sbam_api.db.migrate import config
    from sqlalchemy import text

    with Session(database) as session:
        row = ProvisioningRepository(session, TenantContext(TENANT)).add(
            operation(state="ACTIVE", checkpoint="ACTIVE", idp_subject="owned")
        )
        identifier = row.id
        session.commit()
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url", database.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    command.downgrade(cfg, "0079_account_provisioning")
    with database.begin() as connection:
        connection.execute(
            text("UPDATE sbam.identity_provisioning_operations SET state='FAILED' WHERE id=:id"),
            {"id": identifier},
        )
    with pytest.raises(RuntimeError, match="reconcile failed"):
        command.upgrade(cfg, "head")
    with database.begin() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM sbam.alembic_version"))
            == "0079_account_provisioning"
        )
        # Explicit synthetic operator reconciliation supplies known progress.
        connection.execute(
            text("UPDATE sbam.identity_provisioning_operations SET state='ACTIVE' WHERE id=:id"),
            {"id": identifier},
        )
    command.upgrade(cfg, "head")
    with Session(database) as session:
        restored = ProvisioningRepository(session, TenantContext(TENANT)).get(identifier)
        assert restored is not None and restored.checkpoint == "ACTIVE"


def test_model_t01_downgrade_cannot_discard_failed_checkpoint(database: Engine) -> None:
    from alembic import command
    from sbam_api.db.migrate import config
    from sqlalchemy import text

    with Session(database) as session:
        row = ProvisioningRepository(session, TenantContext(TENANT)).add(
            operation(state="FAILED", checkpoint="ACTIVE", idp_subject="owned")
        )
        identifier = row.id
        session.commit()
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url", database.url.render_as_string(hide_password=False).replace("%", "%%")
    )
    with Session(database) as before:
        starting_revision = before.scalar(text("SELECT version_num FROM sbam.alembic_version"))
    with pytest.raises(RuntimeError, match="before downgrade"):
        command.downgrade(cfg, "0079_account_provisioning")
    with Session(database) as session:
        assert (
            session.scalar(text("SELECT version_num FROM sbam.alembic_version"))
            == starting_revision
        )
        restored = ProvisioningRepository(session, TenantContext(TENANT)).get(identifier)
        assert restored is not None and restored.checkpoint == "ACTIVE"


def test_model_t03_real_pg_borrowed_provisioning_update_cannot_flush(database: Engine) -> None:
    from identity_persistence import ACTOR
    from sbam_api.core.conventions import ApiError
    from sbam_api.db.operator_scope import operator_scope as platform_scope
    from sbam_api.identity.approval_repository import InternalOperatorContext

    with Session(database, expire_on_commit=False) as session:
        with platform_scope(session, "MODEL-T03 synthetic borrowed owner"):
            source = ProvisioningRepository(session, TenantContext(TENANT))
            row = source.add(operation())
            session.commit()
            identifier, version = row.id, row.row_version
            session.expire(row, ["tenant_id"])
            row.attempts = 1
            operator = ProvisioningRepository(session, InternalOperatorContext(ACTOR, "session"))
            with pytest.raises(ApiError) as error:
                operator.update(row, version)
            assert error.value.status == 404
            session.commit()
            original = source.get(identifier)
            assert original is not None and original.attempts == 0
