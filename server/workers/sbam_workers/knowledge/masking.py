"""Reversible masking of sensitive values before anything reaches Cognee or an LLM (ADR 0030
companion). Ported from the input-eval reference's `vendor/sbam_workers/knowledge/masking.py`
(detectors, flagging logic and the mask/unmask algorithm are unchanged); only the Vault's storage
moved from a JSON file to Postgres, values encrypted.

A sensitive value becomes a stable placeholder token (`<EMAIL_1>`, `<ENDPOINT_2>`); the token ->
value map stays in the project's Vault (`vault_entries`, `VaultRepository`), and `unmask` restores
the real value for an authorized view and, later, for codegen. The same value always gets the same
token within a project (looked up by a blind HMAC tag, never the plaintext — `KeyRing.blind`), so
Cognee's input (`cognee_adapter.add`) and the OKF chunks the SOW / ISATVON read
(`sow.generate._bundle`) agree, and the graph's entities still anchor in the chunks.

What is sensitive:
* the admin's flag: Organization details (address, people and roles, internal data sources), a
  Tooling entry whose Owner / access says Confidential or Restricted (its endpoint), and any entry
  whose Security / Access Level is not public. Those exact values are masked everywhere, also inside
  uploaded documents that do not say they are sensitive;
* detectors, everywhere: connection strings, internal URLs (internal / intranet / corp / local hosts
  and private IPs; a public website is left as it is), e-mail addresses, IPv4 addresses, phone
  numbers in international form, and key shapes (sk-..., AKIA..., Bearer ..., PEM headers). BAM's
  isatvon14.SECRET_VALUE matches a whole field; these find spans inside text.

Scope note (reference parity): regex detectors only; NER (person and organization names) is the
upgrade if real data needs it — the reference marks this out of scope ("ponytail"), and so is this
port. Values are stored only encrypted (`connections.crypto`, the same mechanism as
`project_connections` / `secrets_keys`); nothing here logs, formats or raises with a value.
"""

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

from sbam_api.connections.crypto import KeyRing
from sbam_api.db.repository import TenantContext, TenantContextMissing
from sbam_api.knowledge.repository import VaultRepository
from sbam_api.knowledge.vault_models import VaultEntryRow
from sqlalchemy.orm import Session, sessionmaker

