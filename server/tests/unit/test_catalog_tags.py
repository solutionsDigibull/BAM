"""Catalog domain tags: a project's snapshot pins its domain's entries, General and untagged ones,
never another domain's; Organization is never tag-scoped; no project tags = the whole catalog."""

import uuid

from sbam_api.masters.snapshot import Candidate, resolve
from sbam_contracts.masters_v03 import fits_domain, tags_of

PROJECT = uuid.uuid4()


def cand(mtype: str, sid: str, tags: str) -> Candidate:
    payload = {"tags": tags} if mtype != "ORGANIZATION" else {"org_id": sid}
    if mtype == "RULES":
        payload |= {"rule_id": sid}
    elif mtype == "SKILLS":
        payload |= {"skill_id": sid}
    elif mtype == "TOOLING":
        payload |= {"tooling_id": sid}
    return Candidate(uuid.uuid4(), None, mtype, sid, "APPROVED", 1, payload)


CATALOG = [
    cand("RULES", "RULE-EDU-GRADE", "Education"),
    cand("RULES", "RULE-CRM-CONSENT", "Marketing, CRM"),
    cand("RULES", "RULE-GEN-AUDIT", "General"),
    cand("RULES", "RULE-OLD", ""),
    cand("SKILLS", "SK-MFG-COSTING", "Manufacturing"),
    cand("TOOLING", "TOOL-EDU-LMS", "Education, General"),
    cand("ORGANIZATION", "ORG-CRM-01", ""),
]


def ids(tags: list[str]) -> set[str]:
    return {e.stable_id for e in resolve(PROJECT, CATALOG, tags)}


def test_project_sees_its_domain_general_and_untagged() -> None:
    assert ids(["Education"]) == {
        "RULE-EDU-GRADE",
        "RULE-GEN-AUDIT",
        "RULE-OLD",
        "TOOL-EDU-LMS",
        "ORG-CRM-01",
    }
    assert "RULE-CRM-CONSENT" not in ids(["Education"])  # the distractor seen in the LMS baseline
    assert ids(["crm"]) >= {"RULE-CRM-CONSENT", "RULE-GEN-AUDIT"} and "RULE-EDU-GRADE" not in ids(
        ["crm"]
    )


def test_no_project_tags_is_the_whole_catalog() -> None:
    assert ids([]) == {c.stable_id for c in CATALOG}


def test_tag_parsing() -> None:
    assert tags_of({"tags": " Marketing ,CRM, "}) == {"marketing", "crm"}
    assert fits_domain({"tags": ""}, ["Education"]) and not fits_domain(
        {"tags": "Manufacturing"}, ["Education"]
    )
