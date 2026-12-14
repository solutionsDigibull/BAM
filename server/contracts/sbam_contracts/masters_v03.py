"""Admin masters contract, "Masters 0.3": the manager-approved Admin Masters UI (ADR 0029, #780).

The column sets are the approved workbook's own (`Admin_Masters/src/workbook.json`), in its order,
with its row-3 descriptions. Since #781 this is the stored layout; BAM 0.2
(`sbam_contracts.masters`) stays only as the source of the data migration and for the frozen
Filetype rows.

Rules worth knowing
  * Payload keys are the approved headers in snake case. `COLUMNS` maps each key to its exact
    header and description, so the client shows the header text and tooltip verbatim.
  * Each master has an id column (`Org ID`, `Rule ID`, ...). It is the stable id, upper-cased. A
    blank id means the server assigns the next one with `id_prefix` (#782).
  * Rules carry editor fields that are not workbook columns: `applies_to`, `fde_use`, `client_use`,
    `acts_on` and `prompts` (one system prompt, a bounded list of micro prompts).
  * Rule-to-organisation and rule-to-skill links are parsed from the rule's own cells
    (`rule_org_ids`, `rule_skill_refs`), exactly as the approved UI reads them, so there is one
    source of truth and nothing to keep in sync.
  * Status lives in a workbook column on Rules and Tools only (`record_status`); its leading word
    maps onto `MasterStatus` (`status_of`). The other masters keep their entry's status.
  * `legacy_0_2` holds the BAM 0.2 values that have no 0.3 column, so the migration loses nothing.
  * Template lists (Employees, Customers, Assets, Systems) are not masters: a list is replaced as
    a whole by an upload and never lands in a master tab.
"""

import re
import unicodedata
from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.masters import MasterStatus, MasterType, Text

STRUCTURE_VERSION: Final = "Masters 0.3"
MAX_MICRO_PROMPTS: Final = 50
MAX_LIST_COLUMNS: Final = 64
MAX_LIST_ROWS: Final = 20_000
MAX_BULK_ROWS: Final = 5_000

Short = Annotated[str, Field(strict=True, max_length=200)]

# Unicode dashes and minus signs that look like "-" (hyphen, no-break hyphen, figure dash, en/em
# dash, horizontal bar, minus sign, small and fullwidth hyphen-minus). Written as code points.
_DASHES: Final = {
    c: "-" for c in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0xFE58, 0xFE63, 0xFF0D)
}
_SPACES: Final = re.compile(r" {2,}")


def normalise_id(value: object) -> object:
    """The form a master id is stored and compared in (#1469, DIG-33), so ids that look the same
    are the same id, as project names are (#1160): NFKC (Unicode spaces become a plain space), the
    look-alike dashes become "-", no format characters (Unicode category Cf: zero-width space, BOM,
    soft hyphen, bidi controls), one space between words, trimmed. Non-strings are left to the type
    check."""
    if not isinstance(value, str):
        return value
    text = unicodedata.normalize("NFKC", value).translate(_DASHES)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return _SPACES.sub(" ", text).strip()


# The id column of a 0.3 master: normalised before it is checked, stored or compared.
MasterId = Annotated[Text, BeforeValidator(normalise_id)]


class _Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, json_schema_extra={"structure_version": STRUCTURE_VERSION}
    )


class OrganizationPayloadV03(_Strict):
    org_id: MasterId = ""
    company_type: Text = ""
    brand_properties: Text = ""
    location: Text = ""
    certifications: Text = ""
    segment_offerings: Text = ""
    customers_audience: Text = ""
    employees_roles: Text = ""
    data_sources: Text = ""  # links only; the data stays in the data lake
    systems_tools: Text = ""
    assets: Text = ""
    fde_notes: Text = ""
    documents: Text = ""
    artifacts: Text = ""
    legacy_0_2: dict[str, Text] | None = None  # BAM 0.2 values with no 0.3 column (#781)


class MicroPrompt(_Strict):
    name: Short = ""
    text: Text = ""


class RulePrompts(_Strict):
    system: Text = ""
    micro: Annotated[list[MicroPrompt], Field(max_length=MAX_MICRO_PROMPTS)] = []


