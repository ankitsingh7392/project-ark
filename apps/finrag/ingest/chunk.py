"""Structure-aware chunking (ADR 002): chunks stay inside one page, so every chunk cites
exactly one page (ADR 004); a Markdown table is never split; each chunk starts with a
breadcrumb header so the embedding knows which filing and section it came from.

Token counts are estimated as words / 0.75 (about 1.33 tokens per English word). That is
close enough to size chunks; exact counts come from the tokenizer when cost matters.
"""

from dataclasses import dataclass

from ingest.parse import Page

MAX_TOKENS = 600
OVERLAP_TOKENS = 75  # ~12 % of MAX_TOKENS, inside ADR 002's 10–15 %


@dataclass(frozen=True)
class Chunk:
    document: str  # e.g. "AAPL 10-K FY2023"
    page_seq: int
    page_label: str | None  # printed page number, matched against the golden set
    section: str | None
    text: str  # breadcrumb header + body; this is what gets embedded


def tokens(text: str) -> int:
    return round(len(text.split()) / 0.75)


def blocks(page_text: str) -> list[str]:
    """Split a page into blocks: each run of table lines ("| ... |") is one block, every
    other line is its own block. A table block is never cut."""
    out: list[str] = []
    table: list[str] = []
    for line in page_text.splitlines():
        if line.startswith("| "):
            table.append(line)
            continue
        if table:
            out.append("\n".join(table))
            table = []
        out.append(line)
    if table:
        out.append("\n".join(table))
    return out


def chunk_page(
    document: str,
    page: Page,
    max_tokens: int = MAX_TOKENS,
    overlap_tokens: int = OVERLAP_TOKENS,
) -> list[Chunk]:
    section = page.sections[-1] if page.sections else None
    header = f"{document} · {section or 'front matter'} · {page.locator}"

    def make(body: list[str]) -> Chunk:
        return Chunk(document, page.seq, page.label, section, header + "\n" + "\n".join(body))

    chunks: list[Chunk] = []
    current: list[str] = []
    size = 0
    for block in blocks(page.text):
        n = tokens(block)
        if current and size + n > max_tokens:
            chunks.append(make(current))
            # Overlap: carry the last few text lines (never a table) into the next chunk.
            carry: list[str] = []
            carried = 0
            for prev in reversed(current):
                if prev.startswith("| ") or carried + tokens(prev) > overlap_tokens:
                    break
                carry.insert(0, prev)
                carried += tokens(prev)
            current, size = carry, carried
        current.append(block)  # a table bigger than max_tokens becomes one oversized chunk
        size += n
    if current:
        chunks.append(make(current))
    return chunks


def chunk_filing(document: str, pages: list[Page], **kw: int) -> list[Chunk]:
    return [c for page in pages for c in chunk_page(document, page, **kw)]
