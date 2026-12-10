"""`artifacts` (TD §7.8): one row per stored object a project keeps, keyed by its storage key.

Storage is content-addressed, so identical bytes for the same scope and kind share one key and
one row: re-storing a bundle finds the row instead of adding a second one (E11.3).
"""

from enum import StrEnum

from sqlalchemy import BigInteger, Boolean, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, status_check


class ArtifactKind(StrEnum):
    CODE_BUNDLE = "CODE_BUNDLE"  # E11.3: the assembled Sub-Skill tar
    SCHEMA_SQL = "SCHEMA_SQL"  # E9.4: a Workflow's foundational schema.sql
    SANDBOX_OUTPUTS = "SANDBOX_OUTPUTS"  # E13.2: the runner's outputs.json of one run
    SANDBOX_LOGS = "SANDBOX_LOGS"  # E13.2: stdout and stderr of one run
    SANDBOX_EGRESS = "SANDBOX_EGRESS"  # E13.2: the egress evidence of one run
    EXPORT = "EXPORT"  # E14.5: the export zip of a frozen Workflow version (stored frozen)


class Artifact(ProjectOwned, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        status_check(ArtifactKind, column="kind"),
        UniqueConstraint("tenant_id", "storage_key"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="fk_artifacts_tenant_project",
            ondelete="RESTRICT",
        ),
    )

    kind: Mapped[str] = mapped_column(String(30))
    storage_key: Mapped[str] = mapped_column(String(1024))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    content_type: Mapped[str] = mapped_column(String(255))
    is_frozen: Mapped[bool] = mapped_column(Boolean, default=False)
