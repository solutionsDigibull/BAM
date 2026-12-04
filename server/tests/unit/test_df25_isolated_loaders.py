"""DF-25: every risky format is parsed in the resource-limited child, not only PDF (#1430).

The child is the same one as A-21b (`test_a21b_isolated_pdf.py`). These tests check that the newly
isolated formats give the same result as the in-process loader (e-mail attachments included), that
the parse step really goes through the child, and that a hostile file ends inside the limits.
"""

import json
import subprocess
import sys
from collections.abc import Callable
from typing import Any

import pytest
from fixtures import fixture_path
from sbam_contracts.api import ErrorCode
from sbam_workers.ingest import isolation
from sbam_workers.ingest.loaders import LOADERS, Parsed, ParseError, loader_for, no_heartbeat
from sbam_workers.ingest.loaders.email import load_eml, load_msg
from sbam_workers.ingest.loaders.html import load_html
from sbam_workers.ingest.loaders.image import load_image
from sbam_workers.ingest.loaders.structured import load_json, load_xml, load_yaml
from sbam_workers.ingest.loaders.word import load_docx


def docs(name: str) -> bytes:
    return fixture_path("documents", name).read_bytes()


def _plain(parsed: Parsed) -> dict[str, Any]:
    """Everything a parse returns, with lazy parts read out, for comparing two results."""
    markdown = parsed.markdown if isinstance(parsed.markdown, str) else "".join(parsed.markdown)
    return {
        "blocks": [b.model_dump() for b in parsed.blocks],
        "tables": [t.model_dump() for t in parsed.tables],
        "markdown": markdown,
        "report": parsed.report.model_dump(),
        "attachments": [(a.name, a.content_type, a.path, a.data) for a in parsed.attachments],
    }


ISOLATED: list[tuple[str, str, Callable[..., Parsed]]] = [
    ("docx", "sample.docx", load_docx),
    ("html", "sample.html", load_html),
    ("htm", "sample.html", load_html),
    ("json", "sample.json", load_json),
    ("xml", "sample.xml", load_xml),
    ("yaml", "sample.yaml", load_yaml),
    ("yml", "openapi.yaml", load_yaml),
    ("eml", "with_attachment.eml", load_eml),
    ("msg", "with_attachment.msg", load_msg),
    ("png", "scan.png", load_image),
    ("jpg", "photo.jpg", load_image),
    ("tiff", "scan.tiff", load_image),
]


@pytest.mark.parametrize(("kind", "fixture", "inline"), ISOLATED, ids=[i[0] for i in ISOLATED])
def test_df25_isolated_result_equals_in_process_result(
    kind: str, fixture: str, inline: Callable[..., Parsed]
) -> None:
    data = docs(fixture)
    loader = loader_for(kind)
    assert loader is not None and loader.__name__.endswith("_isolated")
    assert _plain(loader(data, no_heartbeat)) == _plain(inline(data, no_heartbeat))


def test_df25_email_attachments_survive_the_child() -> None:
    parsed = loader_for("eml")(docs("with_attachment.eml"), no_heartbeat)  # type: ignore[misc]
    [attachment] = parsed.attachments
    assert attachment.name == "rfq_scan.pdf" and attachment.content_type == "application/pdf"
    assert attachment.data == docs("scanned_full.pdf")  # byte for byte through base64


def test_df25_the_loader_table_isolates_every_risky_format_and_only_those() -> None:
    isolated = {kind for kind, loader in LOADERS.items() if loader.__name__.endswith("_isolated")}
    assert isolated == {
        "pdf", "docx", "html", "htm", "json", "xml", "yaml", "yml",
        "eml", "msg", "png", "jpg", "jpeg", "tiff",
    }  # fmt: skip
    # In the worker on purpose (see the isolation.py docstring): plain text, lazy xlsx, archives.
    assert {"md", "txt", "csv", "xlsx", "zip", "tar.gz", "py", "sql"} <= set(LOADERS) - isolated


def _fake_child(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]) -> None:
    """Replace the child with one that writes `result` to its result file and exits."""
    real = subprocess.Popen
    code = f"import json, sys; json.dump({json.dumps(result)!s}, open(sys.argv[1], 'w'))"

    def popen(argv: list[str], **kwargs: Any) -> "subprocess.Popen[bytes]":
        return real([sys.executable, "-c", code, argv[-1]], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)


@pytest.mark.parametrize("kind", ["docx", "html", "yaml", "eml", "png"])
def test_df25_the_parse_goes_through_the_child(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """What the child says is what the parse step gets: the worker never parses it itself."""
    _fake_child(monkeypatch, {"error": {"code": "CORRUPT", "message": "said the child"}})
    with pytest.raises(ParseError) as err:
        loader_for(kind)(b"anything", no_heartbeat)  # type: ignore[misc]
    assert err.value.code is ErrorCode.CORRUPT and "said the child" in str(err.value)


def test_df25_a_damaged_attachment_in_the_result_is_a_parse_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = {"blocks": [], "tables": [], "markdown": "", "report": {}}
    attachment = {"name": "a.pdf", "content_type": "application/pdf", "data": "not base64!"}
    _fake_child(monkeypatch, {"parsed": {**body, "attachments": [attachment]}})
    with pytest.raises(ParseError) as err:
        isolation.run_isolated("eml", b"x", no_heartbeat)
    assert err.value.code is ErrorCode.PARSE_ERROR


BILLION_LAUGHS = b"""
a: &a ["lol","lol","lol","lol","lol","lol","lol","lol","lol"]
b: &b [*a,*a,*a,*a,*a,*a,*a,*a,*a]
c: &c [*b,*b,*b,*b,*b,*b,*b,*b,*b]
d: &d [*c,*c,*c,*c,*c,*c,*c,*c,*c]
e: &e [*d,*d,*d,*d,*d,*d,*d,*d,*d]
f: &f [*e,*e,*e,*e,*e,*e,*e,*e,*e]
g: &g [*f,*f,*f,*f,*f,*f,*f,*f,*f]
h: &h [*g,*g,*g,*g,*g,*g,*g,*g,*g]
i: &i [*h,*h,*h,*h,*h,*h,*h,*h,*h]
"""


def test_df25_a_yaml_bomb_ends_inside_the_limits() -> None:
    """Nine levels of aliases expand to about 387 million leaves: the child is stopped by its
    memory or CPU limit, or the wall clock, and the worker gets a parse error, not a dead process.
    """
    with pytest.raises(ParseError) as err:
        isolation.run_isolated("yaml", BILLION_LAUGHS, no_heartbeat, wall_seconds=20)
    assert err.value.code in {ErrorCode.PARSE_ERROR, ErrorCode.TIMEOUT, ErrorCode.CORRUPT}
