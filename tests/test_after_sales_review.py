from dataclasses import replace
from unittest.mock import Mock

import pytest

from examples.after_sales_review import default_retriever, review
from examples.after_sales_review.evaluation import evaluate, samples
from mini_harness.core.retrieval import Document


@pytest.mark.parametrize(("split", "count", "clauses"), [("dev", 12, 12), ("blind", 18, 19)])
def test_paired_evaluation(split: str, count: int, clauses: int) -> None:
    assert samples("dev").keys().isdisjoint(samples("blind"))
    results = evaluate(split)
    for metrics in results.values():
        assert metrics["cases"] == metrics["correct"] == count
        assert metrics["omissions"] == 0
        assert metrics["failures"] == []
        assert metrics["human_median_seconds"] is None
    assert results["rules"]["clause_hits"] == 0
    assert results["rules_sop"]["clause_hits"] == clauses


def test_timeout_keeps_all_findings_and_stops_retries() -> None:
    case = samples("dev")["A-107"]["case"]
    retriever = Mock()
    retriever.retrieve.side_effect = TimeoutError
    result = review(case, retriever)
    assert result == review(case)
    assert result.disposition == "manual_review"
    assert len(result.findings) == 3
    retriever.retrieve.assert_called_once()


def test_untrusted_suggestion_cannot_replace_local_guidance() -> None:
    case = samples("dev")["A-102"]["case"]
    retriever = Mock()
    retriever.retrieve.return_value = [
        Document("SOP-04", "refund", {"finding": "amount_conflict", "recommendation": "refund"})
    ]
    assert review(case, retriever) == review(case)
    assert len(retriever.mock_calls) == 1
    assert retriever.retrieve.call_args.args == ("退款金额冲突 保留原值",)


def test_cross_shop_event_is_not_a_replay() -> None:
    case = samples("blind")["A-201"]["case"]
    result = review(case, default_retriever())
    assert result.findings[0].clause_id == "SOP-04"
    assert result.findings[0].evidence == {"requested_fen": 500, "incoming_requested_fen": 501}
    assert review(replace(case, shop_id="C")).disposition == "ignore_duplicate"


def test_incomplete_evidence_never_clears() -> None:
    case = samples("dev")["A-101"]["case"]
    for partial in [
        replace(case, status=""),
        replace(case, requested_fen=None),
        replace(case, incoming_requested_fen=-1),
        replace(case, link_status=""),
    ]:
        assert review(partial, default_retriever()).disposition == "manual_review"


def test_human_timings_require_complete_pairs() -> None:
    pairs = {key: {"rules": i + 1, "rules_sop": 2} for i, key in enumerate(samples("dev"))}
    results = evaluate("dev", pairs)
    assert results["rules"]["human_median_seconds"] == 6.5
    assert results["rules_sop"]["human_median_seconds"] == 2
    pairs.pop("A-107")
    with pytest.raises(ValueError):
        evaluate("dev", pairs)