class RuleFamily(StrEnum):
    """The five rule families of the Rules master (BuLLM Rules Master SOP, #1350)."""

    BUSINESS = "Business"
    POLICY_AND_ACCESS = "Policy and access"
    VALIDATION = "Validation"
    OPTIMIZATION = "Optimization"
    RUNTIME = "Runtime"


class ConditionJoin(StrEnum):
    IF = "IF"
    AND = "AND"
    OR = "OR"


class ConditionOp(StrEnum):
    LT = "<"
    LE = "<="
    EQ = "="
    GE = ">="
    GT = ">"
    NE = "!="
    CONTAINS = "contains"


MAX_CONDITION_ROWS: Final = 20  # the UI asks to split a rule above 2 rows; this is the hard cap


class ConditionRow(_Strict):
    """One `IF/AND/OR field op value` row of a rule's structured condition."""

    join: ConditionJoin = ConditionJoin.IF
    field: Short = ""
    op: ConditionOp = ConditionOp.EQ
    value: Text = ""


ReviewDate = Annotated[str, Field(strict=True, pattern=r"^(\d{4}-\d{2}-\d{2})?$")]


class RulesPayloadV03(_Strict):
    rule_id: MasterId = ""
    rule_type_description: Text = ""
    source_evidence: Text = ""
    mapping_enforcement: Text = ""  # "Org: ORG-1; Skills: SK-01 ..." joins to the live tabs
    stop_review_condition: Text = ""
    owner_version: Text = ""
    record_status: Text = ""
    effective_expiry: Text = ""
    skill_ref: Text = ""
    tags: Text = ""  # domain + general tags, comma separated (optional trailing column)
    # Rules Engine editor fields (not workbook columns)
    applies_to: Text = ""
    fde_use: Text = ""
    client_use: Text = ""
    acts_on: Text = ""
    prompts: RulePrompts = RulePrompts()
    # Rules template fields (#1350), not workbook columns. Optional: a row without them is still
    # valid, and the family/category are derived from its type when left blank.
    intent: Text = ""
    condition: Annotated[list[ConditionRow], Field(max_length=MAX_CONDITION_ROWS)] = []
    action: Text = ""
    source_link: Text = ""  # a link or path to the source document; never fetched
    review_date: ReviewDate = ""  # YYYY-MM-DD, or blank
    family: RuleFamily | Literal[""] = ""  # blank: derived from the type (`rule_family`)
    category: Short = ""  # blank: derived from the type path or name (`rule_category`)
    retired_reason: Text = ""  # set by a reject or a merge
    legacy_0_2: dict[str, Text] | None = None  # BAM 0.2 values with no 0.3 column (#781)


class AgentKind(StrEnum):
    AGENT = "Agent"
    ASSISTANT = "Assistant"


class AgentsPayloadV03(_Strict):
    agent_id: MasterId = ""
    agent_name: Text = ""
    kind: AgentKind = AgentKind.AGENT
    type: Text = ""  # Proposed / Internal / External, kept as written
    reference: Text = ""  # the agent it enhances, or a registry link / path (ADR 0028 reads URLs)
    source: Text = ""  # "Built in BuLLM" or "Imported · <path>"
    tools: Text = ""
    model: Text = ""
    tags: Text = ""
    legacy_0_2: dict[str, Text] | None = None  # BAM 0.2 values with no 0.3 column (#781)


class SkillsPayloadV03(_Strict):
    skill_id: MasterId = ""
    skill: Text = ""
    instruction: Text = ""
    source_data: Text = ""
    automation: Text = ""
    tech_stack: Text = ""
    variables: Text = ""
    outcome: Text = ""
    next: Text = ""
    references: Text = ""
    tags: Text = ""
    legacy_0_2: dict[str, Text] | None = None  # BAM 0.2 values with no 0.3 column (#781)


class ToolingPayloadV03(_Strict):
    tooling_id: MasterId = ""
    tool_name: Text = ""
    category: Text = ""
    links_path: Text = ""  # pointer only, never fetched (ADR 0028 reads it)
    owner_access: Text = ""
    record_status: Text = ""
    source_version_checked_at: Text = ""
    refresh_frequency: Text = ""
    record_type: Text = ""
    source_tab: Text = ""
    bullm_badge: Text = ""
    tags: Text = ""
    legacy_0_2: dict[str, Text] | None = None  # BAM 0.2 values with no 0.3 column (#781)


