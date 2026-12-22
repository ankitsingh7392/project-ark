# Per-app task runner. Target names are the contract in docs/standards/toolchain.md.
.PHONY: setup up down test test-smoke lint typecheck eval eval-retrieval bench clean corpus show

setup:       ## Install deps (uv sync --frozen). The corpus is `make corpus` (network, ~5 min).
	uv sync --frozen --dev

up:          ## Start Postgres (pgvector) and the API
	docker compose up -d --build

down:        ## Stop everything `up` started
	docker compose down

test:        ## Unit + integration tests with coverage
	uv run pytest --cov=app --cov=ingest --cov-fail-under=80

test-smoke:  ## One request against the running service
	curl -fsS http://localhost:8000/health

lint:        ## ruff check + format check (config in repo root)
	uvx ruff check . && uvx ruff format --check .

typecheck:   ## pyright
	uv run pyright

eval:        ## Validate the golden set and run the eval suite (baseline not recorded yet)
	uv run python -m evals.run_eval

eval-retrieval: ## Retrieval eval: hit@5, recall@5, precision@5, MRR on the golden set (CPU, ~1 min)
	uv run python -m evals.eval_retrieval

bench:       ## N/A until there is a /query endpoint (CHECKLIST 8.2)
	@echo "N/A: no /query endpoint yet — see CHECKLIST.md 8.2"

corpus:      ## Download the 10-K / 10-Q corpus from SEC EDGAR (needs SEC_USER_AGENT in .env)
	uv run python -m ingest.fetch --corpus data/corpus.txt

show:        ## Inspect a filing: make show DOC="AAPL 10-K FY2023" FIND="total net sales" | PAGE=28
	uv run python -m ingest.show "$(DOC)" $(if $(FIND),--find "$(FIND)") $(if $(PAGE),--page "$(PAGE)")

clean:
	find . -type d \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune -exec rm -rf {} +
	rm -rf .venv
