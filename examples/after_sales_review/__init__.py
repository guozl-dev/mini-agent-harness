"""Read-only after-sales review using the MiniHarness retriever."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

from mini_harness.core.retrieval import Document, PlannedRetriever


@dataclass(frozen=True)
class EventRef:
    shop_id: str
    case_id: str
    event_id: str


@dataclass(frozen=True)
class Case:
    shop_id: str
    case_id: str
    event_id: str
    requested_fen: int | None
    incoming_requested_fen: int | None
    status: str
    incoming_status: str
    link_status: str
    prior_events: tuple[EventRef, ...] = ()


@dataclass(frozen=True)
class Finding:
    code: str
    evidence: dict[str, int | str | None]
    clause_id: str | None = None
    recommendation: str | None = None


@dataclass(frozen=True)
class Review:
    shop_id: str
    case_id: str
    disposition: str
    findings: list[Finding]


class Retriever(Protocol):
    def retrieve(self, query: str, k: int = 3) -> list[Document]: ...


QUERIES = {
    "duplicate_event": "重放事件 幂等 去重",
    "missing_order": "订单关联 缺失 跨店隔离",
    "missing_amount": "退款金额 字段缺失",
    "amount_conflict": "退款金额冲突 保留原值",
    "terminal_regression": "终态回退 状态冲突",
}
SOP = (
    Document(
        "SOP-01",
        "重放事件须按店铺、案件和事件标识幂等去重。",
        {"finding": "duplicate_event", "recommendation": "核对事件日志，跳过重复事件。"},
    ),
    Document(
        "SOP-02",
        "订单关联缺失时按店铺核对订单号，防止跨店关联。",
        {"finding": "missing_order", "recommendation": "到原店铺补查订单关联。"},
    ),
    Document(
        "SOP-03",
        "退款金额字段缺失时查阅平台原始凭证。",
        {"finding": "missing_amount", "recommendation": "补齐退款金额后再判断。"},
    ),
    Document(
        "SOP-04",
        "退款金额冲突按整数分核对，并保留原值供人工复核。",
        {"finding": "amount_conflict", "recommendation": "核对新旧金额，保留原值。"},
    ),
    Document(
        "SOP-05",
        "发现终态回退或状态冲突时保留终态并核对事件顺序。",
        {"finding": "terminal_regression", "recommendation": "核对状态变更时间线。"},
    ),
)
TERMINAL = frozenset({"SUCCEEDED", "CLOSED", "REJECTED"})
BASELINE_RECOMMENDATION = "核对案件证据后人工处理。"


def default_retriever() -> PlannedRetriever:
    """Use a deterministic planner so the example runs without credentials."""
    return PlannedRetriever(
        SOP, lambda query: json.dumps({"sub_queries": [query], "keywords": query.split()})
    )


def detect(case: Case) -> list[Finding]:
    """Detect anomalies using integer amounts and shop-scoped replay keys."""
    event = EventRef(case.shop_id, case.case_id, case.event_id)
    if event in case.prior_events:
        return [Finding("duplicate_event", {"event_id": case.event_id})]

    findings = []
    if case.link_status != "LINKED":
        findings.append(Finding("missing_order", {"link_status": case.link_status}))

    amounts = {
        "requested_fen": case.requested_fen,
        "incoming_requested_fen": case.incoming_requested_fen,
    }
    if any(type(value) is not int or value < 0 for value in amounts.values()):
        findings.append(Finding("missing_amount", amounts))
    elif case.requested_fen != case.incoming_requested_fen:
        findings.append(Finding("amount_conflict", amounts))

    if not case.status or not case.incoming_status:
        findings.append(
            Finding(
                "missing_status",
                {
                    "status": case.status,
                    "incoming_status": case.incoming_status,
                },
            )
        )
    elif case.status in TERMINAL and case.incoming_status != case.status:
        findings.append(
            Finding(
                "terminal_regression",
                {
                    "status": case.status,
                    "incoming_status": case.incoming_status,
                },
            )
        )
    return findings


def review(case: Case, retriever: Retriever | None = None) -> Review:
    """Attach matching clauses while retaining rule findings on unavailable retrieval."""
    findings = detect(case)
    enriched = []
    retrieval_available = retriever is not None
    for finding in findings:
        docs = []
        if retriever is not None and retrieval_available and finding.code in QUERIES:
            try:
                docs = retriever.retrieve(QUERIES[finding.code])
            except TimeoutError:
                retrieval_available = False
        clause = next(
            (doc for doc in SOP if doc.metadata["finding"] == finding.code and doc in docs), None
        )
        enriched.append(
            Finding(
                finding.code,
                finding.evidence,
                clause.id if clause else None,
                clause.metadata.get("recommendation", BASELINE_RECOMMENDATION)
                if clause
                else BASELINE_RECOMMENDATION,
            )
        )

    disposition = "manual_review" if findings else "clear"
    if findings and findings[0].code == "duplicate_event":
        disposition = "ignore_duplicate"
    return Review(case.shop_id, case.case_id, disposition, enriched)
