"""Download 10-K / 10-Q filings from SEC EDGAR into data/filings/<TICKER>/.

    uv run python -m ingest.fetch AAPL MSFT
    uv run python -m ingest.fetch --corpus data/corpus.txt --since 2019-01-01

Re-running is safe: filings already on disk are skipped. A partial corpus is never silent:
every failure is listed and the exit code is 1.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

from app.config import settings

from ingest.edgar import EdgarClient, EdgarError, normalize_sidecars


def read_corpus(path: Path) -> list[tuple[str, int | None]]:
    """Lines of "TICKER" or "TICKER CIK". A CIK pins the company when EDGAR's ticker map
    points somewhere else, e.g. after a reorganisation into a new holding company."""
    entries = []
    for line in path.read_text().splitlines():
        parts = line.split("#", 1)[0].split()
        if parts:
            entries.append((parts[0].upper(), int(parts[1]) if len(parts) > 1 else None))
    return entries


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="ingest.fetch", description=(__doc__ or "").strip().splitlines()[0]
    )
    ap.add_argument("tickers", nargs="*", help="e.g. AAPL MSFT")
    ap.add_argument("--corpus", type=Path, help="file with one ticker per line")
    ap.add_argument("--forms", nargs="+", default=["10-K", "10-Q"])
    ap.add_argument("--since", type=date.fromisoformat, default=date(2019, 1, 1))
    ap.add_argument("--out", type=Path, default=Path(settings.filings_dir))
    args = ap.parse_args(argv)

    tickers: list[tuple[str, int | None]] = [(t.upper(), None) for t in args.tickers]
    if args.corpus:
        tickers += read_corpus(args.corpus)
    if not tickers:
        ap.error("give tickers or --corpus")

    try:
        client = EdgarClient(settings.sec_user_agent)
        ciks = client.ticker_map()
    except EdgarError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    failures: list[str] = []
    new = skipped = 0
    for ticker, pinned in dict.fromkeys(tickers):
        cik = pinned or ciks.get(ticker)
        if cik is None:
            failures.append(f"{ticker}: unknown ticker")
            continue
        try:
            refs = client.list_filings(ticker, cik, set(args.forms), args.since)
        except EdgarError as exc:
            failures.append(f"{ticker}: listing failed: {exc}")
            continue
        for ref in refs:
            try:
                _, downloaded = client.download(ref, args.out)
            except EdgarError as exc:
                failures.append(f"{ticker} {ref.form} {ref.report_date}: {exc}")
                continue
            new += downloaded
            skipped += not downloaded
        company_dir = args.out / ticker
        fixed = normalize_sidecars(company_dir) if company_dir.is_dir() else 0
        print(
            f"{ticker:6s} {len(refs):3d} filings"
            + (f", {fixed} fiscal labels set" if fixed else "")
        )

    print(f"downloaded {new}, already present {skipped}, failed {len(failures)} → {args.out}")
    for f in failures:
        print(f"  FAILED {f}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
