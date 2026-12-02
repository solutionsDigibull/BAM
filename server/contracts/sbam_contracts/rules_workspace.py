"""Admin Masters Rules workspace (#1350, epic #1356): lifecycle, review, hygiene and rule settings.

The UI team's BuLLM Masters prototype (`BuLLMind_Masters/src/rulesTemplate.ts`,
`rulesExtraData.ts`) keeps this in browser storage. These are the server contracts for it.

Rules worth knowing
  * Lifecycle is Draft -> Active -> Retired, mapped onto the stored `MasterStatus`: APPROVED is
    Active, RETIRED is Retired, everything else (PROPOSED, ILLUSTRATIVE) is a Draft. Only Active
    rules reach the pipeline (decision on #1356).
  * Family and category are derived from the rule's own text exactly as the prototype derives
    them, unless the rule carries an explicit `family` / `category`.
  * RBAC matrix, guardrails and costing tables are tenant-level documents (`RuleSettingKey`),
    replaced as a whole; a key with nothing saved answers with the prototype's defaults.
  * The helpers here are pure (no clock, no I/O): callers pass `today`.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.masters import MasterStatus, Text
from sbam_contracts.masters_v03 import RuleFamily, RulesPayloadV03, Short

# --- Pure helpers (ported from the prototype's rulesTemplate.ts) --------------------------------


class RuleLifecycle(StrEnum):
    DRAFT = "Draft"
    ACTIVE = "Active"
    RETIRED = "Retired"


def rule_lifecycle(status: MasterStatus) -> RuleLifecycle:
    """Draft / Active / Retired of a stored rule status (proposed and samples are drafts)."""
    if status == MasterStatus.APPROVED:
        return RuleLifecycle.ACTIVE
    if status == MasterStatus.RETIRED:
        return RuleLifecycle.RETIRED
    return RuleLifecycle.DRAFT


@dataclass(frozen=True)
class RuleText:
    name: str
    type: str
    desc: str
    shape: Literal["A", "B", "C"]


_SHAPE_A: Final = re.compile(r"^Rule\s*/\s*Type:\s*([^;]+);\s*Description:\s*([\s\S]*)$")
_SHAPE_B: Final = re.compile(r"^([^;]+);\s*([\s\S]+)$")
_SHAPE_C: Final = re.compile(r"^Rule\s*/\s*Type:\s*([\s\S]*)$")
_RULE_TYPE_PREFIX: Final = re.compile(r"^Rule\s*/\s*Type:")


def parse_rule_text(text: str) -> RuleText:
    """Name, type and description of the `Rule / Type / Description` cell (three shapes).

    A: `Rule / Type: RBAC / Policy; Description: ...`   B: `Material Pricing · Calculation; ...`
    C: `Rule / Type: <free text>; <rest>` (no Description marker).
    """
    a = _SHAPE_A.match(text)
    if a:
        return RuleText(a.group(2).strip(), a.group(1).strip(), a.group(2).strip(), "A")
    b = _SHAPE_B.match(text)
    if b and not _RULE_TYPE_PREFIX.match(text):
        head = b.group(1)
        return RuleText(head.strip(), head.split("·")[-1].strip(), b.group(2).strip(), "B")
    c = _SHAPE_C.match(text)
    if c:
        rest = c.group(1)
        i = rest.find(";")
        head = (rest if i < 0 else rest[:i]).strip()
        return RuleText(head, "", "" if i < 0 else rest[i + 1 :].strip(), "C")
    return RuleText(text, "", "", "C")


_TYPE_TO_FAMILY: Final[dict[str, RuleFamily]] = {
    "policy": RuleFamily.POLICY_AND_ACCESS,
    "policy test case": RuleFamily.POLICY_AND_ACCESS,
    "validation": RuleFamily.VALIDATION,
    "prompt": RuleFamily.RUNTIME,
    "estimation": RuleFamily.BUSINESS,
    "calculation": RuleFamily.BUSINESS,
    "decision/routing": RuleFamily.BUSINESS,
    "optimization": RuleFamily.OPTIMIZATION,
}
# Seed rows whose type cell does not follow the shapes; their family and category are read from
# the row's own content (the prototype's ROW_OVERRIDES).
_ROW_OVERRIDES: Final[dict[str, tuple[RuleFamily, str]]] = {
    "RULE-DOMAIN-PCBA-COSTING": (RuleFamily.BUSINESS, "PCBA costing"),
    "RULE-POLICY-BOM": (RuleFamily.BUSINESS, "BOM scrub"),
    "RULE-POLICY-OFFER": (RuleFamily.BUSINESS, "Offer conversion"),
    "RULE-POLICY-EXCESS": (RuleFamily.BUSINESS, "Excess inventory"),
    "RULE-POLICY-REPORT-02": (RuleFamily.BUSINESS, "Analytics and NRE"),
    "RULE-POLICY-CORE": (RuleFamily.BUSINESS, "Manufacturing core"),
    "RULE-CHECKLIST-BOM-VALIDATION": (RuleFamily.VALIDATION, "BOM validation"),
    "RULE-POLICY-QUOTE-APPROVAL": (RuleFamily.POLICY_AND_ACCESS, "Quote approval"),
}


def rule_family(rule: RulesPayloadV03) -> RuleFamily:
    """The rule's own `family`, else the seed override, else its type's last segment."""
    if rule.family:
        return RuleFamily(rule.family)
    override = _ROW_OVERRIDES.get(rule.rule_id.strip().upper())
    if override:
        return override[0]
    last = parse_rule_text(rule.rule_type_description).type.split("/")[-1].strip().lower()
    return _TYPE_TO_FAMILY.get(last, RuleFamily.BUSINESS)


def rule_category(rule: RulesPayloadV03) -> str:
    """The rule's own `category`, else the seed override, else the type path / name prefix."""
    if rule.category:
        return rule.category
    override = _ROW_OVERRIDES.get(rule.rule_id.strip().upper())
    if override:
        return override[1]
    parsed = parse_rule_text(rule.rule_type_description)
    if parsed.shape == "B":
        return parsed.name.split("·")[0].strip() or "General"
    parts = [p.strip() for p in parsed.type.split("/") if p.strip()]
    return " / ".join(parts[:-1]) or "General"


