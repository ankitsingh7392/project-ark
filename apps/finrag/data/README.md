# data/

| File | What | Committed? |
|------|------|-----------|
| `golden_set.jsonl` | Question / ground-truth pairs written **from the filings, before the system exists**. Schema in `evals/golden.py`. | Yes (< 1 MB) |
| `corpus.txt` | The tickers in the corpus, one per line, with why each is there. | Yes |
| `filings/` | Raw SEC EDGAR 10-K / 10-Q primary documents (HTML) plus a JSON sidecar each: URL, accession, period end, fiscal year and quarter (derived from the company's 10-K year ends; the filer's own tags kept as `dei_*`), SHA-256. Downloaded by `make corpus`. | No (`.gitignore`) |

## Golden-set rules

- Target mix: 30 % simple lookup · 25 % table extraction · 20 % multi-hop · 10 % comparative · 15 % unanswerable.
- `verified: true` only after a human has read the cited page. LLM-drafted rows stay `verified: false` until then.
- To verify a row: `make show DOC="AAPL 10-K FY2023" FIND="total net sales"` finds the printed page, `PAGE=28` prints it (ADR 004).
- Never write a question you already know the system answers. Write it from the document.
- `make eval` validates every row and prints the mix.
