# FinRAG

> **Question answering over SEC 10-K and 10-Q filings that returns the figure as stated in
> the filing, cites the printed page it came from, and refuses when the filing does not
> contain the answer.**

[![CI](https://github.com/ankitsingh7392/project-ark/actions/workflows/ci.yml/badge.svg)](https://github.com/ankitsingh7392/project-ark/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB.svg?logo=python&logoColor=white)
![Postgres + pgvector](https://img.shields.io/badge/postgres-16%20%2B%20pgvector-336791.svg?logo=postgresql&logoColor=white)
![Type checked: pyright](https://img.shields.io/badge/types-pyright-2C6BED.svg)

### Status

| Milestone | Scope | State |
|-----------|-------|-------|
| 1. Scope and design | Brief, service-level objectives, API contract, C4 architecture, four ADRs | Done |
| 2. Ingestion | EDGAR downloader ✅ · page parser with printed page numbers and sections ✅ · structure-aware chunking · embedding and idempotent indexing · multi-tenancy | In progress |
| 3. Retrieval and generation | Hybrid BM25 + dense retrieval with RRF fusion · cross-encoder reranking · query rewriting · grounded generation with citation checks and refusal | Planned |
| 4. Evaluation | Retrieval and generation scored separately · calibrated LLM judge · ablation table · eval gate in CI · FinanceBench comparison | Planned |
| 5. Hardening | Tracing and per-query cost · load test against the latency budget · failure-mode tests · demo | Planned |

**Already measured:** 620 filings from 20 companies (2019–2026) downloaded and parsed into
45,816 pages, with **96.8 % of pages mapped to their printed page number**. 54 tests,
97 % line coverage, strict type checking, no network access in the test suite.

## Demo

N/A until the `/query` endpoint exists (milestone 3). What runs today is the ingestion
pipeline. This is the real output of the tool used to check golden-set answers against
the filing:

```text
$ make show DOC="AAPL 10-K FY2023" PAGE=28
── AAPL 10-K FY2023 · p. 28 · Item 8
Apple Inc.
CONSOLIDATED STATEMENTS OF OPERATIONS
(In millions, except number of shares, which are reflected in thousands, and per-share amounts)
| Years ended |
| September 30, 2023 | September 24, 2022 | September 25, 2021 |
| Net sales: |
| Products | $298,085 | $316,199 | $297,392 |
| Services | 85,200 | 78,129 | 68,425 |
| Total net sales | 383,285 | 394,328 | 365,817 |
...
```

## Problem

Equity analysts, credit officers and compliance reviewers spend a lot of time pulling
single figures out of 100–300 page filings: a segment's revenue, a margin, the change
between two years. Searching the document is slow because the figure usually sits in a
table and is worded differently from the question. General-purpose chatbots are faster
but cannot show where a number came from, so every answer still has to be checked by
hand. Wrong numbers are expensive in finance, which makes an answer without a source
almost worthless.

## Solution

FinRAG treats the citation as the product. Filings are split on their printed page
boundaries and chunked along the 10-K / 10-Q section structure, and tables are never cut
in half. Retrieval combines keyword (BM25) and dense vector search, fused with reciprocal
rank fusion and reranked by a cross-encoder. The model must return structured claims, and
each claim must cite a chunk that was actually retrieved. A claim whose citation does not
resolve is dropped, and if none remain the system refuses. Every change is scored against
a golden set written by hand from the filings, and the eval gates merges.

## Architecture

```mermaid
flowchart LR
    U[Analyst<br/>browser / API client] -->|HTTPS POST /query<br/>question, tenant| API[FastAPI<br/>app/main.py]

    subgraph tenant [Tenant-scoped zone — ADR 003]
        API -->|rewrite, decompose,<br/>extract filters| QU[Query understanding<br/>(retrieval milestone)]
        QU -->|BM25 via Postgres FTS| PG[(Postgres 16 + pgvector<br/>chunks, metadata, RLS)]
        QU -->|dense top-50| PG
        PG -->|RRF fusion| RR[Cross-encoder reranker<br/>bge-reranker-v2-m3 (later)]
        RR -->|top 5–8 chunks| GEN[Grounded generation<br/>structured claims + citations]
    end

    GEN -->|chat completion, streamed| LLM[LLM provider<br/>behind a model gateway (later)]
    GEN -->|SSE: claims, citations| U

    subgraph ingest [Ingestion pipeline — make setup]
        EDGAR[SEC EDGAR 10-K / 10-Q] -->|HTTPS, User-Agent,<br/>≤ 8 req/s| FETCH[Downloader<br/>ingest/edgar.py]
        FETCH -->|HTML + sidecar| PARSE[Page parser<br/>ingest/parse.py — ADR 004]
        PARSE -->|structure-aware chunks<br/>ADR 002| CHUNK[Chunker + metadata]
        CHUNK -->|embed, upsert by content hash| PG
    end

    API -.->|OTel traces, cost per stage| OBS[Langfuse / Phoenix<br/>(harden milestone)]
```

**Data flow.** Ingestion downloads each filing from EDGAR under its rate limit and writes
it to disk with a JSON sidecar (URL, accession number, fiscal period, SHA-256). The parser
splits it into printed pages, records the section in force on each page, and converts
tables to Markdown. The chunker embeds the pages and upserts them into Postgres, keyed by
content hash so re-runs change nothing. At query time the API binds the tenant from the
authenticated request, runs BM25 and dense search in parallel inside that tenant's rows,
fuses and reranks the results, and passes the top chunks to the model as labelled,
untrusted data. Every citation in the response is checked against the retrieved set
before it is returned. Full C4 view and sequence diagram:
[`docs/architecture.md`](docs/architecture.md).

## Results

| Metric | Target | Measured | Conditions |
|--------|-------:|---------:|------------|
| Correctly cited answers (answerable golden set) | ≥ 85 % | — | `make eval` |
| Refusal rate (unanswerable golden set) | ≥ 90 % | — | `make eval` |
| p95 time to first token, 20 concurrent users | < 3 s | — | `make bench` |
| Cost per query | — | — | `docs/cost-model.md` |

Blank on purpose. These numbers are generated by `make eval` and `make bench` and are
not recorded until the pipeline produces them (milestones 3–5). Targets come from
[`docs/brief.md`](docs/brief.md).

Ingestion figures measured on the full corpus (2026-10-20, ADR 004):

| Measure | Value |
|---------|------:|
| Filings (20 companies, 10-K + 10-Q, 2019–2026) | 620 |
| Pages | 45,816 |
| Pages mapped to their printed page number | 96.8 % |
| Filings whose XBRL fiscal-period tags were wrong or missing (corrected) | 23 |

## Quickstart

**Prerequisites:** Python 3.12, [uv](https://github.com/astral-sh/uv), Docker (for
Postgres), GNU Make.

| Variable | Required for | Example |
|----------|--------------|---------|
| `SEC_USER_AGENT` | `make corpus` | `"Your Name you@example.com"` (EDGAR rejects anonymous clients) |
| `DATABASE_URL` | the API's database check | `postgresql://finrag:finrag@localhost:5432/finrag` |
| `LLM_PROVIDER`, `ANTHROPIC_API_KEY` | generation (milestone 3) | `anthropic`, `replace-me` |
| `LOG_LEVEL` | logging | `info` |

```bash
cd apps/finrag
cp .env.example .env          # set SEC_USER_AGENT
make setup                    # uv sync --frozen --dev
make test                     # unit + integration tests, no network, no model
make up && make test-smoke    # Postgres (pgvector) + API via Docker Compose, then GET /health
make corpus                   # download the 620-filing corpus from EDGAR, about 5 minutes
```

## Usage

**Health check**

```text
$ curl -i http://localhost:8000/health
HTTP/1.1 200 OK
x-request-id: 1e4ff93c-0a68-4990-a2aa-002b6e83cf3f
{"status":"ok","version":"0.1.0","db":"not_configured"}
```

`db` is `up`, `down` or `not_configured`. If the database is down the endpoint still
answers 200 with `"status": "degraded"` rather than failing.

**Download filings**

```bash
make corpus                                      # every ticker in data/corpus.txt
uv run python -m ingest.fetch AAPL MSFT --since 2022-01-01
```

Re-running skips filings already on disk. Every failure is listed and the exit code is 1,
so a partial corpus is never silent.

**Find the page a figure is on**

```text
$ make show DOC="AAPL 10-K FY2023" FIND="total net sales"
   p. 20  Item 7    The Company's total net sales were $383.3 billion and net income was $97.0 billion during 2023.
   p. 21  Item 7    | Total net sales | $383,285 | (3)% | $394,328 | 8% | $365,817 |
   ...
14 matching lines
```

**Read a page**, tables rendered as Markdown: `make show DOC="AAPL 10-K FY2023" PAGE=28`
(see [Demo](#demo)). `PAGE='#30'` selects the 30th page in the file instead of the printed
label.

## Evaluation

- **Dataset:** [`data/golden_set.jsonl`](data/golden_set.jsonl). Questions and answers
  written by hand from the filings before the system exists, each with document, printed
  page and section. Schema and validation: [`evals/golden.py`](evals/golden.py).
- **Mix:** 30 % simple lookup · 25 % table extraction · 20 % multi-hop · 10 % comparative
  · 15 % unanswerable (the system must refuse).
- **Metric:** an answer counts only if the figure is correct **and** its citation resolves
  to the page that contains it. A right number with a fabricated citation is a failure.
  Retrieval (recall@k) and generation (faithfulness, correctness) are scored separately so
  a regression can be traced to its stage.
- **Today:** `make eval` validates every row and reports the category mix. The set has
  5 of a planned 150+ rows. No baseline is recorded until there are 150 rows checked
  against the source page, so there is nothing to gate on yet.

```text
$ make eval
golden set: golden_set.jsonl  sha256=d9ef275a6501  n=5  verified=1
  simple_lookup     20.0%  (target 30%)
  ...
golden set has 5 rows; need >= 150 before a baseline is recorded
```

## Observability

Logs are structured with `structlog`. Every request gets an `X-Request-ID` (taken from the
caller or generated), which is bound to every log line and returned in the response
header. Database health failures log the exception type only, never the connection
string. Per-stage timing, token and cost accounting, and OpenTelemetry traces come with
milestone 5.

## Failure behaviour

| Failure | Behaviour | Test |
|---------|-----------|------|
| Database unreachable | `/health` returns 200 with `status: degraded`, `db: down`; no 500 | `tests/integration/test_failures.py` |
| EDGAR returns 429 / 5xx | Bounded retries with backoff, then `EdgarError` naming the filing | `tests/unit/test_edgar.py` |
| Some filings fail to download | Every failure listed, exit code 1, completed downloads kept | `tests/integration/test_ingest_cli.py` |
| `SEC_USER_AGENT` missing | Refuses to start; EDGAR would block the client anyway | `tests/unit/test_edgar.py` |

The full failure table (LLM timeouts, malformed model output, unresolvable citations)
arrives with the query path in `docs/failure-modes.md`.

## Cost

N/A until generation exists. `docs/cost-model.md` will break cost per query down by
embedding, reranking and LLM tokens, using token counts measured by `make bench`.
Ingestion uses only the free EDGAR API.

## Security

- **Untrusted inputs:** both the user's question and retrieved filing text are treated as
  untrusted. Filing text is delimited and labelled as data in the prompt to limit indirect
  prompt injection.
- **Tenant isolation (ADR 003):** the tenant filter is applied in the data-access layer from
  the authenticated context, never passed by the caller, with Postgres row-level security
  as a second layer.
- **Input validation:** every request and response is a Pydantic model with length limits
  ([`app/schemas.py`](app/schemas.py)).
- **Model output:** parsed against `QueryResponse`; citations that do not resolve to a
  retrieved chunk are dropped.
- **Secrets and container:** configuration comes only from the environment, `.env` is
  git-ignored, the repository is scanned with gitleaks, and the container runs as a
  non-root user.

## Limitations

- Only ingestion works. There is no chunking, retrieval or answering yet; the API serves
  `/health` only.
- 3.2 % of pages have no printed page number and are cited by section and position instead
  ("Item 7, page 31 of document"). This covers every Procter & Gamble 10-Q before mid-2023
  and ExxonMobil's 2026 filings, which have no page-break markers.
- Fiscal years and quarters are derived from each company's 10-K year ends rather than the
  filer's XBRL tags, which are wrong or missing on 23 of the 620 filings.
- Page labels can be non-numeric ("F-3", "ii"), so `Citation.page` changes from an
  integer to a string label in the chunking milestone.
- Page splitting runs regular expressions over the raw HTML. A page-break style on an
  element that also holds content moves that content to the next page.
- Scope is SEC EDGAR filings from 2019 on. No market data, forecasts or advice.

## Decisions

- [ADR 001](docs/adr/001-vector-store-pgvector.md): Postgres + pgvector as the only datastore, for vectors, full-text search and tenancy
- [ADR 002](docs/adr/002-structure-aware-chunking.md): chunk on filing structure and never split a table
- [ADR 003](docs/adr/003-tenant-boundary-repository-layer.md): enforce the tenant boundary in the repository layer, backed by row-level security
- [ADR 004](docs/adr/004-cite-printed-page-with-section-fallback.md): cite the printed page number, fall back to the section

## Project structure

```
apps/finrag/
├── app/
│   ├── main.py              # FastAPI app: request-ID middleware, /health
│   ├── schemas.py           # API contract: QueryRequest, QueryResponse, Claim, Citation
│   └── config.py            # Settings from environment / .env
├── ingest/
│   ├── edgar.py             # EDGAR client: ticker → CIK, filing listing, rate-limited download
│   ├── parse.py             # HTML → printed pages, page labels, sections, Markdown tables
│   ├── fetch.py             # CLI: download the corpus (make corpus)
│   └── show.py              # CLI: search and read a filing page by page (make show)
├── evals/
│   ├── golden.py            # Golden-set schema, loader, category mix
│   └── run_eval.py          # Eval runner and future merge gate (make eval)
├── data/
│   ├── golden_set.jsonl     # Hand-written Q&A with page-level sources
│   ├── corpus.txt           # The 20 tickers and why each was chosen
│   └── filings/             # Downloaded filings + JSON sidecars (git-ignored)
├── docs/
│   ├── brief.md             # User, job to be done, service-level objectives, scope
│   ├── architecture.md      # C4 container diagram, request sequence, trust boundaries
│   └── adr/                 # Architecture decision records 001–004
├── tests/
│   ├── unit/                # Parser, EDGAR client (mocked transport), golden-set schema
│   ├── integration/         # API, failure modes, ingestion CLIs
│   └── fixtures/            # Minimal 10-K HTML for parser tests
├── CHECKLIST.md             # Definition of done, with evidence per item
├── Dockerfile               # Non-root API image
├── docker-compose.yml       # Postgres 16 + pgvector, API
└── Makefile                 # setup · up · down · test · lint · typecheck · eval · bench · corpus · show
```
