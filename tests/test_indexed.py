"""Index parity and independent relevance label construction."""

from mini_harness.core.indexed import IndexedRetriever
from mini_harness.core.retrieval import Document, NaiveRetriever
from scripts.eval_afqmc import build_cases


def test_index_matches_baseline() -> None:
    docs = [
        Document(str(i), v) for i, v in enumerate(["甲乙", "甲乙", "甲乙丙", "乙丙", "a b", ""])
    ]
    for q in ["甲乙", "乙丙", "ab", "!!!", "其他"]:
        assert IndexedRetriever(docs).retrieve(q) == NaiveRetriever(docs).retrieve(q)
    assert not IndexedRetriever(docs, weighted=True).retrieve("甲乙", 0)


def test_judgments_do_not_filter_the_corpus() -> None:
    docs, cases = build_cases(
        [
            dict(sentence1=q, sentence2=a, label=y)
            for q, a, y in [("q", "a", 1), ("q", "b", "1"), ("q", "b", 1), ("x", "c", 0)]
        ]
    )
    assert len(docs) == 3 and len(cases) == 1 and cases[0].expected_ids == ["0", "1"]
