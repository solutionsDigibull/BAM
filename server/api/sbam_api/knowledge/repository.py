"""Tenant-scoped queries for knowledge versions and their sources (E5.2), and for the masking
Vault's entries (ADR 0030 companion, ported from the input-eval reference's `knowledge/masking.py`).
"""

import uuid

from sbam_contracts.state_machines import KnowledgeVersionState
from sqlalchemy import func, text

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.knowledge.models import KnowledgeSource, KnowledgeVersion
from sbam_api.knowledge.vault_models import VaultEntryRow
from sbam_api.state_machine.repository import StatefulRepository


class KnowledgeVersionRepository(StatefulRepository):
    """Use with a context that names the project: every query is then that project's only."""

    model = KnowledgeVersion

    def by_run(self, run_id: uuid.UUID) -> KnowledgeVersion | None:
        query = self._scoped().where(KnowledgeVersion.run_id == run_id)
        found: KnowledgeVersion | None = self.session.scalars(query).one_or_none()
        return found

    def in_state(self, state: KnowledgeVersionState) -> list[KnowledgeVersion]:
        query = self._scoped().where(KnowledgeVersion.state == state.value)
        return list(self.session.scalars(query.order_by(KnowledgeVersion.version)))

    def next_number(self) -> int:
        query = self._scoped(include_deleted=True).with_only_columns(
            func.max(KnowledgeVersion.version)
        )
        return int(self.session.scalar(query) or 0) + 1

    def latest_before(self, number: int) -> KnowledgeVersion | None:
        query = self._scoped().where(KnowledgeVersion.version < number)
        found: KnowledgeVersion | None = self.session.scalars(
            query.order_by(KnowledgeVersion.version.desc()).limit(1)
        ).first()
        return found


class KnowledgeSourceRepository(TenantScopedRepository[KnowledgeSource]):
    model = KnowledgeSource

    def of_version(self, knowledge_version_id: uuid.UUID) -> list[KnowledgeSource]:
        query = self._scoped().where(KnowledgeSource.knowledge_version_id == knowledge_version_id)
        return list(self.session.scalars(query.order_by(KnowledgeSource.document_version_id)))

    def find(
        self, knowledge_version_id: uuid.UUID, document_version_id: uuid.UUID
    ) -> KnowledgeSource | None:
        query = self._scoped().where(
            KnowledgeSource.knowledge_version_id == knowledge_version_id,
            KnowledgeSource.document_version_id == document_version_id,
        )
        found: KnowledgeSource | None = self.session.scalars(query).one_or_none()
        return found


class VaultRepository(TenantScopedRepository[VaultEntryRow]):
    """Use with a context that names the project: another tenant's or project's row is a missing
    row (the golden rule: 404, not 403, though the Vault itself has no API route yet to answer
    with one). Token numbering is serialised per (tenant, project, kind) with a Postgres advisory
    lock, the pattern `masters.repository.lock_ids` uses for stable master ids."""

    model = VaultEntryRow

    def by_hash(self, value_hash: str) -> VaultEntryRow | None:
        """The entry whose blind lookup tag matches, or None: this value was not masked yet."""
        return self.session.scalars(
            self._scoped().where(VaultEntryRow.value_hash == value_hash)
        ).one_or_none()

    def by_token(self, token: str) -> VaultEntryRow | None:
        return self.session.scalars(
            self._scoped().where(VaultEntryRow.token == token)
        ).one_or_none()

    def all_rows(self) -> list[VaultEntryRow]:
        """Every entry of the project, for `unmask` (an authorized view or codegen path only)."""
        return list(self.session.scalars(self._scoped().order_by(VaultEntryRow.token)))

    def lock_tokens(self, kind: str) -> None:
        """Serialise numbering of this project's `kind` tokens until commit (Postgres; SQLite,
        which the unit tests use, runs one writer at a time anyway)."""
        if self.session.get_bind().dialect.name == "postgresql":
            self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"{self.ctx.tenant_id}{self.ctx.project_id}{kind}"},
            )

    def next_number(self, kind: str) -> int:
        """1 + how many tokens of this kind the project already has (soft-deleted rows count too:
        a token is never reused, mirroring the reference Vault's `n = 1 + count(...)`)."""
        count = self.session.scalar(
            self._scoped(include_deleted=True)
            .where(VaultEntryRow.kind == kind)
            .with_only_columns(func.count())
        )
        return 1 + (count or 0)
