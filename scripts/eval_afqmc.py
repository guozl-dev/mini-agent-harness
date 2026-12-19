"""Evaluate a retrieval adaptation of CLUE AFQMC dev without training or a model."""

import argparse
import json
import zipfile
from collections import defaultdict
from pathlib import Path

from mini_harness.core.evaluation import EvalCase, evaluate
from mini_harness.core.indexed import IndexedRetriever
from mini_harness.core.retrieval import Document


def build_cases(rows: list[dict]) -> tuple[list[Document], list[EvalCase]]:
    corpus: dict[str, str] = {}
    labels: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        question, answer = row["sentence1"], row["sentence2"]
        doc_id = corpus.setdefault(answer, str(len(corpus)))
        if str(row["label"]) == "1":
            labels[question].add(doc_id)
    return (
        [Document(identifier, text) for text, identifier in corpus.items()],
        [EvalCase(q, sorted(ids)) for q, ids in labels.items()],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    with zipfile.ZipFile(args.archive) as z:
        rows = [json.loads(line) for line in z.read("dev.json").splitlines() if line.strip()]
    docs, cases = build_cases(rows)
    print(f"pairs={len(rows)} docs={len(docs)} queries={len(cases)}")
    for weighted in (False, True):
        retriever = IndexedRetriever(docs, weighted=weighted)
        print(retriever.name, evaluate(retriever, cases, k=3))


if __name__ == "__main__":
    main()
