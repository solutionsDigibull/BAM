"""Declarative base and table conventions (TD §7.1).

Every table lives in schema `sbam`, has a UUIDv7 key and `tenant_id`, and carries created/updated
timestamps, `row_version` (optimistic locking, = ETag) and `deleted_at` (soft delete).
Project-owned tables add `project_id`. Status columns are text + a CHECK built from the Python enum.
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from sbam_api.core.ids import uuid7

SCHEMA = "sbam"
# Stable constraint names, so autogenerate diffs and downgrades refer to the same objects.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    return datetime.now(UTC)


def _append_constraints(cls: type, extra: tuple[Any, ...]) -> None:
    """Append constraints to the class' __table_args__ (tuple form, optional options dict)."""
    declared = cls.__dict__.get("__table_args__", ())
    options: dict[str, Any] = declared if isinstance(declared, dict) else {}
    args = () if isinstance(declared, dict) else tuple(declared)
    if args and isinstance(args[-1], dict):
        args, options = args[:-1], args[-1]
    cls.__table_args__ = (*args, *extra, options) if options else (*args, *extra)  # type: ignore[attr-defined]


def _declared(cls: type, columns: list[str]) -> bool:
    declared = cls.__dict__.get("__table_args__", ())
    items = () if isinstance(declared, dict) else tuple(declared)
    return any(
        isinstance(item, ForeignKeyConstraint) and list(item.column_keys) == columns
        for item in items
    )


class TenantOwned:
    """Columns every SBAM table has. Mix into a declarative base: `class X(TenantOwned, Base)`."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    created_by: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )
    row_version: Mapped[int] = mapped_column(
        Integer, CheckConstraint("row_version >= 1", name="row_version_positive")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Every tenant-owned table references an existing tenant (RESTRICT).

        Only for the real metadata: synthetic scratch bases in tests have no `tenants` table.
        """
        table = cls.__dict__.get("__tablename__")
        if table and getattr(cls, "metadata", None) is Base.metadata:
            # `__tenant_fk__ = False` is a reviewed opt-out (see test_scope_lineage exceptions).
            if getattr(cls, "__tenant_fk__", True) and not _declared(cls, ["tenant_id"]):
                _append_constraints(
                    cls,
                    (
                        ForeignKeyConstraint(
                            ["tenant_id"],
                            ["tenants.id"],
                            name=f"fk_{table}_tenant_id_tenants",
                            ondelete="RESTRICT",
                        ),
                    ),
                )
        super().__init_subclass__(**kwargs)

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:  # noqa: N805 - SQLAlchemy declared_attr
        # SQLAlchemy sets 1 on insert, adds `WHERE row_version = :loaded` to every UPDATE and
        # increments it; zero rows matched raises StaleDataError (→ StaleRowVersion, 412).
        return {"version_id_col": cls.row_version}


def scope_key(*, project: bool = True) -> UniqueConstraint:
    """Parent-side key for exact scoped composite references: (tenant[, project], id)."""
    return UniqueConstraint("tenant_id", *(("project_id",) if project else ()), "id")


def scoped_fk(
    table: str,
    column: str,
    parent: str,
    *,
    project: bool = True,
    ondelete: str | None = None,
    deferrable: bool | None = None,
    initially: str | None = None,
    use_alter: bool = False,
) -> ForeignKeyConstraint:
    """Exact tenant[/project] lineage: the child can only reference a parent in its own scope.

    Complements the child's scalar FK/uuid column. Name: fk_<table>_<column minus _id>_scope.
    MATCH SIMPLE: a NULL reference column (or NULL project_id) skips the check by design.
    """
    scope = ["tenant_id", *(["project_id"] if project else [])]
    return ForeignKeyConstraint(
        [*scope, column],
        [f"{parent}.{name}" for name in (*scope, "id")],
        name=f"fk_{table}_{column.removesuffix('_id')}_scope",
        ondelete=ondelete,
        deferrable=deferrable,
        initially=initially,
        use_alter=use_alter,
    )


class ProjectOwned(TenantOwned):
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Every project-owned table references (tenant_id, project_id) of an existing project.

        Added unless the model already declares that composite foreign key itself, and only for
        the real metadata (scratch test bases have no `projects` table).
        """
        table = cls.__dict__.get("__tablename__")
        if table and getattr(cls, "metadata", None) is Base.metadata:
            if not _declared(cls, ["tenant_id", "project_id"]):
                _append_constraints(
                    cls,
                    (
                        ForeignKeyConstraint(
                            ["tenant_id", "project_id"],
                            ["projects.tenant_id", "projects.id"],
                            name=f"fk_{table}_tenant_project",
                            ondelete="RESTRICT",
                        ),
                    ),
                )
        super().__init_subclass__(**kwargs)


def status_check(values: type[StrEnum] | Iterable[str], column: str = "status") -> CheckConstraint:
    """`CHECK (status IN (...))` from an enum or `state_machines.check_constraint_values(...)`."""
    allowed = [v.value for v in values] if isinstance(values, type) else list(values)
    quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in allowed)
    return CheckConstraint(f"{column} IN ({quoted})", name=f"{column}_valid")
