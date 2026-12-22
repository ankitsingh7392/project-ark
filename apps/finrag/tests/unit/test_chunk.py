import numpy as np
from app.retrieval import DenseIndex
from ingest.chunk import blocks, chunk_page, tokens
from ingest.parse import Page

TABLE = "\n".join(f"| Row {i} | ${i},000 | {i}.0% |" for i in range(40))


def page(text: str) -> Page:
    return Page(seq=30, label="28", sections=["Item 8"], text=text)


def test_table_lines_form_one_block():
    assert blocks("Intro\n| a | b |\n| c | d |\nOutro") == [
        "Intro",
        "| a | b |\n| c | d |",
        "Outro",
    ]


def test_a_table_is_never_split():
    text = "\n".join(["word " * 60] * 6 + [TABLE] + ["word " * 60] * 6)
    chunks = chunk_page("AAPL 10-K FY2023", page(text), max_tokens=200, overlap_tokens=40)
    assert len(chunks) > 1
    holding = [c for c in chunks if "| Row 0 |" in c.text]
    assert len(holding) == 1 and "| Row 39 |" in holding[0].text


def test_chunks_carry_header_page_and_section():
    (c,) = chunk_page("AAPL 10-K FY2023", page("Total net sales were $383,285 million."))
    assert c.text.startswith("AAPL 10-K FY2023 · Item 8 · p. 28\n")
    assert (c.page_label, c.page_seq, c.section) == ("28", 30, "Item 8")


def test_chunks_respect_the_budget_and_overlap():
    lines = [f"line {i} " + "word " * 20 for i in range(30)]
    chunks = chunk_page("D", page("\n".join(lines)), max_tokens=120, overlap_tokens=30)
    assert all(tokens(c.text.split("\n", 1)[1]) <= 120 for c in chunks)
    first_last = chunks[0].text.splitlines()[-1]
    assert first_last in chunks[1].text  # the last line is carried over


def test_dense_index_ranks_by_cosine():
    vocab = ["revenue", "lawsuit", "cash"]

    def embed(texts):  # bag-of-words over 3 words, normalised: a stand-in for a model
        m = np.array([[t.lower().count(w) for w in vocab] for t in texts], dtype=float)
        return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)

    chunks = [chunk_page("D", page(t))[0] for t in ["lawsuit lawsuit", "revenue revenue cash"]]
    hits = DenseIndex(chunks, embed, query_prefix="").search("revenue", k=2)
    assert "revenue revenue" in hits[0].chunk.text
    assert hits[0].score > hits[1].score
