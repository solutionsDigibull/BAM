"""Published migration ids are immutable: a database migrated by upstream `dev` must upgrade to our head.

Upstream `dev` ends at `0107_code_attempt_manifest_fk`; our local revisions chain on top of it (never beside it), so
`alembic upgrade head` from an upstream-migrated database is a plain non-destructive upgrade. Verified on PostgreSQL
(fresh install, upstream-at-0107 and old-baseline-at-0115 all converge to an identical schema; see
docs/security/migration-compatibility.md).
"""

from pathlib import Path

from alembic.script import ScriptDirectory
from sbam_api.db.migrate import config

PUBLISHED_UPSTREAM_TAIL = (
    "0104_central_authority_cutover",
    "0105_auth_invalidation_horizon",
    "0106_job_run_authority",
    "0107_code_attempt_manifest_fk",
)


def test_single_head_and_upstream_history_is_an_ancestor_of_it() -> None:
    script = ScriptDirectory.from_config(config())
    heads = script.get_heads()
    assert len(heads) == 1
    ancestry = [r.revision for r in script.walk_revisions(base="base", head=heads[0])]
    for revision in PUBLISHED_UPSTREAM_TAIL:
        assert revision in ancestry, f"published revision {revision} must stay in the history"
    assert (
        script.get_revision("0107_code_attempt_manifest_fk").down_revision
        == "0106_job_run_authority"
    )


def test_revision_number_matches_file_number() -> None:
    script = ScriptDirectory.from_config(config())
    for rev in script.walk_revisions():
        assert Path(rev.path).stem[:4] == rev.revision[:4], rev.path
