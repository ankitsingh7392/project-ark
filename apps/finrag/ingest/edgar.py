"""SEC EDGAR client: ticker → CIK, list 10-K / 10-Q filings, download the primary document.

EDGAR rules this module follows (https://www.sec.gov/os/accessing-edgar-data):
- every request carries a User-Agent naming the requester and a contact email;
- no more than 10 requests per second (we stay at 8).

Downloads are idempotent: a filing already on disk with a matching sidecar is skipped.
"""

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import structlog

log = structlog.get_logger()

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"

RETRY_STATUSES = {429, 500, 502, 503, 504}

_FY_FOCUS = re.compile(r'name="dei:DocumentFiscalYearFocus"[^>]*>(?:\s*<[^>]+>)*\s*(\d{4})')
_PERIOD_FOCUS = re.compile(
    r'name="dei:DocumentFiscalPeriodFocus"[^>]*>(?:\s*<[^>]+>)*\s*(FY|Q[1-4])'
)


class EdgarError(RuntimeError):
    """A request failed after bounded retries, or EDGAR returned something unusable."""


@dataclass(frozen=True)
class FilingRef:
    ticker: str
    cik: int
    form: str
    accession: str  # with dashes, e.g. 0000320193-23-000106
    filing_date: str
    report_date: str
    primary_document: str

    @property
    def url(self) -> str:
        return ARCHIVE_URL.format(
            cik=self.cik,
            accession=self.accession.replace("-", ""),
            document=self.primary_document,
        )

    @property
    def stem(self) -> str:
        return f"{self.form}_{self.report_date}_{self.accession}"


