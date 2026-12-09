"""#1100 HTML loader (Filetype #17): Markdown, tables, dropped content, failure codes, detection."""

import uuid

import pytest
from sbam_contracts.api import ErrorCode
from sbam_contracts.documents import BlockType, ParsedDocument
from sbam_workers.ingest.detect import HEAD_BYTES, Detected, Rejected, detect
from sbam_workers.ingest.loaders import Parsed, ParseError, loader_for, no_heartbeat


def run(data: bytes, kind: str = "html") -> Parsed:
    loader = loader_for(kind)
    assert loader is not None
    return loader(data, no_heartbeat)


def as_json(parsed: Parsed) -> str:
    return ParsedDocument(
        document_version_id=uuid.uuid4(),
        loader="html",
        blocks=list(parsed.blocks),
        tables=parsed.tables,
    ).model_dump_json()


PAGE = b"""<!DOCTYPE html>
<html><head><title>Ignored when there is an h1</title><meta charset="utf-8"></head>
<body>
<h1>Assembly guide</h1>
<p>Torque the <a href="https://example.invalid/x">M4 screws</a> to 2&nbsp;Nm &amp; check.</p>
<div>Line one<br>Line two</div>
<h2>Steps</h2>
<ul><li>Clean the board</li><li>Apply <code>flux</code></li></ul>
<pre>
make  flash
</pre>
</body></html>
"""


def test_html_t01_headings_paragraphs_lists_to_markdown() -> None:
    parsed = run(PAGE)
    assert parsed.markdown == (
        "# Assembly guide\n\n"
        "Torque the M4 screws to 2 Nm & check.\n\n"  # &nbsp; is whitespace too
        "Line one\nLine two\n\n"
        "## Steps\n\n"
        "- Clean the board\n\n"
        "- Apply `flux`\n\n"
        "```\nmake  flash\n```\n"
    )
    blocks = list(parsed.blocks)
    assert [(b.type, b.level) for b in blocks[:2]] == [
        (BlockType.HEADING, 1),
        (BlockType.PARAGRAPH, None),
    ]
    assert blocks[0].line == 4  # the source line the block starts on
    assert [b.text for b in blocks if b.type == BlockType.LIST_ITEM] == [
        "Clean the board",
        "Apply `flux`",
    ]
    assert "example.invalid" not in parsed.markdown  # link text kept, URL dropped


def test_html_t01_title_is_the_heading_when_the_body_has_no_h1() -> None:
    parsed = run(b"<html><head><title>Help &amp; FAQ</title></head><body><p>Hi</p></body></html>")
    first = next(iter(parsed.blocks))
    assert (first.type, first.level, first.text) == (BlockType.HEADING, 1, "Help & FAQ")
    assert parsed.markdown == "# Help & FAQ\n\nHi\n"


def test_html_t02_tables_become_table_blocks() -> None:
    parsed = run(
        b"<p>Before</p><table><thead><tr><th>Part</th><th>Qty</th></tr></thead>"
        b"<tbody><tr><td>R1 <b>10k</b></td><td>4</td></tr><tr><td>C|2</td><td>1</td></tr>"
        b"</tbody></table><p>After</p>"
    )
    (table,) = parsed.tables
    assert table.header == ["Part", "Qty"] and table.rows == [["R1 10k", "4"], ["C|2", "1"]]
    types = [b.type for b in parsed.blocks]
    assert types == [
        BlockType.PARAGRAPH,
        BlockType.TABLE,
        *[BlockType.ROW] * 3,
        BlockType.PARAGRAPH,
    ]
    assert next(b for b in parsed.blocks if b.type == BlockType.TABLE).table == 0
    assert parsed.report.tables == 1
    assert "| Part | Qty |\n| --- | --- |\n| R1 10k | 4 |\n| C\\|2 | 1 |" in str(parsed.markdown)


def test_html_t03_script_style_and_comments_are_dropped() -> None:
    marker = "S3CRET-DO-NOT-LEAK"
    parsed = run(
        f"""<html><head><style>.x{{content:"{marker}"}}</style>
        <script>var k = "{marker}";</script></head><body>
        <!-- {marker} --><p>Visible</p><script type="module">fetch("{marker}")</script>
        <noscript>{marker}</noscript><template><p>{marker}</p></template>
        <iframe src="https://example.invalid">{marker}</iframe>
        <svg><title>{marker}</title><text>{marker}</text></svg></body></html>""".encode()
    )
    assert marker not in str(parsed.markdown) and marker not in as_json(parsed)
    assert parsed.markdown == "Visible\n"


@pytest.mark.parametrize(
    "page",
    [
        b"",
        b"<html><head><title>Only a title</title></head><body>  </body></html>",
        b"<html><body><script>alert(1)</script><!-- nothing --></body></html>",
    ],
)
def test_html_t04_empty_body_is_empty(page: bytes) -> None:
    with pytest.raises(ParseError) as caught:
        run(page)
    assert caught.value.code is ErrorCode.EMPTY


def test_html_t05_non_utf8_is_invalid_encoding() -> None:
    latin1 = "<html><body><p>Café menu</p></body></html>".encode("latin-1")
    found = detect("menu.html", latin1[:HEAD_BYTES])
    assert isinstance(found, Rejected) and found.code is ErrorCode.INVALID_ENCODING
    with pytest.raises(ParseError) as caught:  # past the head detection saw: the loader refuses
        run(latin1)
    assert caught.value.code is ErrorCode.CORRUPT


@pytest.mark.parametrize("name", ["page.html", "page.HTM"])
def test_html_t05_utf8_html_is_detected_as_row_17(name: str) -> None:
    found = detect(name, PAGE)
    assert isinstance(found, Detected)
    assert (found.row_label, found.loader) == ("Filetype #17", "html")
    assert loader_for(found.detected_type) is loader_for("html")
