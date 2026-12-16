"""Grounding checks for a generated SOW (#1300 follow-up): what the model may not invent.

A SOW the client signs states targets and names roles. The model was seen writing targets no
document states ("from 85% to 98% efficiency", "95% accuracy") and a role no document names
("Quality Supervisor"), whatever the prompt said. These checks run with the citation checks, so a
failure is re-asked with its code like any other, and the model either uses the documents' figure
or name, or moves the question to the open points.

- UNGROUNDED_NUMBER: a number in the objective, a constraint, an acceptance criterion or a feature's
  success criteria appears in no text the call was given (passages, entities, masters, the goal or
  the hint). A percentage must appear as a percentage ("98%" is not grounded by a table's 98).
  0, 1, 0% and 100% are exempt: "zero defects", "1 batch", "every part".
- UNGROUNDED_ROLE: a role in users_authority whose words appear as a phrase, in order, in no passage
  or entity line ("quality supervisor" is not grounded by "the supervisor and quality engineer").
  A department in brackets and filler words ("dept", "the") are not part of the name.

Only codes, paths and the number itself go into a re-ask, never document text (E1.21).
"""

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Final

from sbam_contracts.sow import FeatureItem, SowDocument

from sbam_workers.llm.reask import CODE_HINTS

SOURCE_BLOCKS: Final = ("chunks", "entities", "masters", "goal", "hint", "answers")
EXEMPT_NUMBERS: Final = frozenset({"0", "1", "0%", "100%"})
# a number not glued to a letter or another number: `2.7`, `95`, `2500`; not `C36`, not `c12`.
# A percentage keeps its sign.
# "1.5 percent" / "1.5 per cent" / "1.5 pct" equal "1.5%": documents spell it out.
_NUMBER = re.compile(
    r"(?<![\w.])(\d+(?:[.,]\d+)?)(?![\w])(\s?%|\s?(?:percent|per\s?cent|pct)\b)?", re.I
)
_WORD = re.compile(r"[a-z]{3,}")
ROLE_FILLER: Final = frozenset({"the", "and", "for", "dept", "department", "team", "section"})


def _norm(number: str) -> str:
    n = number.replace(",", ".")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n.lstrip("0") or "0"


def numbers_in(text: str) -> set[str]:
    """Each number in `text`, a percentage as `<n>%`."""
    return {_norm(n) + ("%" if pct else "") for n, pct in _NUMBER.findall(text)}


def source_text(blocks: Mapping[str, str], extra: Iterable[str] = ()) -> str:
    return "\n".join([*(blocks.get(k, "") for k in SOURCE_BLOCKS), *extra])


def number_errors(fields: Iterable[tuple[str, str]], source: str) -> list[str]:
    known = numbers_in(source) | EXEMPT_NUMBERS
    why = CODE_HINTS["UNGROUNDED_NUMBER"]
    errors: list[str] = []
    for path, text in fields:
        for n in sorted(numbers_in(text) - known):
            errors.append(f"{path}: UNGROUNDED_NUMBER {n} ({why})")
    return errors


def _role_text(blocks: Mapping[str, str]) -> str:
    """Each passage, entity line and master line as its lower-case words, one per row. The masters
    count: the Organization master's `employees_roles` (and a rule's owner) are the tenant's own
    names for its people, and documents often name none, while a SOW needs at least one role."""
    rows = [
        *blocks.get("answers", "").splitlines(),  # roles the FDE named
        *blocks.get("chunks", "").split("\n\n"),
        *blocks.get("entities", "").splitlines(),
        *blocks.get("masters", "").splitlines(),
    ]
    return "\n".join(" ".join(_WORD.findall(r.lower())) for r in rows)


def role_errors(roles: Iterable[tuple[str, str]], blocks: Mapping[str, str]) -> list[str]:
    text = _role_text(blocks)
    why = CODE_HINTS["UNGROUNDED_ROLE"]
    errors: list[str] = []
    for path, role in roles:
        name = re.sub(r"\([^)]*\)", " ", role.lower())  # "(Quality Assurance dept)" qualifies
        words = [w for w in _WORD.findall(name) if w not in ROLE_FILLER]
        phrase = r"\b" + " ".join(map(re.escape, words)) + r"\b"
        if words and not re.search(phrase, text):
            errors.append(f"{path}: UNGROUNDED_ROLE ({why})")
    return errors


def feature_number_fields(
    features: Iterable[FeatureItem], prefix: str = "features"
) -> list[tuple[str, str]]:
    return [
        (f"{prefix}.{i}.success_criteria.{j}", text)
        for i, f in enumerate(features)
        for j, text in enumerate(f.success_criteria)
    ]


def check_grounding(blocks: Mapping[str, str]) -> Callable[[SowDocument], tuple[str, ...]]:
    """The grounding errors of a whole SowDocument against the blocks its call was given."""
    source = source_text(blocks)

    def check(doc: SowDocument) -> tuple[str, ...]:
        fields = [("overview.objective", doc.overview.objective)]
        fields += [
            (f"rules_constraints.constraints.{i}", t)
            for i, t in enumerate(doc.rules_constraints.constraints)
        ]
        fields += [
            (f"deliverables_acceptance.acceptance_criteria.{i}", t)
            for i, t in enumerate(doc.deliverables_acceptance.acceptance_criteria)
        ]
        fields += feature_number_fields(doc.features)
        roles = [
            (f"users_authority.roles.{i}.role", r.role)
            for i, r in enumerate(doc.users_authority.roles)
        ]
        return tuple(dict.fromkeys([*number_errors(fields, source), *role_errors(roles, blocks)]))

    return check