MasterPayloadV03 = (
    OrganizationPayloadV03
    | RulesPayloadV03
    | AgentsPayloadV03
    | SkillsPayloadV03
    | ToolingPayloadV03
)

PAYLOAD_MODELS: Final[dict[MasterType, type[MasterPayloadV03]]] = {
    MasterType.ORGANIZATION: OrganizationPayloadV03,
    MasterType.RULES: RulesPayloadV03,
    MasterType.AGENTS: AgentsPayloadV03,
    MasterType.SKILLS: SkillsPayloadV03,
    MasterType.TOOLING: ToolingPayloadV03,
}

# master -> (payload key, exact approved header, row-3 description), in workbook order.
_TAGS_DESC: Final = (
    "Domain and general tags, comma separated (e.g. Manufacturing, General). Optional."
)

COLUMNS: Final[dict[MasterType, tuple[tuple[str, str, str], ...]]] = {
    MasterType.ORGANIZATION: (
        ("org_id", "Org ID", "Stable unit or resource ID"),
        (
            "company_type",
            "Company / Type",
            "Company / business unit name and type (HQ, branch, department or resource)",
        ),
        ("brand_properties", "Brand Properties", "Website / GBP / Social Media"),
        ("location", "Location", "Registered address"),
        (
            "certifications",
            "Certifications",
            "Company/business unit certifications. Certificate on the first line; Validity (dd-mm-yyyy) on the second line.",  # noqa: E501
        ),
        (
            "segment_offerings",
            "Company Segment / Niche / Offerings",
            "Company segment/niche, context and goal priorities; approved services / offers",
        ),
        (
            "customers_audience",
            "Customers / Audience",
            "ICP / customer segments as four stacked lines: Customers, Suppliers, Audience, Other. One label per line, content after it.",  # noqa: E501
        ),
        ("employees_roles", "Employees / Job Role", "Named roles and approval owners"),
        (
            "data_sources",
            "Data Sources",
            "Governed document / source versions. One linked document per line, each opening its own file or sheet.",  # noqa: E501
        ),
        (
            "systems_tools",
            "Systems / tools (Software)",
            "Software only. Feeder: BuLLM Tech Stack & Tool Factory > Repo Library. Store canonical repo / Tooling ID, version and tenant account refs; no credentials. See README feeder note. Reference mapping, not live sync.",  # noqa: E501
        ),
        (
            "assets",
            "Assets (Hardware)",
            "Physical hardware only: asset ID, device/equipment type, assigned unit/owner and inventory/evidence ref. Legacy unclassified values retained pending review; not hardware verification.",  # noqa: E501
        ),
        ("fde_notes", "FDE Notes", "Changes, exceptions and open gaps"),
        (
            "documents",
            "Documents",
            "Links or paths to this unit's documents, one per line. Kept with the row; not shown in the grid.",  # noqa: E501
        ),
        (
            "artifacts",
            "Artifacts",
            "Links or paths to this unit's artifacts (samples, templates, outputs), one per line. Kept with the row; not shown in the grid.",  # noqa: E501
        ),
    ),
    MasterType.RULES: (
        ("rule_id", "Rule ID", "Stable rule key; one rule per row."),
        (
            "rule_type_description",
            "Rule / Type / Description",
            "Name, type and short definition. Types: Policy, Prompt, Estimation, Calculation, Validation, Decision/routing.",  # noqa: E501
        ),
        (
            "source_evidence",
            "Source / approval / evidence",
            "Source/version, approval and evidence reference; preserve source context.",
        ),
        (
            "mapping_enforcement",
            "Org / Skills mapping + enforcement / gate",
            "Org IDs + Skill IDs are joins to the live tabs. Mapping marked proposed is not approved applicability. State inputs, runtime point and required check together.",  # noqa: E501
        ),
        (
            "stop_review_condition",
            "Stop / review condition",
            "What happens on failure, missing data or conflict.",
        ),
        (
            "owner_version",
            "Owner / version",
            "Accountable owner + rule version; confirmed before activation.",
        ),
        (
            "record_status",
            "Status",
            "Proposed is not approved or implemented. Test cases are not executed tests.",
        ),
        (
            "effective_expiry",
            "Effective / expiry",
            "Start / expiry / review date; dates are required before activation.",
        ),
        ("skill_ref", "Skill ref", "Skill reference"),
        ("tags", "Tags", _TAGS_DESC),
    ),
    MasterType.AGENTS: (
        ("agent_id", "Agent ID", "Stable agent or assistant ID"),
        ("agent_name", "Agent Name", "Agent or assistant name and what it does"),
        (
            "kind",
            "Kind",
            "Agent: one defined job. Assistant: a cross-cutting helper across masters.",
        ),
        (
            "type",
            "Type",
            "Proposed agent (to be built) / Internal agent (already in the company) / Third-party or external agent",  # noqa: E501
        ),
        (
            "reference",
            "Reference",
            "Proposed agents only: the existing agent this one enhances or integrates. Assistants: what they cut across.",  # noqa: E501
        ),
        (
            "source",
            "Source",
            "Built in BuLLM, or Imported from another path (GitHub, MCP server, company path). The Imported tag shows on row hover.",  # noqa: E501
        ),
        ("tools", "Tools", "Tools the agent or assistant uses, pulled from the Tool Factory"),
        ("model", "Model", "Model the agent or assistant runs on"),
        ("tags", "Tags", _TAGS_DESC),
    ),
    MasterType.SKILLS: (
        (
            "skill_id",
            "Skill ID",
            "Stable skill key, assigned automatically when the row is added; not editable",
        ),
        ("skill", "Skill", "Skill name"),
        ("instruction", "I · Instruction", "Instruction: what the skill does, step by step"),
        ("source_data", "S · Source data", "Source data: the inputs the skill reads"),
        ("automation", "A · Automation", "Automation: when the skill runs - schedule or trigger"),
        (
            "tech_stack",
            "T · Tech stack",
            "Tech stack: the APIs, models and tools the skill runs on",
        ),
        ("variables", "V · Variables", "Variables: the values the skill captures and passes on"),
        ("outcome", "O · Outcome", "Outcome: what the skill produces"),
        ("next", "N · Next", "Next: the skill or step that runs next"),
        (
            "references",
            "References",
            "Linked Organisations (blue chips) and Tool Factory entries (grey TF chips). Rules live inside Organisations.",  # noqa: E501
        ),
        ("tags", "Tags", _TAGS_DESC),
    ),
    MasterType.TOOLING: (
        ("tooling_id", "Tooling ID", "Stable tool/category ID"),
        ("tool_name", "Tool Name", "Examples only; not configured integrations"),
        ("category", "Category", "Add-on category specified by user"),
        (
            "links_path",
            "Links / Path",
            "Confirmed URL / repo / document path; a placeholder path otherwise",
        ),
        ("owner_access", "Owner / access", "Named owner/permissions"),
        ("record_status", "Status", "Record and deployment status"),
        (
            "source_version_checked_at",
            "Source version / checked_at",
            "Registry version/date; tool version and freshness noted",
        ),
        ("refresh_frequency", "Refresh Frequency", "Source refresh cadence to confirm"),
        (
            "record_type",
            "Record type",
            "Agent, Assistant, MCP server, OSS repo, Skill, API, Framework or Enterprise system",
        ),
        ("source_tab", "Source tab", "Leaderboard, Repo Library, Skill Library or Tech Stack"),
        ("bullm_badge", "BuLLM badge", "BuLLM Recommended, BuLLM Tested, Gap or High fit"),
        ("tags", "Tags", _TAGS_DESC),
    ),
}

