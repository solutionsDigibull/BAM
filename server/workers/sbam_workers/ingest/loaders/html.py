"""HTML (Filetype #17): a saved web page, an exported wiki or help page, read as Markdown.

stdlib `html.parser` only; nothing is fetched and nothing runs. The content of script, style,
noscript, template, iframe, svg and head is dropped, and so are comments; `<title>` becomes the
first heading when the body has no `<h1>`. Headings, paragraphs (p, div, section, article, ...),
list items and `<pre>` blocks become blocks with the source line they start on. A `<table>` becomes
a table (its first row is the header) with one row block per row, like a CSV or a Word table.
Links keep their text; the URL is dropped. Entities are decoded.
"""

from html.parser import HTMLParser

from sbam_contracts.api import ErrorCode
from sbam_contracts.documents import Block, BlockType, ParseReport, Table

from sbam_workers.ingest.loaders.base import (
    BEAT_EVERY,
    Heartbeat,
    Parsed,
    ParseError,
    decode,
    gfm_table,
)

_SKIP = frozenset({"script", "style", "noscript", "template", "iframe", "svg", "head"})
_HEADINGS = {f"h{n}": n for n in range(1, 7)}
# ponytail: the common block tags; an unknown one is inline, its text joins the paragraph
_BREAKS = frozenset(
    {"p", "div", "section", "article", "main", "header", "footer", "nav", "aside", "blockquote"}
    | {"ul", "ol", "dl", "dt", "dd", "li", "pre", "hr", "form", "figure", "figcaption", "address"}
    | {"table", "body", "html"}
    | set(_HEADINGS)
)


def load_html(data: bytes, beat: Heartbeat) -> Parsed:
    reader = _Reader(beat)
    try:
        reader.feed(decode(data))
        reader.close()
    except ParseError:
        raise
    except Exception:  # html.parser is lenient; anything it still raises means a broken file
        raise ParseError(ErrorCode.CORRUPT, "the file is not readable HTML") from None
    blocks, tables, markdown = reader.result()
    if not blocks:
        raise ParseError(ErrorCode.EMPTY, "the file has no text")
    return Parsed(
        blocks=blocks,
        tables=tables,
        markdown="\n\n".join(markdown) + "\n",
        report=ParseReport(tables=len(tables)),
    )


