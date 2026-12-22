"""Dense retrieval: embed chunks once, embed the question, return the nearest chunks by
cosine similarity. In memory for the first baseline; the same interface moves onto
pgvector (ADR 001) next, so the eval keeps running through this code path.

The embedder is injected so tests run without downloading a model.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from ingest.chunk import Chunk

# Texts -> L2-normalised vectors, shape (len(texts), dim).
Embedder = Callable[[Sequence[str]], np.ndarray]

MODEL_NAME = "BAAI/bge-small-en-v1.5"
# bge v1.5 recommends this instruction on queries only, never on the stored chunks.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def bge_embedder(model_name: str = MODEL_NAME) -> Embedder:
    from sentence_transformers import SentenceTransformer  # heavy import, only when used

    model = SentenceTransformer(model_name, device="cpu")

    def embed(texts: Sequence[str]) -> np.ndarray:
        return model.encode(
            list(texts),
            normalize_embeddings=True,
            batch_size=32,
            show_progress_bar=False,
            convert_to_numpy=True,
        )  # pyright: ignore[reportReturnType]  (returns ndarray with convert_to_numpy)

    return embed


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # cosine similarity, -1..1


class DenseIndex:
    def __init__(self, chunks: list[Chunk], embed: Embedder, query_prefix: str = QUERY_PREFIX):
        if not chunks:
            raise ValueError("cannot index zero chunks")
        self.chunks = chunks
        self.embed = embed
        self.query_prefix = query_prefix
        self.matrix = np.asarray(embed([c.text for c in chunks]), dtype=np.float32)

    def search(self, question: str, k: int = 5) -> list[Hit]:
        q = np.asarray(self.embed([self.query_prefix + question]), dtype=np.float32)[0]
        # Vectors are normalised, so the dot product IS the cosine similarity.
        scores = self.matrix @ q
        top = np.argsort(-scores, kind="stable")[:k]
        return [Hit(self.chunks[i], float(scores[i])) for i in top]