class EdgarClient:
    def __init__(
        self,
        user_agent: str | None,
        transport: httpx.BaseTransport | None = None,
        min_interval_s: float = 0.125,
        max_attempts: int = 4,
        backoff_s: float = 1.0,
    ) -> None:
        if not user_agent or "@" not in user_agent:
            raise EdgarError(
                "SEC_USER_AGENT must be set to '<name> <email>' — EDGAR blocks anonymous clients"
            )
        self._http = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
            timeout=30.0,
            transport=transport,
            follow_redirects=True,
        )
        self._min_interval_s = min_interval_s
        self._max_attempts = max_attempts
        self._backoff_s = backoff_s
        self._last_request = 0.0

    def get(self, url: str) -> httpx.Response:
        reason = ""
        for attempt in range(1, self._max_attempts + 1):
            wait = self._min_interval_s - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            try:
                r = self._http.get(url)
            except httpx.TransportError as exc:
                reason = type(exc).__name__
            else:
                if r.status_code == 200:
                    return r
                if r.status_code not in RETRY_STATUSES:
                    raise EdgarError(f"GET {url} → {r.status_code}")
                reason = str(r.status_code)
            log.warning("edgar_retry", url=url, attempt=attempt, reason=reason)
            if attempt < self._max_attempts:
                time.sleep(self._backoff_s * 2 ** (attempt - 1))
        raise EdgarError(f"GET {url} failed after {self._max_attempts} attempts ({reason})")

    def ticker_map(self) -> dict[str, int]:
        rows = self.get(TICKERS_URL).json().values()
        return {row["ticker"].upper(): int(row["cik_str"]) for row in rows}

    def list_filings(self, ticker: str, cik: int, forms: set[str], since: date) -> list[FilingRef]:
        """Every filing of the given forms on or after `since`, newest first.

        The submissions endpoint returns the latest ~1000 filings inline and older ones in
        paginated files. Banks file thousands of forms a year, so their 10-Ks are often only
        in the paginated files; we follow them until they predate `since`.
        """
        sub = self.get(SUBMISSIONS_URL.format(name=f"CIK{cik:010d}.json")).json()
        refs = _refs_from_columns(ticker, cik, sub["filings"]["recent"], forms, since)
        for page in sub["filings"].get("files", []):
            if page["filingTo"] < since.isoformat():
                break
            cols = self.get(SUBMISSIONS_URL.format(name=page["name"])).json()
            refs += _refs_from_columns(ticker, cik, cols, forms, since)
        return refs

    def download(self, ref: FilingRef, root: Path) -> tuple[Path, bool]:
        """Write the primary document and a metadata sidecar. Returns (path, downloaded)."""
        out = root / ref.ticker / f"{ref.stem}.htm"
        meta_path = out.with_suffix(".json")
        if out.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text())
            if meta.get("sha256") == hashlib.sha256(out.read_bytes()).hexdigest():
                return out, False
        body = self.get(ref.url).content
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".htm.part")
        tmp.write_bytes(body)
        tmp.replace(out)
        text = body.decode("utf-8", errors="replace")
        dei_year, dei_period = _focus(_FY_FOCUS, text), _focus(_PERIOD_FOCUS, text)
        meta = {
            **asdict(ref),
            "url": ref.url,
            # Provisional until fiscal_calendar() sees the company's other filings.
            "fiscal_year": dei_year or ref.report_date[:4],
            "fiscal_period": dei_period or ("FY" if ref.form == "10-K" else None),
            "dei_fiscal_year": dei_year,
            "dei_fiscal_period": dei_period,
            "sha256": hashlib.sha256(body).hexdigest(),
            "bytes": len(body),
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        meta_path.write_text(json.dumps(meta, indent=2) + "\n")
        return out, True


def fiscal_calendar(metas: list[dict]) -> None:
    """Set fiscal_year and fiscal_period on one company's sidecars from the dates its
    fiscal years end (its 10-K report dates).

    The filer's own XBRL tags are usually right, but not always: Home Depot tagged the year
    ended 3 Feb 2019 as fiscal 2019 (it is their fiscal 2018), NVIDIA tagged two different
    quarters "FY2020 Q2", Cisco's 2019 10-Qs carry no quarter. A wrong tag gives two
    documents the same citation name. So we take the company's naming convention from the
    majority of its 10-Ks (fiscal year = calendar year of year end + offset) and derive each
    10-Q's year and quarter from where its period end falls between two year ends.
    """
    for m in metas:
        m.setdefault("dei_fiscal_year", m.get("fiscal_year"))
        m.setdefault("dei_fiscal_period", m.get("fiscal_period"))
    annual = sorted((m for m in metas if m["form"] == "10-K"), key=lambda m: m["report_date"])
    if not annual:
        return
    offsets = Counter(
        int(m["dei_fiscal_year"]) - _year_end_year(m["report_date"])
        for m in annual
        if str(m.get("dei_fiscal_year") or "").isdigit()
    )
    offset = offsets.most_common(1)[0][0] if offsets else 0
    ends = []
    for m in annual:
        m["fiscal_year"] = str(_year_end_year(m["report_date"]) + offset)
        m["fiscal_period"] = "FY"
        ends.append((date.fromisoformat(m["report_date"]), int(m["fiscal_year"])))

    year = timedelta(days=366)
    for m in metas:
        if m["form"] != "10-Q":
            continue
        d = date.fromisoformat(m["report_date"])
        nxt = next(((e, fy) for e, fy in ends if e >= d and e - d <= year), None)
        prev = next(((e, fy) for e, fy in reversed(ends) if e < d and d - e <= year), None)
        if nxt:
            fy, start = nxt[1], prev[0] if prev else nxt[0] - timedelta(days=364)
        elif prev:
            fy, start = prev[1] + 1, prev[0]
        else:
            continue
        quarter = round((d - start).days / 91)
        if 1 <= quarter <= 3:
            m["fiscal_year"], m["fiscal_period"] = str(fy), f"Q{quarter}"


def _year_end_year(report_date: str) -> int:
    """The calendar year a fiscal year end belongs to. 52/53-week years drift up to a week
    past their nominal end, so Johnson & Johnson's year ended 3 Jan 2021 is the 2020 year."""
    return (date.fromisoformat(report_date) - timedelta(days=10)).year


def normalize_sidecars(company_dir: Path) -> int:
    """Apply fiscal_calendar to the sidecars in one company's folder. Returns how many changed."""
    paths = sorted(company_dir.glob("*.json"))
    before = [p.read_text() for p in paths]
    metas = [json.loads(text) for text in before]
    fiscal_calendar(metas)
    changed = 0
    for path, old, meta in zip(paths, before, metas, strict=True):
        new = json.dumps(meta, indent=2) + "\n"
        if new != old:
            path.write_text(new)
            changed += 1
    return changed


def document_name(meta: dict[str, str]) -> str:
    """The citation name used across the golden set and the API, e.g. 'AAPL 10-K FY2023'."""
    name = f"{meta['ticker']} {meta['form']} FY{meta['fiscal_year']}"
    period = meta.get("fiscal_period")
    if meta["form"] == "10-Q" and period:
        name += f" {period}"
    return name


def _focus(pattern: re.Pattern[str], text: str) -> str | None:
    m = pattern.search(text)
    return m.group(1) if m else None


def _refs_from_columns(
    ticker: str, cik: int, cols: dict[str, list[str]], forms: set[str], since: date
) -> list[FilingRef]:
    refs = []
    for i, form in enumerate(cols["form"]):
        if form not in forms or cols["filingDate"][i] < since.isoformat():
            continue
        if not cols["primaryDocument"][i]:
            continue
        refs.append(
            FilingRef(
                ticker=ticker,
                cik=cik,
                form=form,
                accession=cols["accessionNumber"][i],
                filing_date=cols["filingDate"][i],
                report_date=cols["reportDate"][i],
                primary_document=cols["primaryDocument"][i],
            )
        )
    return refs
