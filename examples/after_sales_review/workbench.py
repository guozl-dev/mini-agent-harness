"""Read one exported workbench AfterSalesDetail without accessing a live platform."""

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import Case, default_retriever, review

STAGES = {
    "SOURCE_COMPLETED": "SUCCEEDED",
    "SOURCE_REJECTED": "REJECTED",
    "SOURCE_CLOSED": "CLOSED",
    "IN_REVIEW": "OPEN",
    "REQUESTED": "OPEN",
}


def review_detail(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep every recorded conflict in manual review, even without historical values."""
    row = detail["record"]
    conflicts = detail["conflicts"]
    if not conflicts or row["conflictCount"] != len(conflicts):
        raise ValueError("Expected a complete detail with at least one conflict")
    seen = set()
    results = []
    retriever = default_retriever()
    for event in conflicts:
        if event["caseId"] != row["id"] or event["id"] in seen:
            raise ValueError("Mismatched case or duplicate conflict")
        seen.add(event["id"])
        stamp = event.get("acceptedSourceUpdatedAt")
        current = bool(stamp) and stamp == row.get("sourceUpdatedAt")
        link = row.get("linkStatus", "UNKNOWN")
        if link == "LINKED" and not all(
            type(value) is int and value > 0
            for value in (row.get("linkedOrderId"), row.get("linkedOrderLineRefId"))
        ):
            link = "INCOMPLETE_LINK"
        case = Case(
            str(row["shopId"]),
            str(row["id"]),
            str(event["id"]),
            row.get("requestedFen") if current else None,
            event.get("incomingRequestedFen"),
            STAGES.get(row.get("sourceStage"), "") if current else "",
            STAGES.get(event.get("incomingSourceStage"), ""),
            link,
        )
        result = asdict(review(case, retriever))
        result.update(
            conflict_id=event["id"],
            reason=event["reason"],
            disposition="manual_review",
            snapshot_matches=current,
        )
        results.append(result)
    return results


if __name__ == "__main__":
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    print(json.dumps(review_detail(data), ensure_ascii=False, indent=2))