_OWNER: Final = re.compile(r"^([^:]*owner):\s*(.*)$", re.IGNORECASE)
_VERSION: Final = re.compile(r"^version:\s*(.*)$", re.IGNORECASE)
_VERSION_NUMBER: Final = re.compile(r"^(version:\s*[^\d]*?)(\d+)$", re.IGNORECASE)


def parse_owner_version(text: str) -> tuple[str, str]:
    """(owner, version) of an `Owner: X; Version: v1` cell; blank when absent."""
    owner = version = ""
    for seg in (s.strip() for s in text.split(";")):
        if not seg:
            continue
        o = _OWNER.match(seg)
        if o:
            owner = o.group(2).strip()
            continue
        v = _VERSION.match(seg)
        if v:
            version = v.group(1).strip()
    return owner, version


def bump_owner_version(text: str) -> str:
    """Every edit is a new version: bump the trailing number (draft-1 -> draft-2); a cell with no
    version gains `Version: v2`. The owner wording is kept as written."""
    out: list[str] = []
    saw_version = False
    for seg in (s.strip() for s in text.split(";")):
        if not seg:
            continue
        v = _VERSION_NUMBER.match(seg)
        if v:
            out.append(f"{v.group(1)}{int(v.group(2)) + 1}")
            saw_version = True
            continue
        out.append(seg)
    if not saw_version:
        out.append("Version: v2")
    return "; ".join(out)


_STOP: Final = frozenset(
    "the a an of for and or to in on with per be is are it its this that from by at as no not any "
    "all each when if then only must".split()
)
DUPLICATE_THRESHOLD: Final = 0.8


def sim_tokens(text: str) -> frozenset[str]:
    """Lower-case words (letters, digits, %) without stop words: the duplicate test's tokens."""
    words = re.sub(r"[^a-z0-9%\s]", " ", text.lower()).split()
    return frozenset(w for w in words if w not in _STOP)


def similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard similarity of two token sets (0 when either is empty)."""
    if not a or not b:
        return 0.0
    shared = len(a & b)
    return shared / (len(a) + len(b) - shared)


def rule_sim_text(rule: RulesPayloadV03) -> str:
    """The text two rules are compared on: type, name, description and stop condition."""
    p = parse_rule_text(rule.rule_type_description)
    return f"{p.type} {p.name} {p.desc} {rule.stop_review_condition}"


REVIEW_SOON_DAYS: Final = 30


class ReviewState(StrEnum):
    NONE = "none"  # no (valid) review date
    OK = "ok"
    DUE_SOON = "due_soon"  # within 30 days, today included
    OVERDUE = "overdue"


def review_state(review_date: str, today: date) -> tuple[ReviewState, int | None]:
    """The review date's state and the days left (negative when overdue)."""
    try:
        due = date.fromisoformat(review_date)
    except ValueError:
        return ReviewState.NONE, None
    days = (due - today).days
    if days < 0:
        return ReviewState.OVERDUE, days
    if days <= REVIEW_SOON_DAYS:
        return ReviewState.DUE_SOON, days
    return ReviewState.OK, days


