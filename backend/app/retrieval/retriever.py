"""Replaceable retrieval interface and a local BM25 implementation.

Retrieval is scoped by topic: a request's required topics are derived deterministically
from its structured fields (see app/orchestration/topics.py), and each topic is searched
only among chunks tagged with it. Documents whose ``access`` is not permitted are never
indexed, so they can never be returned.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

from app.retrieval.corpus import Chunk, Corpus

PERMITTED_ACCESS = frozenset({"all-authenticated"})
_TOKEN = re.compile(r"[a-z0-9_]+")


class RetrievalUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Evidence:
    chunk: Chunk
    topic: str
    score: float


class Retriever(Protocol):
    name: str
    index_version: str
    document_versions: dict[str, str]

    async def search(self, topic: str, query: str, k: int) -> list[Evidence]: ...


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


class BM25Retriever:
    name = "local-bm25"

    def __init__(self, corpus: Corpus, *, k1: float = 1.5, b: float = 0.75) -> None:
        self._chunks = [c for c in corpus.chunks if c.access in PERMITTED_ACCESS]
        self.index_version = f"{self.name}:{corpus.version}"
        self.document_versions = {
            d.doc_id: d.version for d in corpus.documents if d.access in PERMITTED_ACCESS
        }
        self._k1, self._b = k1, b
        self._tokens = [Counter(tokenize(f"{c.section} {c.text}")) for c in self._chunks]
        self._lengths = [sum(t.values()) for t in self._tokens]
        self._avg_length = sum(self._lengths) / max(len(self._lengths), 1)
        doc_freq: Counter[str] = Counter()
        for tokens in self._tokens:
            doc_freq.update(tokens.keys())
        n = len(self._chunks)
        self._idf = {
            term: math.log(1 + (n - df + 0.5) / (df + 0.5)) for term, df in doc_freq.items()
        }

    async def search(self, topic: str, query: str, k: int) -> list[Evidence]:
        terms = tokenize(query)
        scored = []
        for i, chunk in enumerate(self._chunks):
            if topic not in chunk.topics:
                continue
            scored.append(Evidence(chunk=chunk, topic=topic, score=round(self._score(i, terms), 4)))
        # Ties broken by chunk_id so results are deterministic.
        scored.sort(key=lambda e: (-e.score, e.chunk.chunk_id))
        return scored[:k]

    def _score(self, i: int, terms: list[str]) -> float:
        tokens, length = self._tokens[i], self._lengths[i]
        score = 0.0
        for term in terms:
            freq = tokens.get(term, 0)
            if freq:
                norm = self._k1 * (1 - self._b + self._b * length / self._avg_length)
                score += self._idf.get(term, 0.0) * freq * (self._k1 + 1) / (freq + norm)
        return score