ID_KEY: Final = {
    MasterType.ORGANIZATION: "org_id",
    MasterType.RULES: "rule_id",
    MasterType.AGENTS: "agent_id",
    MasterType.SKILLS: "skill_id",
    MasterType.TOOLING: "tooling_id",
}


def stable_id(master_type: MasterType, payload: MasterPayloadV03) -> str | None:
    """The id column, trimmed and upper-cased; None when blank (the server assigns one)."""
    value = str(getattr(payload, ID_KEY[master_type])).strip().upper()
    return value or None


def id_prefix(master_type: MasterType, payload: MasterPayloadV03) -> str:
    """Prefix of a server-assigned id, as the approved UI numbers new rows."""
    if isinstance(payload, AgentsPayloadV03):
        return "AS-" if payload.kind == AgentKind.ASSISTANT else "AG-"
    return {
        MasterType.ORGANIZATION: "ORG-",
        MasterType.RULES: "RULE-CUSTOM-",
        MasterType.SKILLS: "SK-",
        MasterType.TOOLING: "TOOL-",
    }[master_type]


_STATUS_WORDS: Final = {
    "approved": MasterStatus.APPROVED,
    "active": MasterStatus.APPROVED,
    "illustrative": MasterStatus.ILLUSTRATIVE,
    "retired": MasterStatus.RETIRED,
    "archived": MasterStatus.RETIRED,
}
_LEADING_WORD: Final = re.compile(r"^\s*([A-Za-z]+)")


