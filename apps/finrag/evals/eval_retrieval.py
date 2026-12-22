"""Retrieval eval: does the right page reach the top k? (docs/standards/evaluation.md)

uv run python -m evals.eval_retrieval            # k=5, every answerable golden row
uv run python -m evals.eval_retrieval --k 10

Indexes every filing the golden set cites, pooled into one index (no document filter, as a
user's question would arrive), and scores each answerable question:

  hit@k     any gold page in the top k          (primary for single-page lookups)
  recall@k  share of gold pages in the top k    (primary for multi-hop / comparative)
  prec@k    share of the top k that is gold
  MRR       mean of 1 / rank of the first gold page

Unanswerable rows have no gold page, so they belong to the refusal eval, not this one.
A gold page the parser never produced is reported: that is a data bug, not a model miss.
No baseline is recorded yet, so this always exits 0 after writing its results file.
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from app.config import settings
from app.retrieval import MODEL_NAME, DenseIndex, bge_embedder
from ingest.chunk import MAX_TOKENS, OVERLAP_TOKENS, Chunk, chunk_filing
from ingest.parse import parse_filing
from ingest.show import catalogue

from evals.golden import GoldenRow, load, sha256
from evals.metrics import hit_at_k, precision_at_k, recall_at_k, reciprocal_rank

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "data" / "golden_set.jsonl"
RESULTS = ROOT / "evals" / "results"

Key = tuple[str, str]  # (document, printed page label)


def gold_keys(row: GoldenRow) -> set[Key]:
    return {(s.document, str(s.page)) for s in row.sources if s.page is not None}


def git_commit() -> str:
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], capture_output=True, text=True, cwd=ROOT).stdout

    sha = git("rev-parse", "--short", "HEAD").strip() or "unknown"
    return sha + ("-dirty" if git("status", "--porcelain").strip() else "")


def build_chunks(documents: set[str], filings_dir: Path) -> list[Chunk]:
    docs = catalogue(filings_dir)
    missing = sorted(documents - docs.keys())
    if missing:
        raise SystemExit(f"not downloaded: {missing} (run `make corpus`)")
    chunks: list[Chunk] = []
    for name in sorted(documents):
        pages = parse_filing(docs[name].read_text(encoding="utf-8", errors="replace"))
        chunks += chunk_filing(name, pages)
    return chunks


def mean(xs: list[float]) -> float | None:
    return round(statistics.fmean(xs), 3) if xs else None


def summarise(scored: list[dict]) -> dict:
    return {
        "n": len(scored),
        "hit@k": mean([s["hit"] for s in scored]),
        "recall@k": mean([s["recall"] for s in scored]),
        "precision@k": mean([s["precision"] for s in scored]),
        "mrr": mean([s["rr"] for s in scored]),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="evals.eval_retrieval")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--filings", type=Path, default=ROOT / settings.filings_dir)
    args = ap.parse_args(argv)
    k = args.k

    rows = load(GOLDEN)
    answerable = [r for r in rows if gold_keys(r)]
    documents = {doc for r in answerable for doc, _ in gold_keys(r)}
    dataset_sha = sha256(GOLDEN)
    print(
        f"golden set sha256={dataset_sha[:12]}  answerable={len(answerable)}/{len(rows)}  "
        f"verified={sum(r.verified for r in answerable)}"
    )

    t0 = time.perf_counter()
    chunks = build_chunks(documents, args.filings)
    indexed: set[Key] = {(c.document, c.page_label) for c in chunks if c.page_label}
    index = DenseIndex(chunks, bge_embedder())
    print(
        f"indexed {len(chunks)} chunks from {len(documents)} filings with {MODEL_NAME} "
        f"in {time.perf_counter() - t0:.1f}s"
    )

    scored, latencies, data_bugs = [], [], []
    for r in answerable:
        gold = gold_keys(r)
        data_bugs += [
            f"{r.id}: {d} p.{p} not produced by the parser" for d, p in sorted(gold - indexed)
        ]
        t = time.perf_counter()
        hits = index.search(r.question, k=k)
        latencies.append((time.perf_counter() - t) * 1000)
        ranked = [(h.chunk.document, h.chunk.page_label or f"#{h.chunk.page_seq}") for h in hits]
        scored.append(
            {
                "id": r.id,
                "category": r.category,
                "verified": r.verified,
                "hit": hit_at_k(ranked, gold, k),
                "recall": recall_at_k(ranked, gold, k),
                "precision": precision_at_k(ranked, gold, k),
                "rr": reciprocal_rank(ranked, gold),
                "gold": sorted(f"{d} p.{p}" for d, p in gold),
                "top": [
                    f"{d} p.{p} ({h.score:.3f})" for (d, p), h in zip(ranked, hits, strict=True)
                ],
            }
        )

    by_cat: dict[str, list[dict]] = defaultdict(list)
    for s in scored:
        by_cat[s["category"]].append(s)
    report = {
        "all": summarise(scored),
        "verified_only": summarise([s for s in scored if s["verified"]]),
        **{f"category:{c}": summarise(v) for c, v in sorted(by_cat.items())},
    }

    print(
        f"\n{'slice':28s} {'n':>3s} {'hit@' + str(k):>7s} {'recall@' + str(k):>9s} "
        f"{'prec@' + str(k):>7s} {'MRR':>6s}"
    )
    for name, m in report.items():
        cells = [
            f"{m[x]:.3f}" if m[x] is not None else "  -  "
            for x in ("hit@k", "recall@k", "precision@k", "mrr")
        ]
        print(f"{name:28s} {m['n']:3d} {cells[0]:>7s} {cells[1]:>9s} {cells[2]:>7s} {cells[3]:>6s}")
    p50 = statistics.median(latencies)
    p95 = sorted(latencies)[max(0, round(0.95 * len(latencies)) - 1)]
    print(
        f"\nsearch latency p50={p50:.1f} ms  p95={p95:.1f} ms (in-memory, CPU, excludes indexing)"
    )
    misses = [s for s in scored if not s["hit"]]
    if misses:
        print(f"\nmisses at k={k}:")
        for s in misses:
            print(f"  {s['id']} gold {', '.join(s['gold'])}\n        got  {s['top'][0]}")
    if data_bugs:
        print("\nDATA BUGS (gold page missing from the index):")
        print("\n".join("  " + b for b in data_bugs))

    commit = git_commit()
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"retrieval-{commit}.json"
    out.write_text(
        json.dumps(
            {
                "commit": commit,
                "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "dataset_sha256": dataset_sha,
                "config": {
                    "k": k,
                    "retriever": "dense",
                    "model": MODEL_NAME,
                    "chunk_max_tokens": MAX_TOKENS,
                    "chunk_overlap_tokens": OVERLAP_TOKENS,
                    "documents": sorted(documents),
                    "chunks": len(chunks),
                },
                "metrics": report,
                "latency_ms": {"p50": round(p50, 2), "p95": round(p95, 2)},
                "tokens": None,
                "cost_usd": 0.0,
                "data_bugs": data_bugs,
                "rows": scored,
            },
            indent=2,
        )
        + "\n"
    )
    print(f"\nwrote {out.relative_to(ROOT)}. No baseline yet: exit 0.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
