"""E14.6 (#134): the read views behind the certification tree, versions, lineage and diff.

`GET W/certification`, `GET W/versions/{v}` and `GET W/versions/{v}/diff/{other}` on the freeze
harness of test_e14_4_freeze_api.py (a certified Workflow, frozen as #132 leaves it). Every value
asserted is one the server stored; IDOR: another tenant, an unassigned FDE and unknown ids get 404.
"""

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import test_e14_4_freeze_api as base
import test_wg18_commit_api as wg18
from sbam_api.isatvon.models import SubSkill
from sbam_api.versioning.models import WorkflowVersionRow
from sqlalchemy import select
from test_auth import FDE_A2, TENANT_B, problem
from test_project_workspace import Harness
from test_wg16_connections_api import WORKFLOW

h = wg18.h  # the fixtures of the freeze harness
freeze_harness = base.hv
freeze, prepared = base.freeze, base.prepared

W = "/projects/{project}/workflows/" + str(WORKFLOW)


@pytest.fixture
def hv(freeze_harness: Harness) -> Iterator[Harness]:
    """The freeze harness plus the lineage tables (SOW and knowledge versions, documents)."""
    from sbam_api.ingest.models import Document, DocumentVersion
    from sbam_api.knowledge.models import KnowledgeVersion
    from sbam_api.sow.models import SowVersion

    bind = freeze_harness.sessions.kw["bind"]
    for table in (Document, DocumentVersion, KnowledgeVersion, SowVersion):
        table.__table__.create(bind, checkfirst=True)  # type: ignore[attr-defined]
    yield freeze_harness


def get(harness: Harness, tail: str, token: str | None = None) -> Any:
    return harness.call("GET", W.format(project=harness.project) + tail, token or harness.fde())


def test_e14_6_t01_the_tree_of_a_frozen_workflow_is_certified_with_server_hashes(
    hv: Harness,
) -> None:
    freeze(hv, prepared(hv))
    res = get(hv, "/certification")
    assert res.status_code == 200, res.text
    tree = res.json()
    root = tree["root"]
    assert root["kind"] == "WORKFLOW" and root["certified"] is True and root["pending"] == []
    [macro] = root["children"]
    assert macro["kind"] == "MACRO_SKILL" and macro["certified"] is True and macro["pending"] == []
    [sub] = macro["children"]
    assert sub["kind"] == "SUB_SKILL" and sub["certified"] is True
    assert sub["content_sha256"].startswith("sha256:") and sub["certification_id"]
    assert sub["evidence"] is not None  # the ids the certificate stored (the harness stores few)
    assert sub["reused_from_version"] is None  # earned by its own gates, not reused


def test_e14_6_t07_a_child_not_certified_keeps_its_macro_and_the_workflow_pending(
    hv: Harness,
) -> None:
    prepared(hv)
    with hv.sessions() as s:
        sub = s.scalars(select(SubSkill)).one()
        sub.state = "BUILDING"
        s.commit()
        name = sub.skill_id
    root = get(hv, "/certification").json()["root"]
    [macro] = root["children"]
    assert macro["certified"] is False and macro["pending"] == [name]
    assert root["certified"] is False and root["pending"] == [macro["name"]]
    assert macro["children"][0]["certified"] is False
    assert macro["children"][0]["content_sha256"] is None  # never shown as certified


def test_e14_6_t04_a_version_shows_its_sub_skills_and_its_lineage(hv: Harness) -> None:
    freeze(hv, prepared(hv))
    res = get(hv, "/versions/1.0.0")
    assert res.status_code == 200, res.text
    body = res.json()
    with hv.sessions() as s:
        row = s.scalars(select(WorkflowVersionRow)).one()
    assert body["version"]["version"] == "1.0.0" and body["version"]["superseded"] is False
    assert [s["skill_id"] for s in body["skills"]] and body["skills"][0]["bundle_sha256"]
    lineage = body["lineage"]
    assert lineage["sow_version_id"] == str(row.sow_version_id)
    assert lineage["workflow_manifest_id"] == str(row.workflow_manifest_id)
    assert lineage["manifest_sha256"]
    assert lineage["export"] is None  # nothing exported yet


def test_e14_6_t03_a_version_compared_with_itself_has_no_change(hv: Harness) -> None:
    freeze(hv, prepared(hv))
    res = get(hv, "/versions/1.0.0/diff/1.0.0")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["changed"] == [] and body["unchanged"] >= 1
    assert body["from_version"] == body["to_version"] == "1.0.0"


def test_e14_6_unknown_versions_are_404(hv: Harness) -> None:
    freeze(hv, prepared(hv))
    problem(get(hv, "/versions/9.0.0"), 404, "NOT_FOUND")
    problem(get(hv, "/versions/1.0.0/diff/9.0.0"), 404, "NOT_FOUND")


def test_e14_6_idor_other_tenant_unassigned_and_foreign_ids_get_404(hv: Harness) -> None:
    freeze(hv, prepared(hv))
    other = hv.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    unassigned = hv.realm.token(FDE_A2)
    for token in (other, unassigned):
        for tail in ("/certification", "/versions/1.0.0", "/versions/1.0.0/diff/1.0.0"):
            problem(get(hv, tail, token), 404, "NOT_FOUND")
    foreign = f"/projects/{hv.project}/workflows/00000000-0000-4000-8000-000000000009"
    problem(hv.call("GET", foreign + "/certification", hv.fde()), 404, "NOT_FOUND")
