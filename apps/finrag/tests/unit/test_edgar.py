"""EDGAR client against a mock transport: no network, no sleeping."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from ingest.edgar import (
    EdgarClient,
    EdgarError,
    FilingRef,
    document_name,
    fiscal_calendar,
    normalize_sidecars,
)

UA = "FinRAG test test@example.com"

RECENT = {
    "accessionNumber": ["0000000001-24-000003", "0000000001-24-000002", "0000000001-18-000001"],
    "filingDate": ["2024-11-01", "2024-08-01", "2018-11-01"],
    "reportDate": ["2024-09-28", "2024-06-29", "2018-09-29"],
    "form": ["10-K", "8-K", "10-K"],
    "primaryDocument": ["acme-20240928.htm", "acme-8k.htm", "acme-2018.htm"],
}
OLDER = {
    "accessionNumber": ["0000000001-23-000009"],
    "filingDate": ["2023-08-01"],
    "reportDate": ["2023-07-01"],
    "form": ["10-Q"],
    "primaryDocument": ["acme-20230701.htm"],
}
DOC = b'<ix:nonNumeric name="dei:DocumentFiscalYearFocus" id="f">2024</ix:nonNumeric>'


def make_client(handler) -> EdgarClient:
    return EdgarClient(UA, transport=httpx.MockTransport(handler), min_interval_s=0, backoff_s=0)


def edgar(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/files/company_tickers.json":
        return httpx.Response(200, json={"0": {"cik_str": 1, "ticker": "acme", "title": "Acme"}})
    if path == "/submissions/CIK0000000001.json":
        files = [
            {
                "name": "CIK0000000001-submissions-001.json",
                "filingFrom": "2023-01-01",
                "filingTo": "2023-12-31",
            },
            {
                "name": "CIK0000000001-submissions-002.json",
                "filingFrom": "2010-01-01",
                "filingTo": "2015-12-31",
            },
        ]
        return httpx.Response(200, json={"filings": {"recent": RECENT, "files": files}})
    if path == "/submissions/CIK0000000001-submissions-001.json":
        return httpx.Response(200, json=OLDER)
    if path.startswith("/Archives/"):
        return httpx.Response(200, content=DOC)
    return httpx.Response(404)


def test_user_agent_with_contact_is_required():
    with pytest.raises(EdgarError, match="SEC_USER_AGENT"):
        EdgarClient(None)
    with pytest.raises(EdgarError, match="SEC_USER_AGENT"):
        EdgarClient("no contact")


def test_user_agent_is_sent():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["User-Agent"])
        return edgar(request)

    make_client(handler).ticker_map()
    assert seen == [UA]


def test_ticker_map_is_uppercase():
    assert make_client(edgar).ticker_map() == {"ACME": 1}


def test_list_filings_filters_forms_and_dates_and_follows_pages():
    refs = make_client(edgar).list_filings("ACME", 1, {"10-K", "10-Q"}, date(2019, 1, 1))
    assert [(r.form, r.report_date) for r in refs] == [
        ("10-K", "2024-09-28"),
        ("10-Q", "2023-07-01"),
    ]
    assert refs[0].url == (
        "https://www.sec.gov/Archives/edgar/data/1/000000000124000003/acme-20240928.htm"
    )


def test_pagination_stops_before_files_older_than_since():
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return edgar(request)

    make_client(handler).list_filings("ACME", 1, {"10-K"}, date(2019, 1, 1))
    assert "/submissions/CIK0000000001-submissions-002.json" not in asked


def ref() -> FilingRef:
    return FilingRef("ACME", 1, "10-K", "0000000001-24-000003", "2024-11-01", "2024-09-28", "a.htm")


def test_download_writes_document_and_sidecar(tmp_path: Path):
    path, downloaded = make_client(edgar).download(ref(), tmp_path)
    assert downloaded
    assert path == tmp_path / "ACME" / "10-K_2024-09-28_0000000001-24-000003.htm"
    meta = json.loads(path.with_suffix(".json").read_text())
    assert meta["fiscal_year"] == "2024"
    assert meta["fiscal_period"] == "FY"
    assert document_name(meta) == "ACME 10-K FY2024"


def test_download_is_idempotent(tmp_path: Path):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return edgar(request)

    client = make_client(handler)
    client.download(ref(), tmp_path)
    _, downloaded = client.download(ref(), tmp_path)
    assert not downloaded
    assert len(calls) == 1


def test_corrupted_file_is_downloaded_again(tmp_path: Path):
    client = make_client(edgar)
    path, _ = client.download(ref(), tmp_path)
    path.write_bytes(b"truncated")
    _, downloaded = client.download(ref(), tmp_path)
    assert downloaded
    assert path.read_bytes() == DOC


def test_rate_limit_is_retried_then_succeeds():
    responses = iter([httpx.Response(429), httpx.Response(503), httpx.Response(200, json={})])
    assert make_client(lambda r: next(responses)).get("https://data.sec.gov/x").status_code == 200


def test_retries_are_bounded():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429)

    with pytest.raises(EdgarError, match="after 4 attempts"):
        make_client(handler).get("https://data.sec.gov/x")
    assert len(calls) == 4


def test_network_errors_are_retried():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={})

    assert make_client(handler).get("https://data.sec.gov/x").status_code == 200


def test_not_found_fails_fast():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(404)

    with pytest.raises(EdgarError, match="404"):
        make_client(handler).get("https://data.sec.gov/x")
    assert len(calls) == 1


def test_quarterly_document_name_includes_period():
    meta = {"ticker": "AAPL", "form": "10-Q", "fiscal_year": "2024", "fiscal_period": "Q1"}
    assert document_name(meta) == "AAPL 10-Q FY2024 Q1"


def _meta(form: str, report_date: str, dei_year: str | None, dei_period: str | None = None):
    return {
        "ticker": "X",
        "form": form,
        "report_date": report_date,
        "fiscal_year": dei_year or report_date[:4],
        "fiscal_period": dei_period,
        "dei_fiscal_year": dei_year,
        "dei_fiscal_period": dei_period,
    }


def test_fiscal_calendar_overrides_a_wrong_filer_tag():
    # Home Depot: the year ended 3 Feb 2019 is fiscal 2018, but was tagged 2019
    metas = [
        _meta("10-K", "2019-02-03", "2019"),
        _meta("10-K", "2020-02-02", "2019"),
        _meta("10-K", "2021-01-31", "2020"),
    ]
    fiscal_calendar(metas)
    assert [m["fiscal_year"] for m in metas] == ["2018", "2019", "2020"]
    assert metas[0]["dei_fiscal_year"] == "2019"


def test_fiscal_calendar_handles_52_53_week_years():
    # Johnson & Johnson: years end on the Sunday nearest 31 December
    metas = [
        _meta("10-K", "2019-12-29", "2019"),
        _meta("10-K", "2021-01-03", "2020"),
        _meta("10-K", "2022-01-02", "2021"),
    ]
    fiscal_calendar(metas)
    assert [m["fiscal_year"] for m in metas] == ["2019", "2020", "2021"]


def test_fiscal_calendar_derives_quarters_between_year_ends():
    # NVIDIA: fiscal 2021 runs Feb 2020 – Jan 2021; the filer tagged Q2 2020 as "FY2020 Q2"
    metas = [
        _meta("10-K", "2020-01-26", "2020"),
        _meta("10-Q", "2020-04-26", "2020", "Q1"),
        _meta("10-Q", "2020-07-26", "2020", "Q2"),
        _meta("10-Q", "2020-10-25", "2021", "Q3"),
        _meta("10-K", "2021-01-31", "2021"),
        _meta("10-Q", "2021-05-02", None),  # after the latest 10-K
    ]
    fiscal_calendar(metas)
    names = [document_name(m) for m in metas]
    assert names == [
        "X 10-K FY2020",
        "X 10-Q FY2021 Q1",
        "X 10-Q FY2021 Q2",
        "X 10-Q FY2021 Q3",
        "X 10-K FY2021",
        "X 10-Q FY2022 Q1",
    ]


def test_fiscal_calendar_before_the_first_10k():
    # Cisco: 10-Qs from early 2019 precede the first 10-K in the window, untagged
    metas = [_meta("10-Q", "2019-01-26", "2019"), _meta("10-K", "2019-07-27", "2019")]
    fiscal_calendar(metas)
    assert document_name(metas[0]) == "X 10-Q FY2019 Q2"


def test_fiscal_calendar_without_10ks_keeps_filer_tags():
    metas = [_meta("10-Q", "2026-06-30", "2026", "Q2")]
    fiscal_calendar(metas)
    assert document_name(metas[0]) == "X 10-Q FY2026 Q2"


def test_normalize_sidecars_rewrites_only_what_changed(tmp_path: Path):
    good = _meta("10-K", "2020-02-02", "2019")
    good["fiscal_year"], good["fiscal_period"] = "2019", "FY"
    (tmp_path / "a.json").write_text(json.dumps(good, indent=2) + "\n")
    (tmp_path / "b.json").write_text(json.dumps(_meta("10-K", "2021-01-31", "2021")))
    assert normalize_sidecars(tmp_path) == 1
    assert json.loads((tmp_path / "b.json").read_text())["fiscal_year"] == "2020"
