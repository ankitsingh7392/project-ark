"""Split an EDGAR 10-K / 10-Q HTML document into pages, with printed page labels, the
section in force on each page, and tables kept whole as Markdown (ADR 002, ADR 004).

EDGAR HTML has no physical pages. Filers mark the printed page boundaries with an element
styled `page-break-after: always` (or `-before`), and print the page number in a footer
(the last line before the break) or, for some filers, a header (the first line after it).
We split on those markers and read the label from those lines.
"""

import re
import warnings
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from bs4.element import NavigableString

_PAGE_BREAK = re.compile(
    r"<(?P<tag>hr|div|p)\b[^>]*page-break-(?P<side>after|before)\s*:\s*always[^>]*>", re.I
)
# A page label on its own: "29", "12.", "F-3", "ii".
_LABEL = re.compile(r"^(\d{1,3}|[A-Z]{1,2}-\d{1,3}|[ivxlc]{1,6})\.?$")
# A label beside the filer's name: "Apple Inc. | 2023 Form 10-K | 29", "Bank of America 2018 10",
# "10 Bank of America".
_LABEL_LAST = re.compile(r"^(?P<text>.*?\S)[\s|]+(?P<label>\d{1,3}|[A-Z]{1,2}-\d{1,3})\.?$")
_LABEL_FIRST = re.compile(r"^(?P<label>\d{1,3}|[A-Z]{1,2}-\d{1,3})\s+(?P<text>\D.*)$")
_FOOTER_MAX_CHARS = 80
# A section heading on its own line: "Item 7.", "Item 1A", "Item 7. Management's ...".
_ITEM = re.compile(r"^Item\s+(\d{1,2}[A-C]?)\b\.?", re.I)
_BLOCKS = ["div", "p", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table"]
# A page listing this many distinct Items is a table of contents, not a section start.
_TOC_MIN_ITEMS = 8


@dataclass
class Page:
    seq: int  # 1-based position in the document; always present, stable for a given file
    label: str | None  # printed page number as the reader sees it; None if not found
    sections: list[str] = field(default_factory=list)  # e.g. ["Item 7", "Item 7A"]
    text: str = ""
    tables: list[str] = field(default_factory=list)  # Markdown, one entry per table

    @property
    def locator(self) -> str:
        """How a citation names this page (ADR 004)."""
        if self.label:
            return f"p. {self.label}"
        where = self.sections[-1] if self.sections else "front matter"
        return f"{where}, page {self.seq} of document"


def split_pages(html: str) -> list[str]:
    """Raw HTML fragments, one per printed page."""
    cuts = [0]
    for m in _PAGE_BREAK.finditer(html):
        # An <hr> break is an empty marker; a <div>/<p> "before" break starts the new page.
        cuts.append(m.end() if m["tag"].lower() == "hr" else m.start())
    cuts.append(len(html))
    return [html[a:b] for a, b in zip(cuts, cuts[1:], strict=False) if a < b]


def table_to_markdown(table: Tag) -> str:
    """Render a filing table as Markdown rows, rejoining the cells filers split apart:
    "$" | "383,285" → "$383,285", "(1,234" | ")" → "(1,234)", "45.0" | "%" → "45.0%"."""
    rows = []
    for tr in table.find_all("tr"):
        cells: list[str] = []
        for td in tr.find_all(["td", "th"]):
            text = re.sub(r"\(\s+|\s+\)", lambda m: m[0].strip(), _clean(td.get_text(" ")))
            if not text:
                continue
            if cells and (text in {"%", ")", ")%", "%)"} or cells[-1] in {"$", "(", "$("}):
                cells[-1] += text
            else:
                cells.append(text)
        if cells:
            rows.append("| " + " | ".join(cells) + " |")
    return "\n".join(rows)


def page_text(fragment: str) -> tuple[str, list[str]]:
    """Visible text of one page with tables replaced by Markdown, plus the tables."""
    with warnings.catch_warnings():
        # Inline-XBRL documents start with an XML declaration; the HTML parser is right here.
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(fragment, "lxml")
    for hidden in soup.find_all(["ix:header", "script", "style"]):
        hidden.decompose()
    for el in soup.find_all(style=re.compile(r"display\s*:\s*none", re.I)):
        el.decompose()
    tables = []
    for table in soup.find_all("table"):
        md = table_to_markdown(table)
        if md:
            tables.append(md)
        table.replace_with(NavigableString(f"\n{md}\n" if md else "\n"))
    for el in soup.find_all(_BLOCKS):
        el.insert_after("\n")
    lines = (_clean(line) for line in soup.get_text("").splitlines())
    return "\n".join(line for line in lines if line), tables


def parse_filing(html: str) -> list[Page]:
    pages = []
    for seq, fragment in enumerate(split_pages(html), start=1):
        text, tables = page_text(fragment)
        if not text:
            continue
        pages.append(Page(seq=seq, label=None, text=text, tables=tables))
    _assign_labels(pages)
    _assign_sections(pages)
    return pages


def _assign_labels(pages: list[Page]) -> None:
    """Read the label from the footer, else the header, but trust a numeric label only
    when a neighbour agrees (n-1 before it or n+1 after it). That drops the table of
    contents, whose last line is the page number of the final Item, and stray values."""
    raw = []
    for p in pages:
        lines = p.text.splitlines()
        raw.append(_label_of(lines[-1]) or _label_of(lines[0]))
    for i, (p, label) in enumerate(zip(pages, raw, strict=True)):
        if label is None or not label.isdigit():
            p.label = label
            continue
        n = int(label)
        prev = raw[i - 1] if i > 0 else None
        nxt = raw[i + 1] if i + 1 < len(raw) else None
        if (prev and prev.isdigit() and int(prev) == n - 1) or (
            nxt and nxt.isdigit() and int(nxt) == n + 1
        ):
            p.label = label
    _drop_repeated_labels(pages)


def _drop_repeated_labels(pages: list[Page]) -> None:
    """Some filers number the cover pages 1, 2 and restart at 1 after the table of
    contents. A label must name one page, so where a label repeats we keep it only in the
    longest run of consecutive labels (the body) and drop it elsewhere."""
    runs: list[list[Page]] = []
    for p in pages:
        if p.label and runs and runs[-1] and _follows(runs[-1][-1].label, p.label):
            runs[-1].append(p)
        else:
            runs.append([p] if p.label else [])
    owner: dict[str, int] = {}
    for i, run in enumerate(runs):
        for p in run:
            j = owner.get(p.label or "")
            if j is None or len(run) > len(runs[j]):
                owner[p.label or ""] = i
    for i, run in enumerate(runs):
        for p in run:
            if owner[p.label or ""] != i:
                p.label = None


def _follows(prev: str | None, label: str) -> bool:
    return bool(prev and prev.isdigit() and label.isdigit() and int(label) == int(prev) + 1)


def _label_of(line: str) -> str | None:
    """The label in a header or footer line. Some filers lay it out as a small table,
    alternating sides: "| JPMorgan Chase & Co./2023 Form 10-K | 49 |" or "| 50 | JPMorgan … |"."""
    cells = _cells(line)
    if cells:
        if len(cells) > 3:
            return None
        labels = [label for c in cells if (label := _label_in(c))]
        return labels[0] if len(labels) == 1 else None
    return _label_in(line)


def _label_in(text: str) -> str | None:
    if m := _LABEL.match(text):
        return m.group(1)
    if len(text) > _FOOTER_MAX_CHARS:
        return None
    m = _LABEL_LAST.match(text) or _LABEL_FIRST.match(text)
    # Beside a name, never beside one word: "Item 16." and "Note 12" are not footers.
    if m and len(m["text"].strip(" |").split()) >= 2:
        return m["label"]
    return None


def _cells(line: str) -> list[str]:
    """Cells of a Markdown table row produced by table_to_markdown, or [] for prose."""
    if not (line.startswith("| ") and line.endswith(" |")):
        return []
    return [c.strip() for c in line[2:-2].split(" | ")]


def _assign_sections(pages: list[Page]) -> None:
    current: str | None = None
    for p in pages:
        found = []
        for line in p.text.splitlines():
            if len(line) > 150:
                continue
            # Headings are prose lines or, in some filings, the first cell of a table row.
            m = _ITEM.match((_cells(line) or [line])[0])
            if m:
                found.append(f"Item {m.group(1).upper()}")
        if len(set(found)) >= _TOC_MIN_ITEMS:
            found = []
        sections: list[str] = [current] if current else []
        for s in found:
            if s not in sections:
                sections.append(s)
            current = s
        p.sections = sections


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()