# --- API shapes: lifecycle, history, review, hygiene ---------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Reason = Annotated[str, Field(strict=True, min_length=1, max_length=2_000, pattern=r"\S")]
RuleId = Annotated[str, Field(strict=True, min_length=1, max_length=200, pattern=r"\S")]


class RuleRejectRequest(_Strict):
    """`POST /admin/rules/{id}/reject`: a rejected rule is Retired with this reason."""

    reason: Reason


class RuleMergeRequest(_Strict):
    """`POST /admin/rules/{id}/merge`: the draft is retired as merged into `into`."""

    into: RuleId


class DuplicateDismissRequest(_Strict):
    """`POST /admin/rules/duplicates/dismiss`: keep both rules of a near-duplicate pair."""

    a: RuleId
    b: RuleId


class RuleSummary(_Strict):
    """A rule as the Rules workspace lists it (derived fields computed by the server).

    `entry_id` and `version` address the master entry (approve/reject, If-Match via its GET)."""

    entry_id: uuid.UUID
    project_id: uuid.UUID | None = None  # None: a tenant-level rule
    version: Annotated[int, Field(ge=1)]
    stable_id: Short
    name: Text
    lifecycle: RuleLifecycle
    family: RuleFamily
    category: Short
    owner: Text = ""
    version_label: Short = ""  # the Owner / version cell's version, e.g. draft-2
    used_by: list[Short] = []  # skill ids from `Skill ref`
    review_state: ReviewState = ReviewState.NONE
    review_days: int | None = None


class RuleHistoryEntry(_Strict):
    version: Annotated[int, Field(ge=1)]
    at: str  # ISO 8601
    by: Short = ""
    lifecycle: RuleLifecycle
    note: Text = ""


class RuleHistory(_Strict):
    stable_id: Short
    entries: list[RuleHistoryEntry]  # newest first


class DuplicateCandidate(_Strict):
    stable_id: Short
    name: Text
    similarity: Annotated[float, Field(ge=0, le=1)]


class ReviewItem(_Strict):
    rule: RuleSummary
    duplicates: list[DuplicateCandidate] = []
    has_source: bool
    has_review_date: bool


class RuleReview(_Strict):
    """`GET /admin/rules/review`: the drafts waiting for a decision, oldest first."""

    items: list[ReviewItem]


class DuplicatePair(_Strict):
    a: Short
    b: Short
    similarity: Annotated[float, Field(ge=0, le=1)]


class DanglingRef(_Strict):
    stable_id: Short  # the rule
    kind: Literal["skill", "organization"]
    ref: Short  # the id it names that no master holds


class RuleHygiene(_Strict):
    """`GET /admin/rules/hygiene`: the four Hygiene lists, plus references to nothing."""

    due_for_review: list[RuleSummary]
    duplicates: list[DuplicatePair]
    never_used: list[RuleSummary]
    no_source_or_owner: list[RuleSummary]
    dangling: list[DanglingRef] = []


class RuleCounts(_Strict):
    """`GET /admin/rules/counts`: the nav badge and the status chips."""

    draft: Annotated[int, Field(ge=0)]
    active: Annotated[int, Field(ge=0)]
    retired: Annotated[int, Field(ge=0)]
    hygiene_issues: Annotated[int, Field(ge=0)]


# --- Rule settings: RBAC matrix, guardrails, costing (tenant-level documents) -------------------


class RuleSettingKey(StrEnum):
    RBAC_MATRIX = "rbac_matrix"
    GUARDRAILS = "guardrails"
    GUARDRAIL_LISTS = "guardrail_lists"
    COSTING_TABLES = "costing_tables"


class RbacCell(StrEnum):
    YES = "yes"
    LIMITED = "limited"
    NO = "no"


RBAC_ROLES: Final = (
    "End User / Subordinate",
    "Power User / Senior Engineer",
    "Manager / Line Lead",
    "Security / Compliance Officer",
    "System Admin / IT Ops",
    "CISO / Chief Compliance",
    "CEO / Business Head",
    "External Auditor (time-bound)",
)
RBAC_GROUPS: Final = (
    ("Prompts", ("Unchecked AI", "Submit prompts", "Own history", "Team prompts")),
    ("Approval", ("Req. approval", "Approve / reject", "Appr. queue", "Override")),
    ("Reports & policy", ("Audit export", "Org analytics", "Detail logs", "Policy data")),
)
RBAC_CAPABILITIES: Final = tuple(cap for _, caps in RBAC_GROUPS for cap in caps)


