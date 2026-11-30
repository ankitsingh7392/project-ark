"""Look inside a downloaded filing, page by page — the tool for verifying golden-set rows.

uv run python -m ingest.show --list
uv run python -m ingest.show "AAPL 10-K FY2023"                       # page index
uv run python -m ingest.show "AAPL 10-K FY2023" --find "total net sales"
uv run python -m ingest.show "AAPL 10-K FY2023" --page 28             # printed page 28
uv run python -m ingest.show "AAPL 10-K FY2023" --page '#30'          # 30th page in file
"""

import argparse
import json
import sys
from pathlib import Path

from app.config import settings

from ingest.edgar import document_name
from ingest.parse import Page, parse_filing


def catalogue(root: Path) -> dict[str, Path]:
    """Document name → downloaded HTML path, from the sidecars written by ingest.fetch."""
    docs = {}
    for meta_path in sorted(root.glob("*/*.json")):
        meta = json.loads(meta_path.read_text())
        docs[document_name(meta)] = meta_path.with_suffix(".htm")
    return docs


def find_page(pages: list[Page], ref: str) -> Page | None:
    if ref.startswith("#"):
        return next((p for p in pages if str(p.seq) == ref[1:]), None)
    return next((p for p in pages if p.label == ref), None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="ingest.show", description=(__doc__ or "").strip().splitlines()[0]
    )
    ap.add_argument("document", nargs="?", help="e.g. 'AAPL 10-K FY2023'")
    ap.add_argument("--list", action="store_true", help="list downloaded documents")
    ap.add_argument("--find", help="case-insensitive text to search for")
    ap.add_argument("--page", help="printed page label, or #N for the Nth page in the file")
    ap.add_argument("--root", type=Path, default=Path(settings.filings_dir))
    args = ap.parse_args(argv)

    docs = catalogue(args.root)
    if args.list or not args.document:
        for name in docs:
            print(name)
        print(f"{len(docs)} documents in {args.root}", file=sys.stderr)
        return 0

    path = docs.get(args.document)
    if path is None:
        print(f"not downloaded: {args.document!r} (try --list)", file=sys.stderr)
        return 1
    pages = parse_filing(path.read_text(encoding="utf-8", errors="replace"))

    if args.page:
        page = find_page(pages, args.page)
        if page is None:
            print(f"no page {args.page!r} in {args.document}", file=sys.stderr)
            return 1
        print(f"── {args.document} · {page.locator} · {', '.join(page.sections) or '-'}")
        print(page.text)
        return 0

    if args.find:
        needle = args.find.lower()
        hits = 0
        for p in pages:
            for line in p.text.splitlines():
                if needle in line.lower():
                    hits += 1
                    print(f"{p.locator:>8s}  {(p.sections or ['-'])[-1]:8s}  {line[:160]}")
        print(f"{hits} matching lines", file=sys.stderr)
        return 0 if hits else 1

    for p in pages:
        first = p.text.split("\n", 1)[0][:70]
        print(f"#{p.seq:<4d}{p.label or '-':>6s}  {', '.join(p.sections):24s}  {first}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
