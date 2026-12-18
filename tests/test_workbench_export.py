"""Contract checks for the workbench conflict export."""

import json
from pathlib import Path

import pytest

from examples.after_sales_review import workbench


def test_workbench_export_contract() -> None:
    detail = json.loads(Path(workbench.__file__).with_suffix(".json").read_text())
    (result,) = workbench.review_detail(detail)
    assert result["findings"][0]["evidence"] == {
        "requested_fen": 800,
        "incoming_requested_fen": 801,
    }
    assert result["disposition"] == "manual_review"
    detail["record"]["sourceStage"] = "SOURCE_COMPLETED"
    assert workbench.review_detail(detail)[0]["findings"][1]["code"] == "terminal_regression"
    detail["conflicts"][0]["incomingSourceStage"] = "SOURCE_CLOSED"
    assert workbench.review_detail(detail)[0]["findings"][1]["code"] == "terminal_regression"
    detail["record"]["sourceUpdatedAt"] = "2026-12-02T00:00:00Z"
    (stale,) = workbench.review_detail(detail)
    assert [item["code"] for item in stale["findings"]] == ["missing_amount", "missing_status"]
    detail["conflicts"][0]["caseId"] = 9
    with pytest.raises(ValueError):
        workbench.review_detail(detail)
