"""Page splitting, labels, sections and tables, against a fixture shaped like real filings
(Apple-style prose footers, JPMorgan-style table footers, a table of contents)."""

from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from ingest.parse import Page, parse_filing, split_pages, table_to_markdown

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "mini_10k.htm"


@pytest.fixture(scope="module")
def pages() -> list[Page]:
    return parse_filing(FIXTURE.read_text())


def test_splits_on_page_break_markers(pages: list[Page]):
    assert [p.seq for p in pages] == [1, 2, 3, 4, 5, 6]


def test_hidden_xbrl_header_is_dropped(pages: list[Page]):
    assert "acme-20230930" not in pages[0].text
    assert pages[0].text.startswith("ACME CORP")


def test_printed_labels_from_prose_and_table_footers(pages: list[Page]):
    # cover: no label · TOC: its last line "5" has no neighbour agreeing, so it is dropped
    assert [p.label for p in pages] == [None, None, "1", "2", "3", None]


def test_sections_carry_over_and_toc_is_ignored(pages: list[Page]):
    assert [p.sections for p in pages] == [
        [],
        [],
        ["Item 1"],
        ["Item 1", "Item 1A"],
        ["Item 1A", "Item 7"],
        ["Item 7"],
    ]


def test_mid_sentence_item_reference_is_not_a_heading(pages: list[Page]):
    assert "See Item 7" in pages[2].text
    assert pages[2].sections == ["Item 1"]


def test_tables_are_whole_and_split_cells_rejoined(pages: list[Page]):
    mdna = pages[4]
    assert mdna.tables[0].splitlines() == [
        "| 2023 | 2022 |",
        "| Net sales | $1,234 | $1,100 |",
        "| Other expense | (56) | 12 |",
        "| Gross margin | 45.0% | 44.1% |",
    ]
    assert "| Net sales | $1,234 | $1,100 |" in mdna.text


def test_locator_prefers_printed_label_then_section(pages: list[Page]):
    assert pages[2].locator == "p. 1"
    assert pages[5].locator == "Item 7, page 6 of document"
    assert pages[0].locator == "front matter, page 1 of document"


def test_div_page_break_before_starts_the_new_page():
    html = '<div>one</div><div style="page-break-before: always">two</div>'
    assert split_pages(html) == [
        "<div>one</div>",
        '<div style="page-break-before: always">two</div>',
    ]


def test_document_without_markers_is_one_page():
    pages = parse_filing("<div>Item 8. Financial Statements</div><div>Total 10</div>")
    assert len(pages) == 1
    assert pages[0].sections == ["Item 8"]
    assert pages[0].label is None


def test_empty_table_renders_nothing():
    table = BeautifulSoup("<table><tr><td> </td></tr></table>", "lxml").table
    assert table is not None
    assert table_to_markdown(table) == ""


def _doc(*pages: str) -> str:
    return '<hr style="page-break-after:always"/>'.join(pages)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        # Bank of America: number and name in one footer cell, the year beside them
        (
            "<div>Body.</div><table><tr><td>9 Bank of America 2018</td></tr></table>",
            "<div>Body.</div><table><tr><td>Bank of America 2018 10</td></tr></table>",
        ),
        # Procter & Gamble: the label is in the header, not the footer
        (
            "<div>The Procter &amp; Gamble Company 9</div><div>Body.</div>",
            "<div>10 The Procter &amp; Gamble Company</div><div>Body.</div>",
        ),
        # Alphabet from 2023: a trailing full stop
        ("<div>Body.</div><div>9.</div>", "<div>Body.</div><div>10.</div>"),
    ],
)
def test_footer_and_header_styles_from_the_corpus(first: str, second: str):
    assert [p.label for p in parse_filing(_doc(first, second))] == ["9", "10"]


def test_one_word_beside_a_number_is_not_a_footer():
    pages = parse_filing(
        _doc("<div>Body.</div><div>Note 12</div>", "<div>Body.</div><div>Note 13</div>")
    )
    assert [p.label for p in pages] == [None, None]


def test_repeated_numbering_keeps_the_longest_run():
    # Bank of America 2019–2021: cover pages 1, 2, then the body restarts at 1
    pages = parse_filing(_doc(*(f"<div>Body.</div><div>{n}</div>" for n in [1, 2, 1, 2, 3, 4])))
    assert [p.label for p in pages] == [None, None, "1", "2", "3", "4"]
