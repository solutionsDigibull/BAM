"""Render docs/implementation/register.json into IMPLEMENTATION-REGISTER.md (single source: the JSON)."""
import json
from pathlib import Path

root = Path(__file__).resolve().parent.parent.parent / "docs" / "implementation"
data = json.loads((root / "register.json").read_text())
out = ["# IMPLEMENTATION-REGISTER (generated from register.json — edit the JSON)", ""]
out += [f"Updated {data['updated']} · branch `{data['authoritative_branch']}` · head migration `{data['migration_chain_head']}`", ""]
out += ["## Decisions", *[f"- **{d['id']}** {d['text']}" for d in data["decisions"]], ""]
out += ["## Upstream note", data["upstream_note"], ""]
out += ["## Milestones", "| ID | Title | Status | Notes |", "|---|---|---|---|"]
for k, v in data["milestones"].items():
    out.append(f"| {k} | {v['title']} | {v['status']} | {v.get('notes','')} |")
out += ["", "## Commits", *[f"- `{c['sha']}` {c['subject']}" for c in data["commits"]], ""]
out += ["## Tests (never combine totals from different commits)", "| Commit | Run | Result |", "|---|---|---|"]
for t in data["tests"]:
    out.append(f"| `{t['commit']}` | {t['run']} | {t['result']} |")
out += ["", "## Defects", *[f"- {k}: {v}" for k, v in data["defects"].items()], ""]
(root / "IMPLEMENTATION-REGISTER.md").write_text("\n".join(out))
