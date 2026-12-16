"""Email templates (ADR 0048): a fixed set of names, rendered in a sandbox.

* **Allow-list.** `EMAIL_TEMPLATES` names every template and the variables it takes. A name that is
  not in it (`../x`, an absolute path, a control character, anything unknown) is refused before any
  file is looked up (chaos finding F-002): the outbox row's `template` is data, never a path.
* **Sandboxed and strict.** `SandboxedEnvironment` with `StrictUndefined`: a missing variable is an
  error, not an empty string, and a template cannot reach Python internals.
* **Autoescape.** The HTML part is escaped. The plain-text part is not: escaping would turn `&` in
  a link into `&amp;`, and text is not read as markup.
* **Only the declared variables** reach the template; anything else in the context (a raw token,
  say) is dropped, so a template can never print it. `accept_url` must be http or https.

Templates live in `server/templates/email/<name>.txt.j2` and `<name>.html.j2` (`SBAM_TEMPLATES_DIR`
moves the root, as for the code-generation templates).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlparse

import jinja2
from jinja2.sandbox import SandboxedEnvironment

from sbam_workers.build.codegen.store import default_templates_dir

NAME: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# template name -> the variables it takes (all required).
EMAIL_TEMPLATES: Final[Mapping[str, frozenset[str]]] = {
    "invitation": frozenset({"tenant_name", "inviter_name", "accept_url", "expires_at", "roles"}),
    # ADR 0050: the approval code mail. Exactly the variables the two templates print; the queued
    # context's `expires_at` is not used by them and is therefore dropped, never rendered.
    "account_approval": frozenset({"code", "target_email", "tenant_name"}),
}


class EmailTemplateError(ValueError):
    """The template name is not allowed, or its variables are missing or unsafe."""


@dataclass(frozen=True)
class RenderedEmail:
    text: str
    html: str


def _environment(root: Path) -> SandboxedEnvironment:
    return SandboxedEnvironment(
        loader=jinja2.FileSystemLoader(str(root)),
        undefined=jinja2.StrictUndefined,
        autoescape=jinja2.select_autoescape(enabled_extensions=("html.j2",), default=False),
        keep_trailing_newline=True,
    )


def _text(value: object) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if isinstance(value, datetime) else str(value)


def _checked(name: str, context: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(name, str) or not NAME.fullmatch(name) or name not in EMAIL_TEMPLATES:
        raise EmailTemplateError("unknown email template")
    wanted = EMAIL_TEMPLATES[name]
    missing = sorted(wanted - context.keys())
    if missing:
        raise EmailTemplateError(f"email template {name!r} needs: {', '.join(missing)}")
    values = {key: context[key] for key in wanted}
    values["expires_at"] = _text(values["expires_at"]) if "expires_at" in values else ""
    roles = values.get("roles")
    if "roles" in values:
        if not isinstance(roles, (list, tuple)) or not all(isinstance(r, str) for r in roles):
            raise EmailTemplateError("roles must be a list of strings")
        values["roles"] = list(roles)
    if "accept_url" in values:
        parsed = urlparse(str(values["accept_url"]))
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise EmailTemplateError("accept_url must be an http or https link")
        values["accept_url"] = str(values["accept_url"])
    return values


def render_email(
    name: str, context: Mapping[str, Any], *, root: Path | None = None
) -> RenderedEmail:
    """The text and HTML parts of template `name` with `context`."""
    values = _checked(name, context)
    env = _environment((root if root is not None else default_templates_dir()) / "email")
    try:
        text = env.get_template(f"{name}.txt.j2").render(**values)
        html = env.get_template(f"{name}.html.j2").render(**values)
    except jinja2.TemplateError as exc:
        raise EmailTemplateError(f"email template {name!r} did not render") from exc
    return RenderedEmail(text=text, html=html)
