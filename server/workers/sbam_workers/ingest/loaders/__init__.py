"""The loaders of the parse step (E4.5, TD §5.2): one function per detected type.

A loader gets the whole file (at most 15 MB, the upload limit), reads it without running anything
in it (no macro, no formula, no link followed, no network) and returns a `Parsed`: the blocks and
tables of `doc.json`, the text of `doc.md` and the report. A file it cannot read raises
`ParseError` with the code the version is failed with.

`loader_for(detected_type)` is the registry. A type with no loader yet gives None: the parse step
leaves such a version in PARSING, as before, until its loader lands.
"""

from functools import cache

from sbam_workers.ingest.loaders.archive import load_targz, load_zip
from sbam_workers.ingest.loaders.base import (
    Attachment,
    Heartbeat,
    Loader,
    Parsed,
    ParseError,
    no_heartbeat,
)
from sbam_workers.ingest.loaders.code import (
    load_cpp,
    load_go,
    load_javascript,
    load_python,
    load_sql,
)
from sbam_workers.ingest.loaders.tabular import load_csv
from sbam_workers.ingest.loaders.text import load_markdown, load_text
from sbam_workers.ingest.loaders.xlsx import load_xlsx


@cache  # one loader per name: `htm` and `html` (and the image types) share the same one
def _isolated(name: str) -> Loader:
    """Loader `name` of `isolation.ISOLATED_LOADERS`, run in a resource-limited child process
    (A-21b, DF-25): a crafted file cannot take the shared worker down."""

    def load(data: bytes, beat: Heartbeat) -> Parsed:
        # Imported here, not at the top: the isolation module imports this package.
        from sbam_workers.ingest.isolation import run_isolated

        return run_isolated(name, data, beat)

    load.__name__ = load.__qualname__ = f"load_{name}_isolated"
    return load


load_pdf_isolated = _isolated("pdf")


LOADERS: dict[str, Loader] = {
    "md": load_markdown,
    "txt": load_text,
    "html": _isolated("html"),
    "htm": _isolated("html"),
    "csv": load_csv,
    "pdf": load_pdf_isolated,  # a crafted PDF cannot take the shared worker down (A-21b)
    "docx": _isolated("docx"),  # DF-25: every risky parser runs in the child, see isolation.py
    "xlsx": load_xlsx,
    "png": _isolated("image"),  # images have no text layer: every frame goes to OCR (E4.8)
    "jpg": _isolated("image"),
    "jpeg": _isolated("image"),
    "tiff": _isolated("image"),
    "eml": _isolated("eml"),
    "msg": _isolated("msg"),
    "json": _isolated("json"),
    "xml": _isolated("xml"),
    "yaml": _isolated("yaml"),
    "yml": _isolated("yaml"),
    "py": load_python,
    "sql": load_sql,
    "js": load_javascript,
    "go": load_go,
    "cpp": load_cpp,
    "zip": load_zip,
    "tar.gz": load_targz,
}


def loader_for(detected_type: str | None) -> Loader | None:
    return LOADERS.get(detected_type or "")


__all__ = [
    "LOADERS",
    "Attachment",
    "Heartbeat",
    "Loader",
    "ParseError",
    "Parsed",
    "loader_for",
    "no_heartbeat",
]