class _Reader(HTMLParser):
    def __init__(self, beat: Heartbeat) -> None:
        super().__init__(convert_charrefs=True)
        self.beat, self.events = beat, 0
        self.skip = 0  # depth inside dropped elements
        self.head = False
        self.title: list[str] | None = None  # collecting `<title>` text
        self.title_text, self.title_line = "", 1
        self.blocks: list[Block] = []
        self.tables: list[Table] = []
        self.markdown: list[str] = []
        self.text: list[str] = []  # the open block's text
        self.line = 1  # the source line the open block starts on
        self.kind, self.level = BlockType.PARAGRAPH, 0  # what the open block will become
        self.pre = 0
        self.table_depth = 0  # a nested table's text goes into the outer cell
        self.rows: list[list[str]] = []
        self.cell: list[str] | None = None
        self.table_line = 1

    # -- events ----------------------------------------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tick()
        if tag == "body":
            self.skip, self.head = 0, False  # a `<head>` that was never closed ends here
        if tag in _SKIP:
            self.skip += 1
            self.head = self.head or tag == "head"
            return
        if tag == "title":  # the page's, not an `<svg>`'s
            if not self.title_text and (self.head or not self.skip):
                self.title = []
            return
        if self.skip:
            return
        if tag == "table":
            self.table_depth += 1
            if self.table_depth == 1:
                self._flush()
                self.rows, self.cell, self.table_line = [], None, self.getpos()[0]
                return
        if self.table_depth:
            if self.table_depth == 1 and tag == "tr":
                self._end_cell()
                self.rows.append([])
            elif self.table_depth == 1 and tag in ("td", "th"):
                self._end_cell()
                self.cell = []
            elif self.cell is not None and (tag == "br" or tag in _BREAKS):
                self.cell.append(" ")
            return
        if tag == "br":
            self.text.append("\n")
        elif tag == "code" and not self.pre:
            self.text.append("`")
        elif tag in _BREAKS:
            self._flush()
            if tag in _HEADINGS:
                self.kind, self.level = BlockType.HEADING, _HEADINGS[tag]
            elif tag == "li":
                self.kind = BlockType.LIST_ITEM
            elif tag == "pre":
                self.pre += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _SKIP:  # `<svg/>`, `<iframe/>`: nothing inside to drop
            super().handle_startendtag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        self._tick()
        if tag in _SKIP:
            self.skip = max(self.skip - 1, 0)
            self.head = self.head and tag != "head"
            return
        if tag == "title" and self.title is not None:
            self.title_text = " ".join("".join(self.title).split())
            self.title = None
            return
        if self.skip:
            return
        if self.table_depth:
            if tag == "table":
                self.table_depth -= 1
                if not self.table_depth:
                    self._end_table()
            elif self.table_depth == 1 and tag in ("td", "th"):
                self._end_cell()
            return
        if tag == "code" and not self.pre:
            self.text.append("`")
        elif tag in _BREAKS:
            self._flush()
            if tag == "pre":
                self.pre = max(self.pre - 1, 0)

    def handle_data(self, data: str) -> None:
        self._tick()
        if self.title is not None:
            self.title.append(data)
            self.title_line = self.getpos()[0]
        elif self.skip:
            return
        elif self.cell is not None:
            self.cell.append(data)
        elif not self.table_depth:  # text in a table but outside a cell is layout noise
            if not "".join(self.text).strip():
                self.line = self.getpos()[0]
            self.text.append(data)

    # comments, `<!DOCTYPE>`, `<?...>` and CDATA are never handled: they are dropped

    # -- output ----------------------------------------------------------------------------------
    def result(self) -> tuple[list[Block], list[Table], list[str]]:
        self._flush()
        if self.table_depth:  # a table that was never closed
            self._end_table()
        has_h1 = any(b.type == BlockType.HEADING and b.level == 1 for b in self.blocks)
        if self.title_text and not has_h1 and self.blocks:  # a title alone is still EMPTY
            title = Block(
                type=BlockType.HEADING, text=self.title_text, level=1, line=self.title_line
            )
            self.blocks.insert(0, title)
            self.markdown.insert(0, f"# {self.title_text}")
        return self.blocks, self.tables, self.markdown

    def _tick(self) -> None:
        self.events += 1
        if self.events % BEAT_EVERY == 0:
            self.beat()

    def _flush(self) -> None:
        raw = "".join(self.text)
        if self.pre:
            text = raw.strip("\n")
            if text.strip():
                self._block(BlockType.PARAGRAPH, text, f"```\n{text}\n```")
        else:
            lines = (" ".join(part.split()) for part in raw.split("\n"))
            text = "\n".join(line for line in lines if line)
            if text and self.kind == BlockType.HEADING:
                self._block(BlockType.HEADING, text, f"{'#' * self.level} {text}", self.level)
            elif text and self.kind == BlockType.LIST_ITEM:
                self._block(BlockType.LIST_ITEM, text, f"- {text}")
            elif text:
                self._block(BlockType.PARAGRAPH, text, text)
        self.text, self.kind, self.level = [], BlockType.PARAGRAPH, 0

    def _block(self, kind: BlockType, text: str, markdown: str, level: int | None = None) -> None:
        self.blocks.append(Block(type=kind, text=text, level=level, line=self.line))
        self.markdown.append(markdown)

    def _end_cell(self) -> None:
        if self.cell is not None:
            if not self.rows:  # a cell with no `<tr>` around it
                self.rows.append([])
            self.rows[-1].append(" ".join("".join(self.cell).split()))
            self.cell = None

    def _end_table(self) -> None:
        self._end_cell()
        self.table_depth = 0
        rows = [r for r in self.rows if any(r)]
        self.rows = []
        if not rows:
            return
        header, body = rows[0], rows[1:]
        index = len(self.tables)
        self.blocks.append(Block(type=BlockType.TABLE, text="", line=self.table_line, table=index))
        for row in rows:
            self.blocks.append(
                Block(type=BlockType.ROW, text=" | ".join(row), line=self.table_line)
            )
        self.tables.append(Table(header=header, rows=body, start_line=self.table_line))
        self.markdown.append("".join(gfm_table(header, body)).rstrip("\n"))
