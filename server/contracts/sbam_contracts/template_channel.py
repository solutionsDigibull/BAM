"""Template channels: an alias namespace for builds of one runtime digest (ADR 0053, decision 6).

Kept out of `sandbox.py` on purpose: the in-VM runner imports that module, so its bytes are part of
the template build hash (`scripts/sandbox_template_hash.py`). A channel is host-side only, and adding
it must not force every template to be rebuilt.
"""

import re
from typing import Final

from sbam_contracts.sandbox import ALIAS_HEX_LENGTH, ALIAS_PREFIX

CHANNEL_PATTERN: Final = re.compile(r"^[a-z0-9]{1,12}$")


def channel_alias(alias: str, channel: str | None) -> str:
    """`alias` inside a template channel: `sbam-rt-<channel>-<hex>`, still at most 64 characters.

    A channel keeps a build of the same runtime digest but other harness or worker code (a
    developer's branch) from taking the alias hosted BAM runs on: the alias carries the digest,
    not the build hash, so two builds of one digest would otherwise fight over it. No channel
    is the unchanged alias.
    """
    if not channel:
        return alias
    if not CHANNEL_PATTERN.match(channel):
        raise ValueError("a template channel is 1-12 lowercase letters and digits")
    hex_part = alias.removeprefix(ALIAS_PREFIX)
    return f"{ALIAS_PREFIX}{channel}-{hex_part[: ALIAS_HEX_LENGTH - len(channel) - 1]}"
