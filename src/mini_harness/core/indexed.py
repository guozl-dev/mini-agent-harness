"""Exact Jaccard and IDF-weighted retrieval with a shared bigram posting index."""

from collections import defaultdict
from collections.abc import Sequence
from math import log

from .retrieval import Document
from .textutil import bigrams


class IndexedRetriever:
    """Keep corpus order for equal scores. Only visit postings sharing a query term."""

    def __init__(self, documents: Sequence[Document], *, weighted: bool = False) -> None:
        self.documents = tuple(documents)
        self.weighted = weighted
        self.name = "idf-overlap" if weighted else "indexed-jaccard"
        self.postings: dict[str, list[int]] = defaultdict(list)
        self.lengths: list[int] = []
        for i, doc in enumerate(self.documents):
            terms = bigrams(doc.text)
            self.lengths.append(len(terms))
            for term in terms:
                self.postings[term].append(i)

    def retrieve(self, query: str, k: int = 3) -> list[Document]:
        if k <= 0:
            return []
        terms = bigrams(query)
        counts: dict[int, float] = defaultdict(float)
        for term in sorted(terms):
            ids = self.postings.get(term, ())
            weight = log((len(self.documents) + 1) / (len(ids) + 0.5)) if self.weighted else 1.0
            for i in ids:
                counts[i] += weight

        def rank(i: int) -> tuple[float, int]:
            overlap = counts[i]
            denominator = (
                self.lengths[i] + len(terms)
                if self.weighted
                else self.lengths[i] + len(terms) - overlap
            )
            return (-overlap / denominator, i)

        return [self.documents[i] for i in sorted(counts, key=rank)[:k]]
