"""The export's one source (E6.4): Pandoc Markdown built from a version's `structured` SowDocument.

Never from the editor's TipTap: raw HTML, marks and images typed into the editor are not part of
`structured`, so they cannot reach a renderer. Every piece of SOW text is escaped (markup
characters backslash-escaped, so `<img src=...>`, `[link](...)` or `**` stay literal text), and the
renderers also read the Markdown with raw HTML and TeX turned off.

Layout: a cover (project, version, status, sha256, generated_at; a SUPERSEDED version says so),
then the nine sections as `## ` headings in template order (fields in the contract's order, one
line each; empty optional feature fields left out), then the citations as numbered
footnotes, one per citation: the document's title and the location.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from pydantic import BaseModel
from sbam_contracts.sow import (
    AssumptionsOpenPoints,
    DataIntegrations,
    DeliverablesAcceptance,
    FeatureItem,
    Module,
    Overview,
    RulesConstraints,
    Scope,
    UsersAuthority,
)
from sbam_contracts.sow_api import SECTION_TITLES

# Pandoc's Markdown with every way to smuggle markup in turned off (used by the renderers), and
# without "smart" punctuation, so the text is rendered as written.
MD_FORMAT: Final = (
    "markdown-raw_html-raw_tex-raw_attribute-tex_math_dollars-tex_math_single_backslash-smart"
)
# Characters that can start markup anywhere (emphasis, links, images, HTML, code, tables, maths,
# attributes, entities, footnotes, autolinks), and markers that only matter at the start of a line.
_MARKUP = re.compile(r"([\\`*_\[\]<>#|!~^$&{}@])")
_LINE_START = re.compile(r"^([-+=:])")
_NUMBERED = re.compile(r"^(\d+)([.)])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
ITEM_SECTIONS: Final = ("modules", "features")
SKIP: Final = frozenset({"citations", "id", "module_id", "name"})


@dataclass(frozen=True)
class ExportMeta:
    project: str
    version: int
    status: str
    sha256: str
    generated_at: datetime


def escape(text: str) -> str:
    """Literal text in Pandoc Markdown: markup escaped, line breaks kept as hard breaks."""
    lines = [_escape_line(_CONTROL.sub("", line).strip()) for line in text.split("\n")]
    return "\\\n".join(line for line in lines if line)


def _escape_line(line: str) -> str:
    line = _MARKUP.sub(r"\\\1", line)
    line = _LINE_START.sub(r"\\\1", line)
    return _NUMBERED.sub(r"\1\\\2", line)


# Labels that read better than the field name ("Sources" would clash with the citations line).
LABELS: Final = {
    "sources": "Data sources",
    "apis": "APIs",
    "inputs_state": "Inputs",
    "rule_refs": "Master rule ids",
}


def label(field: str) -> str:
    return LABELS.get(field) or field.replace("_", " ").capitalize()


def where(location: Mapping[str, Any]) -> str:
    keys = ("page", "line", "sheet", "cell")
    parts = [f"{k} {location[k]}" for k in keys if location.get(k) is not None]
    return ", ".join(parts) or "whole document"


class _Notes:
    def __init__(self, titles: Mapping[UUID, str]) -> None:
        self.titles = titles
        self.lines: list[str] = []

    def refs(self, citations: list[dict[str, Any]]) -> str:
        marks = []
        for c in citations:
            n = len(self.lines) + 1
            if c.get("kind") == "fde":  # the FDE's own statement: signed, not looked up
                note = f", {escape(str(c['note']))}" if c.get("note") else ""
                signed = f"FDE-authored by {escape(str(c['author']))}, {c['date']}{note}"
                self.lines.append(f"[^{n}]: {signed}")
                marks.append(f"[^{n}]")
                continue
            doc = UUID(str(c["document_version_id"]))
            title = self.titles.get(doc) or f"document {str(doc)[:8]}"
            self.lines.append(f"[^{n}]: {escape(title)}, {escape(where(c.get('location') or {}))}")
            marks.append(f"[^{n}]")
        return "Sources: " + " ".join(marks) if marks else ""


def _value(value: Any) -> list[str]:
    """Markdown lines for one field value (text, number, list, nested object, list of objects)."""
    if value is None:
        return ["None identified"]
    if isinstance(value, dict):
        return [f"- {label(k)}: {_inline(v)}" for k, v in value.items()]
    if isinstance(value, list):
        if not value:
            return ["None identified"]
        return [f"- {_inline(v)}" for v in value]
    return [escape(str(value))]


def _inline(value: Any) -> str:
    if isinstance(value, dict):
        return "; ".join(f"{label(k)}: {_inline(v)}" for k, v in value.items())
    if isinstance(value, list):
        return ", ".join(_inline(v) for v in value) or "none"
    return escape(str(value)).replace("\\\n", " ")


# The contract's own field order. `structured` comes back from a jsonb column, which stores keys by
# length, so reading the dict in order printed Topic before Client and Bound before Trigger.
MODELS: Final[dict[str, type[BaseModel]]] = {
    "overview": Overview,
    "users_authority": UsersAuthority,
    "scope": Scope,
    "modules": Module,
    "features": FeatureItem,
    "data_integrations": DataIntegrations,
    "rules_constraints": RulesConstraints,
    "deliverables_acceptance": DeliverablesAcceptance,
    "assumptions_open_points": AssumptionsOpenPoints,
}
# A feature field left empty says nothing worth a line of its own in the document (#1300 follow-up).
OMIT_WHEN_EMPTY: Final = frozenset({"external_data", "tables", "notifications", "history"})


def _ordered(data: Mapping[str, Any], model: type[BaseModel] | None) -> list[tuple[str, Any]]:
    order = list(model.model_fields) if model else []
    known = [(f, data[f]) for f in order if f in data]
    return known + [(f, v) for f, v in data.items() if f not in order]


def _empty(value: Any) -> bool:
    return value is None or value == [] or value == {}


def _feature_line(field: str, value: Any) -> list[str]:
    """One compact line for a feature's bound and tools, which read as one sentence each."""
    if field == "bound" and isinstance(value, dict):
        attempts = escape(str(value.get("max_attempts", "")))
        then = _inline(value.get("on_exhaustion", ""))
        return [f"**Retry limit:** up to {attempts} attempts, then: {then}", ""]
    if field == "tools" and isinstance(value, dict):
        used = ", ".join(_inline(t) for t in value.get("action") or []) or "none"
        checked = ", ".join(_inline(t) for t in value.get("check") or []) or "none"
        return [f"**Tools:** action: {used}; check: {checked}", ""]
    return []


