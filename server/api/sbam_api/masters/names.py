"""What an append-only audit row may say about an uploaded file name: its extension, never the name.

A file name is free text a user chose (a person, a client, a matter). It stays in the run's own
input; the durable audit trail carries the validated extension, the sha256 and ids only."""

import re
from pathlib import PurePath

_EXTENSION = re.compile(r"\.[a-z0-9]{1,15}")


def extension_of(filename: str) -> str:
    """`.xlsx`, `.pdf`, ... lower-cased; empty when there is none or it is not a plain extension."""
    suffix = PurePath(filename.replace("\\", "/")).suffix.lower()
    return suffix if _EXTENSION.fullmatch(suffix) else ""