def status_of(payload: object) -> MasterStatus | None:
    """Rules and Tools: the Status column's leading word (anything else is PROPOSED).

    None for the masters without a Status column: the entry keeps the status it has.
    """
    if not isinstance(payload, RulesPayloadV03 | ToolingPayloadV03):
        return None
    match = _LEADING_WORD.match(payload.record_status)
    word = match.group(1).lower() if match else ""
    return _STATUS_WORDS.get(word, MasterStatus.PROPOSED)


OPTIONAL_TRAILING_HEADER: Final = "Tags"  # a workbook without it still imports (older exports)
GENERAL_TAG: Final = "general"


def tags_of(payload: object) -> frozenset[str]:
    """The entry's tags, lower-cased; empty when it has none (untagged fits every project)."""
    raw = getattr(payload, "tags", None) if not isinstance(payload, dict) else payload.get("tags")
    return frozenset(t.strip().lower() for t in str(raw or "").split(",") if t.strip())


def fits_domain(payload: object, domain_tags: "Iterable[str]") -> bool:
    """A catalog entry fits a project when it has no tags, is tagged General, or shares a tag with
    the project's domain tags. No project tags: everything fits (as before tags existed)."""
    wanted = {t.strip().lower() for t in domain_tags if t.strip()}
    tags = tags_of(payload)
    return not wanted or not tags or GENERAL_TAG in tags or bool(tags & wanted)


def is_restricted(payload: object) -> bool:
    """Restricted entries never reach an authoritative snapshot (E3.2).

    Tools: their Owner / access column. Any master: a BAM 0.2 `security_access_level` kept in
    `legacy_0_2` by the migration, so an entry that was Restricted stays Restricted.
    """
    texts = [getattr(payload, "owner_access", "") if isinstance(payload, ToolingPayloadV03) else ""]
    legacy = getattr(payload, "legacy_0_2", None)
    if isinstance(legacy, dict):
        texts.append(str(legacy.get("security_access_level", "")))
    return any("restricted" in text.lower() for text in texts)