class RbacMatrix(_Strict):
    """Roles x capabilities, one cell each: yes / limited / no. Overrides never bypass hard
    blocks such as the PII detector."""

    cells: Annotated[
        list[Annotated[list[RbacCell], Field(min_length=12, max_length=12)]],
        Field(min_length=8, max_length=8),
    ]


def _rbac(rows: tuple[str, ...]) -> RbacMatrix:
    marks = {"Y": RbacCell.YES, "L": RbacCell.LIMITED, "N": RbacCell.NO}
    return RbacMatrix(cells=[[marks[c] for c in row] for row in rows])


RBAC_DEFAULT: Final = _rbac(
    (
        "NYYNYNNNNNNN",
        "NYYYYNNNNNNN",
        "NYYYYYYLLYNN",
        "NYYYYYYYYYYY",
        "NNNNYNNNYYYN",
        "NNYYYYYYYYYL",
        "NNYYNNNNNYNN",
        "NNNYYNNNYYYN",
    )
)


class GuardrailType(StrEnum):
    MASK_SPECIFIC_WORDS = "Mask Specific Words"
    ABUSIVE_WORDS = "Abusive Words"


class GuardrailAction(StrEnum):
    BLOCK_PROMPT = "Block Prompt"
    REDACT = "Redact"
    WARN_USER = "Warn User"
    SEND_NOTIFICATION = "Send Notification"


class Guardrail(_Strict):
    id: Short
    name: Short
    priority: Annotated[int, Field(ge=0, le=100)]
    status: Short = "Active"
    type: GuardrailType
    action: GuardrailAction
    keywords: Text = ""  # comma-separated words or phrases


MAX_GUARDRAILS: Final = 500