TOKEN = re.compile(r"<([A-Z]+)_(\d+)>")
_INTERNAL_HOST = (
    r"[A-Za-z0-9.-]*(?:internal|intranet|corp|local)[A-Za-z0-9.-]*"
    r"|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+"
)
DETECTORS: list[tuple[str, re.Pattern[str]]] = [
    (
        "CONN",
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|amqp|smtp|ftp|jdbc:[a-z]+)"
            r"://[^\s'\"<>]+",
            re.I,
        ),
    ),
    (
        "ENDPOINT",
        re.compile(rf"\bhttps?://(?:{_INTERNAL_HOST})(?::\d+)?(?:/[^\s'\"<>)\]]*)?", re.I),
    ),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("IP", re.compile(r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b")),
    ("PHONE", re.compile(r"\+\d{1,3}[\s-]?\d{2,5}[\s-]?\d{3,5}(?:[\s-]?\d{2,5})?")),
    (
        "KEY",
        re.compile(
            r"\bsk-[A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b"
            r"|\bBearer\s+[A-Za-z0-9._~+/=-]{20,}|-----BEGIN [A-Z ]+-----"
        ),
    ),
]
# Organization fields that describe the client's people, places and internal sources (admin flag).
ORG_SENSITIVE_FIELDS = ("location", "employees_roles", "data_sources", "assets", "fde_notes")
NOT_PUBLIC = re.compile(r"confidential|restricted|internal|secret|private", re.I)


class Vault:
    """value <-> token for one project, in Postgres (`vault_entries`), values encrypted. Same
    determinism as the reference's JSON-file Vault: the same value always gets the same token
    within a project. `token()` opens its own short session per call (not one long-lived
    transaction spanning a whole masking pass), so a slow Cognee/LLM call downstream never holds a
    connection open."""

    def __init__(
        self, sessions: sessionmaker[Session], ctx: TenantContext, keyring: KeyRing
    ) -> None:
        if ctx.project_id is None:
            raise TenantContextMissing("the masking Vault needs a project in the context")
        self._sessions = sessions
        self._ctx = ctx
        self._tenant_id = ctx.tenant_id
        self._project_id = ctx.project_id
        self._keyring = keyring

    def token(self, kind: str, value: str) -> str:
        value_hash = self._keyring.blind(self._tenant_id, self._project_id, value)
        with self._sessions() as session:
            repo = VaultRepository(session, self._ctx)
            existing = repo.by_hash(value_hash)
            if existing is not None:
                return existing.token
            repo.lock_tokens(kind)  # serialised until commit; re-check once inside the lock
            existing = repo.by_hash(value_hash)
            if existing is not None:
                return existing.token
            token = f"<{kind}_{repo.next_number(kind)}>"
            sealed = self._keyring.seal(self._tenant_id, self._project_id, token, value)
            repo.add(
                VaultEntryRow(
                    kind=kind,
                    token=token,
                    value_hash=value_hash,
                    ciphertext=sealed.ciphertext,
                    key_id=sealed.key_id,
                )
            )
            session.commit()
            return token

    def values(self) -> dict[str, str]:
        """token -> plaintext value, for `unmask`: an authorized view or codegen path only. Never
        logged; the caller is trusted not to log it either."""
        with self._sessions() as session:
            repo = VaultRepository(session, self._ctx)
            return {
                row.token: self._keyring.open(
                    self._tenant_id, self._project_id, row.token, row.sealed()
                ).get_secret_value()
                for row in repo.all_rows()
            }


class Masker:
    def __init__(self, vault: Vault, flagged: Iterable[tuple[str, str]] = ()) -> None:
        """`flagged`: (kind, exact value) pairs the admin marked sensitive."""
        self.vault = vault
        self.flagged = sorted(
            {(k, v.strip()) for k, v in flagged if v and len(v.strip()) >= 4},
            key=lambda kv: -len(kv[1]),
        )

    def mask(self, text: str) -> str:
        for kind, value in self.flagged:  # longest first, so a value inside a longer one waits
            if value in text:
                text = text.replace(value, self.vault.token(kind, value))
        for kind, pattern in DETECTORS:
            text = pattern.sub(self._detector_sub(kind), text)
        return text

    def _detector_sub(self, kind: str) -> Callable[[re.Match[str]], str]:
        def sub(match: re.Match[str]) -> str:
            return self._detected(kind, match.group(0))

        return sub

    def _detected(self, kind: str, value: str) -> str:
        return value if TOKEN.fullmatch(value) else self.vault.token(kind, value)

    def mask_jsonl(self, text: str) -> str:
        """masters.jsonl: every string value masked on its own, so JSON escaping cannot hide one."""
        out = []
        for line in text.splitlines():
            out.append(
                json.dumps(
                    self._mask_node(json.loads(line)), ensure_ascii=False, separators=(",", ":")
                )
                if line.strip()
                else line
            )
        return "\n".join(out) + ("\n" if text.endswith("\n") else "")

    def _mask_node(self, node: Any) -> Any:
        if isinstance(node, str):
            return self.mask(node)
        if isinstance(node, dict):
            return {k: self._mask_node(v) for k, v in node.items()}
        if isinstance(node, list):
            return [self._mask_node(v) for v in node]
        return node


def unmask(text: str, vault: Vault) -> str:
    values = vault.values()
    return TOKEN.sub(lambda m: values.get(m.group(0), m.group(0)), text)


_ANY_URL = re.compile(
    r"\b(?:https?|postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp|smtp|ftp)://[^\s'\";<>)\]]+",
    re.I,
)
_EMAIL = DETECTORS[2][1]


def _atoms(kind: str, value: str) -> list[tuple[str, str]]:
    """A flagged field as the values to mask: each URL and e-mail in it on its own (the same token
    a detector gives it inside a document, so the graph still links them), else the whole value
    (an address). Role names around them stay readable: the SOW needs them."""
    parts = [("ENDPOINT", u) for u in _ANY_URL.findall(value)] + [
        ("EMAIL", e) for e in _EMAIL.findall(value)
    ]
    return parts or [(kind, value)]


def flagged_from_masters(masters_jsonl: str) -> list[tuple[str, str]]:
    """The admin's flag, read from the masters export: (kind, exact value) to mask everywhere."""
    out: list[tuple[str, str]] = []
    for line in masters_jsonl.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        p: dict[str, Any] = row.get("payload") or {}
        level = str(
            p.get("security_access_level")
            or (p.get("rag_reference") or {}).get("security_access_level")
            or ""
        )
        if row.get("master_type") == "ORGANIZATION":
            for f in ORG_SENSITIVE_FIELDS:
                if p.get(f):
                    out += _atoms(f.upper().replace("_", ""), str(p[f]))
        if row.get("master_type") == "TOOLING" and NOT_PUBLIC.search(
            str(p.get("owner_access", ""))
        ):
            if p.get("links_path"):
                out += _atoms("ENDPOINT", str(p["links_path"]))
        if NOT_PUBLIC.search(level):  # any master: every free-text value of a non-public entry
            for k, v in p.items():
                if (
                    isinstance(v, str)
                    and len(v) >= 8
                    and k not in ("record_status", "kind", "type")
                ):
                    out += _atoms("CONFIDENTIAL", v)
    return out