def _refs(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[;,\n]+", text) if part.strip()]


def rule_skill_refs(rule: RulesPayloadV03) -> list[str]:
    """Skill ids a rule drives (`Skill ref`, `;`/`,`/newline separated). `SK-X.Y` is a subskill."""
    return _refs(rule.skill_ref)


def rule_org_ids(rule: RulesPayloadV03) -> list[str]:
    """Organisation ids named in the mapping cell, before its `Skills:` part (as the UI reads it).

    The workbook's compressed `ORG-BU-01/02` stands for ORG-BU-01 and ORG-BU-02.
    """
    mapping = re.split(r"Skills:", rule.mapping_enforcement, maxsplit=1, flags=re.IGNORECASE)[0]
    mapping = mapping.replace("ORG-BU-01/02", "ORG-BU-01; ORG-BU-02")
    tokens = re.split(r"[^A-Za-z0-9-]+", mapping)
    return list(dict.fromkeys(t for t in tokens if re.fullmatch(r"(?i)(ORG|BU)-[A-Z0-9-]+", t)))


# --- Template lists ---------------------------------------------------------------------------


class MasterListKey(StrEnum):
    EMPLOYEES = "employees"
    CUSTOMERS = "customers"
    ASSETS = "assets"
    SYSTEMS = "systems"


# Stock headers of each list (the BuLLM Recommended templates); an upload replaces them.
LIST_DEFAULT_HEADERS: Final[dict[MasterListKey, tuple[str, ...]]] = {
    MasterListKey.EMPLOYEES: (
        "Employee",
        "Job title",
        "Department",
        "Unit applicability",
        "Verification status",
    ),
    MasterListKey.CUSTOMERS: (
        "Customer ID",
        "Customer / Audience",
        "Segment / niche",
        "Region",
        "Related Org ID",
        "Owner type (Employee or Company)",
        "Owner",
        "Status",
        "Note",
    ),
    MasterListKey.ASSETS: (
        "Asset ID",
        "Asset (hardware)",
        "Type",
        "Location",
        "Org ID",
        "Owner type (Employee or Company)",
        "Owner",
        "Status",
        "Note",
    ),
    MasterListKey.SYSTEMS: (
        "System ID",
        "System / tool (software)",
        "Category",
        "Used by Org ID",
        "Owner type (Employee or Company)",
        "Owner",
        "Access level",
        "Status",
        "Note",
    ),
}

Header = Annotated[str, Field(strict=True, min_length=1, max_length=200, pattern=r"\S")]


class MasterList(BaseModel):
    """A whole template list (`PUT /admin/master-lists/{key}` replaces it, #782)."""

    model_config = ConfigDict(extra="forbid")

    headers: Annotated[list[Header], Field(min_length=1, max_length=MAX_LIST_COLUMNS)]
    rows: Annotated[list[list[Text]], Field(max_length=MAX_LIST_ROWS)] = []

    @model_validator(mode="after")
    def _rectangular(self) -> "MasterList":
        width = len(self.headers)
        for index, row in enumerate(self.rows):
            if len(row) != width:
                raise ValueError(f"row {index + 1} has {len(row)} cells; expected {width}")
        return self


# --- Bulk rows (Add files, Import agents, Skills import) --------------------------------------


class MasterBulkRequest(BaseModel):
    """Rows the client already mapped onto one master's columns (`POST .../bulk`, #782).

    `validate-only` writes nothing. `upsert` adds new rows; an exact repeat is skipped and a row
    whose id exists with different values is reported, never overwritten.
    """

    model_config = ConfigDict(extra="forbid")

    mode: Literal["validate-only", "upsert"]
    rows: Annotated[list[dict[str, str]], Field(min_length=1, max_length=MAX_BULK_ROWS)]


class BulkRowError(BaseModel):
    row: int = Field(ge=1)
    field: str | None = None
    code: str
    message: str


class BulkConflict(BaseModel):
    row: int = Field(ge=1)
    stable_id: str
    fields: list[str]  # payload keys whose stored value differs


class MasterBulkReport(BaseModel):
    master_type: MasterType
    mode: Literal["validate-only", "upsert"]
    applied: bool
    created: list[str]  # stable ids (assigned ones included)
    skipped_exact: int = Field(ge=0)
    conflicts: list[BulkConflict]
    errors: list[BulkRowError]


class MasterSamplesReport(BaseModel):
    """`POST /admin/masters/samples` (#1355): one bulk report per master of the BuLLM samples.

    Rows whose id already exists are skipped (or reported as conflicts), never overwritten, so a
    second load writes nothing.
    """

    reports: list[MasterBulkReport]


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/masters_v03/`."""
    return {
        stem: contract_schema(model, f"masters_v03/{stem}")
        for stem, model in (
            ("organization", OrganizationPayloadV03),
            ("rules", RulesPayloadV03),
            ("agents", AgentsPayloadV03),
            ("skills", SkillsPayloadV03),
            ("tooling", ToolingPayloadV03),
            ("master_list", MasterList),
            ("bulk_request", MasterBulkRequest),
            ("bulk_report", MasterBulkReport),
            ("samples_report", MasterSamplesReport),
        )
    }
