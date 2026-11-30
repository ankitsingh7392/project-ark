"""The two ingestion commands end to end, with EDGAR replaced by a fake client."""

import json
import shutil
from pathlib import Path

import pytest
from ingest import fetch, show
from ingest.edgar import EdgarError, FilingRef

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_10k.htm"


class FakeClient:
    def __init__(self, user_agent: str | None, fail_download: bool = False) -> None:
        self.fail_download = fail_download

    def ticker_map(self) -> dict[str, int]:
        return {"ACME": 1}

    def list_filings(self, ticker, cik, forms, since) -> list[FilingRef]:
        return [
            FilingRef(
                ticker, cik, "10-K", "0000000001-24-000001", "2024-11-01", "2024-09-28", "a.htm"
            )
        ]

    def download(self, ref: FilingRef, root: Path) -> tuple[Path, bool]:
        if self.fail_download:
            raise EdgarError("GET → 404")
        return root / ref.ticker / f"{ref.stem}.htm", True


def test_fetch_reads_corpus_and_reports(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(fetch, "EdgarClient", FakeClient)
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("# comment\nacme   # inline comment\n\n")
    assert fetch.main(["--corpus", str(corpus), "--out", str(tmp_path)]) == 0
    assert "downloaded 1, already present 0, failed 0" in capsys.readouterr().out


def test_corpus_lines_may_pin_a_cik(tmp_path: Path):
    corpus = tmp_path / "corpus.txt"
    corpus.write_text("AAPL\nXOM 34088  # reorganised\n")
    assert fetch.read_corpus(corpus) == [("AAPL", None), ("XOM", 34088)]


def test_fetch_partial_failure_is_not_silent(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(fetch, "EdgarClient", lambda ua: FakeClient(ua, fail_download=True))
    assert fetch.main(["ACME", "NOPE", "--out", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "FAILED NOPE: unknown ticker" in err
    assert "FAILED ACME 10-K 2024-09-28: GET → 404" in err


def test_fetch_without_user_agent_exits_cleanly(monkeypatch, capsys):
    monkeypatch.setattr(fetch.settings, "sec_user_agent", None)
    assert fetch.main(["AAPL"]) == 1
    assert "SEC_USER_AGENT" in capsys.readouterr().err


def test_fetch_needs_tickers():
    with pytest.raises(SystemExit):
        fetch.main([])


@pytest.fixture
def filings(tmp_path: Path) -> Path:
    (tmp_path / "ACME").mkdir()
    shutil.copy(FIXTURE, tmp_path / "ACME" / "10-K_2023-09-30_x.htm")
    meta = {"ticker": "ACME", "form": "10-K", "fiscal_year": "2023", "fiscal_period": "FY"}
    (tmp_path / "ACME" / "10-K_2023-09-30_x.json").write_text(json.dumps(meta))
    return tmp_path


def test_show_lists_documents(filings: Path, capsys):
    assert show.main(["--list", "--root", str(filings)]) == 0
    assert capsys.readouterr().out.strip() == "ACME 10-K FY2023"


def test_show_page_index(filings: Path, capsys):
    assert show.main(["ACME 10-K FY2023", "--root", str(filings)]) == 0
    assert "Item 1A, Item 7" in capsys.readouterr().out


def test_show_find_prints_locator_and_section(filings: Path, capsys):
    assert show.main(["ACME 10-K FY2023", "--find", "net sales", "--root", str(filings)]) == 0
    out = capsys.readouterr().out
    assert "p. 3" in out and "Item 7" in out and "$1,234" in out


def test_show_find_with_no_hits_exits_1(filings: Path):
    assert show.main(["ACME 10-K FY2023", "--find", "dividends", "--root", str(filings)]) == 1


@pytest.mark.parametrize("ref", ["3", "#5"])
def test_show_page_by_label_or_position(filings: Path, capsys, ref: str):
    assert show.main(["ACME 10-K FY2023", "--page", ref, "--root", str(filings)]) == 0
    assert capsys.readouterr().out.startswith("── ACME 10-K FY2023 · p. 3 · Item 1A, Item 7")


def test_show_unknown_page_or_document(filings: Path):
    assert show.main(["ACME 10-K FY2023", "--page", "99", "--root", str(filings)]) == 1
    assert show.main(["ACME 10-K FY2019", "--root", str(filings)]) == 1