class Guardrails(_Strict):
    items: Annotated[list[Guardrail], Field(max_length=MAX_GUARDRAILS)]

    @model_validator(mode="after")
    def _unique_ids(self) -> "Guardrails":
        ids = [g.id for g in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("guardrail ids must be unique")
        return self


def _g(
    id_: int, name: str, priority: int, kind: GuardrailType, action: GuardrailAction, kw: str
) -> Guardrail:
    return Guardrail(
        id=str(id_), name=name, priority=priority, type=kind, action=action, keywords=kw
    )


_M, _A = GuardrailType.MASK_SPECIFIC_WORDS, GuardrailType.ABUSIVE_WORDS
_BLOCK, _REDACT = GuardrailAction.BLOCK_PROMPT, GuardrailAction.REDACT
_WARN, _NOTIFY = GuardrailAction.WARN_USER, GuardrailAction.SEND_NOTIFICATION
GUARDRAILS_DEFAULT: Final = Guardrails(
    items=[
        _g(1, "Block Competitor Names", 50, _M, _BLOCK, "CompetX, RivalCorp"),
        _g(2, "Redact Internal Codes", 95, _M, _REDACT, "ALPHA-MKT, BETA-CAMP"),
        _g(3, "Block Credit Info", 90, _M, _BLOCK, "card number, CVV"),
        _g(4, "Warn External Emails", 85, _M, _WARN, "@gmail.com, @yahoo.com"),
        _g(6, "Redact Client Names", 75, _M, _REDACT, "ClientA, ClientB"),
        _g(7, "Block Passwords", 95, _M, _BLOCK, "password:, pwd:"),
        _g(8, "Warn Urgency Spam", 70, _A, _NOTIFY, "URGENT!!!, ACT NOW"),
        _g(9, "Block SSN", 100, _M, _BLOCK, "SSN:, social security"),
        _g(10, "Redact Campaign Codes", 65, _M, _REDACT, "CAMP2024, PROMO2024"),
        _g(11, "Block API Keys", 100, _M, _BLOCK, "api_key, secret_key"),
        _g(12, "Warn ALL CAPS", 60, _A, _NOTIFY, "SHOUTING, ALL CAPS"),
        _g(13, "Block Personal Addresses", 85, _M, _BLOCK, "home address:, lives at"),
        _g(14, "Redact Revenue Info", 70, _M, _REDACT, "revenue $, profit $"),
    ]
)

GUARDRAIL_LIST_NAMES: Final = (
    "Templates",
    "Negative Words",
    "Financial Keywords",
    "Fortune 500",
    "Customer list",
    "Supplier list",
    "PII/Secrets",
    "HR Policy",
    "IT Policy",
)
MAX_LIST_WORDS: Final = 5_000


class GuardrailLists(_Strict):
    """Editable keyword lists per Guardrails chip (`GUARDRAIL_LIST_NAMES`)."""

    lists: dict[
        Literal[
            "Templates",
            "Negative Words",
            "Financial Keywords",
            "Fortune 500",
            "Customer list",
            "Supplier list",
            "PII/Secrets",
            "HR Policy",
            "IT Policy",
        ],
        Annotated[list[Short], Field(max_length=MAX_LIST_WORDS)],
    ] = {}


GUARDRAIL_LISTS_DEFAULT: Final = GuardrailLists()

COST_AREAS: Final = ("Box Build", "PCB", "Components", "DFM", "QA", "NRE", "FAI", "Packaging")
MAX_COST_COLUMNS: Final = 32
MAX_COST_ROWS: Final = 1_000


class CostTable(_Strict):
    cols: Annotated[list[Short], Field(max_length=MAX_COST_COLUMNS)] = []
    rows: Annotated[list[list[Text]], Field(max_length=MAX_COST_ROWS)] = []

    @model_validator(mode="after")
    def _rectangular(self) -> "CostTable":
        for index, row in enumerate(self.rows):
            if len(row) != len(self.cols):
                raise ValueError(f"row {index + 1} has {len(row)} cells; expected {len(self.cols)}")
        return self


class CostingTables(_Strict):
    """One editable table per costing area (Premium; always on for now, decision on #1356)."""

    areas: dict[
        Literal["Box Build", "PCB", "Components", "DFM", "QA", "NRE", "FAI", "Packaging"],
        CostTable,
    ]

    @model_validator(mode="after")
    def _every_area(self) -> "CostingTables":
        missing = [a for a in COST_AREAS if a not in self.areas]
        if missing:
            raise ValueError(f"missing costing areas: {', '.join(missing)}")
        return self


COSTING_DEFAULT: Final = CostingTables(
    areas={
        "Box Build": CostTable(
            cols=[
                "Assembly Class",
                "Enclosure Complexity",
                "Manual Labor (mins)",
                "Torque & Testing",
                "Base Labor Rate ($/hr)",
            ],
            rows=[
                [
                    "BB-SIMPLE",
                    "Low (1-5 screws, snap-fit)",
                    "8.5 mins",
                    "Visual inspection",
                    "$32.00",
                ],
                [
                    "BB-MEDIUM",
                    "Medium (internal harness, gasket)",
                    "22.0 mins",
                    "Torque check (1.2 Nm)",
                    "$38.00",
                ],
                [
                    "BB-HIGH",
                    "High (IP67 waterproof, potting)",
                    "55.0 mins",
                    "Pressure & leak test",
                    "$45.00",
                ],
            ],
        ),
        "PCB": CostTable(),
        "Components": CostTable(),
        "DFM": CostTable(),
        "QA": CostTable(),
        "NRE": CostTable(
            cols=[
                "NRE Type",
                "Charge Category",
                "Default Rate ($)",
                "Waived At Volume",
                "Approval Level",
            ]
        ),
        "FAI": CostTable(),
        "Packaging": CostTable(),
    }
)

RuleSettingDoc = RbacMatrix | Guardrails | GuardrailLists | CostingTables

SETTING_MODELS: Final[dict[RuleSettingKey, type[RuleSettingDoc]]] = {
    RuleSettingKey.RBAC_MATRIX: RbacMatrix,
    RuleSettingKey.GUARDRAILS: Guardrails,
    RuleSettingKey.GUARDRAIL_LISTS: GuardrailLists,
    RuleSettingKey.COSTING_TABLES: CostingTables,
}
SETTING_DEFAULTS: Final[dict[RuleSettingKey, RuleSettingDoc]] = {
    RuleSettingKey.RBAC_MATRIX: RBAC_DEFAULT,
    RuleSettingKey.GUARDRAILS: GUARDRAILS_DEFAULT,
    RuleSettingKey.GUARDRAIL_LISTS: GUARDRAIL_LISTS_DEFAULT,
    RuleSettingKey.COSTING_TABLES: COSTING_DEFAULT,
}


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/rules_workspace/`."""
    models: dict[str, type[BaseModel]] = {
        "rule_reject_request": RuleRejectRequest,
        "rule_merge_request": RuleMergeRequest,
        "duplicate_dismiss_request": DuplicateDismissRequest,
        "rule_summary": RuleSummary,
        "rule_history": RuleHistory,
        "rule_review": RuleReview,
        "rule_hygiene": RuleHygiene,
        "rule_counts": RuleCounts,
        "rbac_matrix": RbacMatrix,
        "guardrails": Guardrails,
        "guardrail_lists": GuardrailLists,
        "costing_tables": CostingTables,
    }
    return {
        stem: contract_schema(model, f"rules_workspace/{stem}") for stem, model in models.items()
    }
