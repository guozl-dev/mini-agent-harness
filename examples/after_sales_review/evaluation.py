"""Paired offline evaluation of synthetic review cases."""

import json
import math
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Any

from . import Case, EventRef, default_retriever, review

SPLITS = ("dev", "blind")
MODES = ("rules", "rules_sop")


def samples(split: str) -> dict[str, dict[str, Any]]:
    if split not in SPLITS:
        raise ValueError(split)
    rows = json.loads(Path(__file__).with_name(split + ".json").read_text(encoding="utf8"))
    result = {}
    for row in rows:
        raw = row["case"]
        raw["prior_events"] = tuple(EventRef(**item) for item in raw["prior_events"])
        case = Case(**raw)
        key = f"{case.shop_id}-{case.case_id}"
        if key in result:
            raise ValueError(key)
        result[key] = {**row, "case": case}
    return result


def evaluate(split: str, timings: dict[str, dict[str, float]] | None = None) -> dict[str, Any]:
    rows = samples(split)
    if timings is not None:
        if set(timings) != set(rows) or any(
            not isinstance(pair, dict)
            or set(pair) != set(MODES)
            or any(
                type(t) not in (float, int) or not math.isfinite(t) or t <= 0 for t in pair.values()
            )
            for pair in timings.values()
        ):
            raise ValueError("Expected positive paired seconds for every case")
    retriever = default_retriever()
    report: dict[str, Any] = {}
    times: dict[str, list[float]] = {}
    for mode in MODES:
        times[mode] = []
        report[mode] = dict(
            cases=len(rows),
            correct=0,
            omissions=0,
            failures=[],
            human_median_seconds=median(pair[mode] for pair in timings.values())
            if timings
            else None,
            clause_hits=0,
            expected_clauses=0,
        )
    for index, (key, row) in enumerate(rows.items()):
        for mode in MODES if index % 2 == 0 else reversed(MODES):
            metrics = report[mode]
            start = perf_counter_ns()
            result = review(row["case"], retriever if mode == "rules_sop" else None)
            times[mode].append((perf_counter_ns() - start) / 1e6)
            expected = row["expected"]
            evidence = {item.code: item.evidence for item in result.findings}
            correct = (
                evidence == {k: v["evidence"] for k, v in expected.items()}
                and result.disposition == row["disposition"]
            )
            metrics["correct"] += int(correct)
            metrics["omissions"] += len(expected.keys() - evidence.keys())
            clauses = {item.code: item.clause_id for item in result.findings}
            hits = sum(clauses.get(k) == v["clause_id"] for k, v in expected.items())
            metrics["clause_hits"] += hits
            metrics["expected_clauses"] += len(expected)
            if not correct or (mode == "rules_sop" and hits != len(expected)):
                metrics["failures"].append(key)
    for mode, metrics in report.items():
        metrics["evidence_accuracy"] = metrics["correct"] / len(rows)
        metrics["program_median_ms"] = round(median(times[mode]), 6)
    return report
