"""Run a read-only review or compare both strategies offline."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from . import default_retriever, review
from .evaluation import SPLITS, evaluate, samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--case", metavar="SHOP-ID", help="例如 A-107")
    command.add_argument("--evaluate", action="store_true")
    parser.add_argument("--rules-only", action="store_true", help="单案只运行规则")
    parser.add_argument("--timings", type=Path, help="人工复核耗时 JSON，仅用于评测")
    args = parser.parse_args()
    timings = None
    if args.timings:
        if not args.evaluate:
            parser.error("--timings requires --evaluate")
        try:
            timings = json.loads(args.timings.read_text(encoding="utf8"))
            if (
                not isinstance(timings, dict)
                or set(timings) != set(SPLITS)
                or not all(isinstance(group, dict) for group in timings.values())
            ):
                parser.error("Expected dev and blind timing groups")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    if args.evaluate:
        if args.rules_only:
            parser.error("--rules-only requires --case")
        try:
            reports = {
                split: evaluate(split, timings[split] if timings else None) for split in SPLITS
            }
        except ValueError as exc:
            parser.error(str(exc))
        result = {
            "model": "offline-deterministic",
            "prompt_version": None,
            "query_version": "v1",
            **reports,
        }
    else:
        for split in SPLITS:
            row = samples(split).get(args.case)
            if row:
                result = asdict(
                    review(row["case"], None if args.rules_only else default_retriever())
                )
                break
        else:
            parser.error("未知案件，请使用店铺和案件号，例如 A-107")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
