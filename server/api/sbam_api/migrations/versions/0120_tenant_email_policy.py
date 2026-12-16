# ruff: noqa: E501
"""Tenant email-domain policy tables (RED packet P1, migration 0120).

Revision ID: 0120_tenant_email_policy
Revises: 0119_project_domain_tags
Create Date: 2026-12-15

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

RED: new authority tables. Security authority, no generic tenant exposure (policy_catalog); written
only by the `bam_auth.email_policy_update_v1` routine on the routed path. Tables only: the routines,
their grants and the activation re-check live in `db/platform_email_policy_sql.py` and are installed
by `tenancy.provisioning.install_email_policy_authority` (migrations own tables, not routines).

Default for every existing tenant: NO row = mode `any` (no lock-out). `platform_email_policy` ships
EMPTY and is readable by tenant principals (domain and reason): keep `reason` generic. Number 0120 is final at merge (integration head was 0119, single head verified).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0120_tenant_email_policy"
down_revision: str | Sequence[str] | None = "0119_project_domain_tags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOMAIN = (
    "domain ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$' "
    "AND length(domain) <= 253 AND domain !~ '\\.[0-9]+$'"
)


def _tenant_columns() -> str:
    return """
	id UUID NOT NULL,
	tenant_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_by VARCHAR(255),
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	row_version INTEGER NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE,"""


def upgrade() -> None:
    op.execute(f"""
CREATE TABLE sbam.tenant_email_policy (
	mode VARCHAR(16) NOT NULL,{_tenant_columns()}
	CONSTRAINT ck_tenant_email_policy_row_version_positive CHECK (row_version >= 1),
	CONSTRAINT ck_tenant_email_policy_mode_valid CHECK (mode IN ('any','allowlist')),
	CONSTRAINT pk_tenant_email_policy PRIMARY KEY (id),
	CONSTRAINT uq_tenant_email_policy_tenant_id UNIQUE (tenant_id),
	CONSTRAINT fk_tenant_email_policy_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES sbam.tenants (id) ON DELETE RESTRICT
)
""")
    op.execute(
        "CREATE INDEX ix_tenant_email_policy_tenant_id ON sbam.tenant_email_policy (tenant_id)"
    )
    op.execute(f"""
CREATE TABLE sbam.tenant_email_domain (
	domain VARCHAR(253) NOT NULL,
	kind VARCHAR(16) NOT NULL,{_tenant_columns()}
	CONSTRAINT ck_tenant_email_domain_row_version_positive CHECK (row_version >= 1),
	CONSTRAINT ck_tenant_email_domain_domain_shape CHECK ({_DOMAIN}),
	CONSTRAINT ck_tenant_email_domain_kind_valid CHECK (kind IN ('public','company')),
	CONSTRAINT pk_tenant_email_domain PRIMARY KEY (id),
	CONSTRAINT uq_tenant_email_domain_tenant_id_domain UNIQUE (tenant_id, domain),
	CONSTRAINT fk_tenant_email_domain_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES sbam.tenants (id) ON DELETE RESTRICT
)
""")
    op.execute(
        "CREATE INDEX ix_tenant_email_domain_tenant_id ON sbam.tenant_email_domain (tenant_id)"
    )
    op.execute(f"""
CREATE TABLE sbam.platform_email_policy (
	domain VARCHAR(253) NOT NULL,
	reason VARCHAR(255),
	added_by VARCHAR(255),
	added_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT ck_platform_email_policy_domain_shape CHECK ({_DOMAIN}),
	CONSTRAINT pk_platform_email_policy PRIMARY KEY (domain)
)
""")


def downgrade() -> None:
    op.execute("DROP TABLE sbam.platform_email_policy")
    op.execute("DROP TABLE sbam.tenant_email_domain")
    op.execute("DROP TABLE sbam.tenant_email_policy")
