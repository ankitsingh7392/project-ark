# 004. Cite the printed page number, fall back to the section

- **Status:** Proposed
- **Date:** 2026-10-20

## Context

The brief promises "a citation to the filing page", and `Citation.page` is an integer. But
the primary 10-K / 10-Q document on EDGAR is HTML, which has no pages. What it does have:

- an element styled `page-break-after: always` (or `-before`) at every printed page
  boundary, left there by the filing software;
- the printed page number in a footer (last line before the break) or a header (first
  line after it), as a bare number ("28", "12."), beside the filer's name ("Apple Inc. |
  2023 Form 10-K | 28", "The Procter & Gamble Company 9"), or as a one-row table
  ("| JPMorgan Chase & Co./2023 Form 10-K | 49 |", alternating sides).

Measured with `ingest/parse.py` on the full corpus, 2026-10-20: 620 filings (20 companies,
10-K and 10-Q, 2019–2026), 45,816 pages, **96.8 % labelled**; every company's median
filing is 89–100 % labelled. Unlabelled pages are mostly covers and tables of contents. Exceptions:
Procter & Gamble's 10-Qs before mid-2023 print no page numbers at all, and ExxonMobil's
2026 filings have no page-break markers (one page per document). Bank of America numbers
its cover pages 1, 2 and restarts at 1; after the fix below, no document has a repeated
label.

## Decision

We will split each filing on its page-break markers and cite the **printed page label** the
analyst sees in the filing ("p. 28"). A label is trusted only if a neighbouring page agrees
(n − 1 before or n + 1 after), which rejects the table of contents and stray table values,
and a label that repeats is kept only in the longest consecutive run.
When a page has no trusted label we cite the **section and position** instead
("Item 7, page 31 of document"). Every page also keeps `seq`, its 1-based position in the
file, as the stable internal key.

## Alternatives

| Option | Why rejected |
|--------|--------------|
| Render the HTML to PDF (headless Chromium) and cite the PDF page | Page numbers depend on the renderer, paper size and fonts, so they drift from what the analyst sees in the filing; adds a browser to ingestion. |
| Cite only the section ("Item 8") | Stable, but Item 8 is often 40+ pages; the analyst still has to search for the figure. Kept as the fallback. |
| Cite `seq` (position in file) | Always available but off by one or two from the printed number (cover, table of contents), which reads as an error to the user. |
| Use the filing's PDF exhibit when present | Most filers do not attach one, so this does not cover the corpus. |

## Consequences

**Positive:** citations match what a person sees when they open the filing; the golden set
can be checked page by page (`make show`); sections come from the same pass, at no extra cost.

**Negative, debt accepted:** labels can be non-numeric ("F-3", "ii"), so `Citation.page: int`
and the golden set's `Source.page: int | None` must become a string label plus section in
the chunking milestone; a filing with no page-break markers becomes one page, so its
section citation must come from the chunk, not the page; the split is regex over raw HTML,
so a `page-break-after` on a `<div>` with content puts that content on the next page.

**Revisit when:** labelled-page coverage on the corpus drops below 90 %, or more filers
drop page-break markers the way ExxonMobil did in 2026.