def _field(field: str, value: Any) -> list[str]:
    head = f"**{escape(label(field))}:**"
    if field == "roles" and isinstance(value, list):  # one line per role: who, what they decide
        lines = [
            f"- **{_inline(r.get('role', ''))}**: {_inline(r.get('decision_rights', ''))}"
            for r in value
            if isinstance(r, dict)
        ]
        return [f"**{escape(label(field))}**", "", *(lines or ["None identified"]), ""]
    if isinstance(value, list) and len(value) > 1:
        return [f"**{escape(label(field))}**", "", *_value(value), ""]
    if isinstance(value, list):
        return [f"{head} {_inline(value[0]) if value else 'None identified'}", ""]
    if isinstance(value, dict):
        return [f"**{escape(label(field))}**", "", *_value(value), ""]
    return [f"{head} {_inline(value) if value is not None else 'None identified'}", ""]


def _fields(data: Mapping[str, Any], model: type[BaseModel] | None = None) -> list[str]:
    out: list[str] = []
    for field, value in _ordered(data, model):
        if field in SKIP or (field in OMIT_WHEN_EMPTY and _empty(value)):
            continue
        out += _feature_line(field, value) or _field(field, value)
    return out


def build_markdown(
    structured: Mapping[str, Any], meta: ExportMeta, titles: Mapping[UUID, str]
) -> str:
    notes = _Notes(titles)
    lines = [
        "# Statement of Work",
        "",
        f"**Project:** {escape(meta.project)}\\",
        f"**SOW version:** v{meta.version}\\",
        f"**Status:** {escape(meta.status)}\\",
        f"**SHA-256:** `{meta.sha256}`\\",
        f"**Generated at:** {meta.generated_at.isoformat(timespec='seconds')}",
        "",
    ]
    if meta.status == "SUPERSEDED":
        lines += ["**SUPERSEDED**: a newer version of this SOW was approved.", ""]
    for number, (section, title) in enumerate(SECTION_TITLES.items(), start=1):
        lines += [f"## {number}. {title}", ""]
        value = structured.get(section)
        if section in ITEM_SECTIONS:
            for item in value or []:
                head = f"{escape(str(item.get('name', '')))} ({escape(str(item.get('id', '')))})"
                lines += [f"### {head}", ""]
                if section == "features":
                    lines += [f"*Module:* {escape(str(item.get('module_id', '')))}", ""]
                lines += _fields(item, MODELS.get(section))
                lines += [notes.refs(item.get("citations") or []), ""]
        else:
            lines += _fields(value or {}, MODELS.get(section))
            lines += [notes.refs((value or {}).get("citations") or []), ""]
    lines += notes.lines
    return "\n".join(lines).rstrip() + "\n"


def citation_count(structured: Mapping[str, Any]) -> int:
    total = 0
    for section in SECTION_TITLES:
        value = structured.get(section)
        items = value if isinstance(value, list) else [value or {}]
        total += sum(len(i.get("citations") or []) for i in items)
    return total
