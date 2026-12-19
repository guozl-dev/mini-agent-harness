"""Generate a JSON daily report from a UTF-8 file or standard input."""

import argparse
import json
import sys
from pathlib import Path

from mini_harness.llm.provider import OpenAICompatibleProvider, ProviderError

from . import generate_report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path, help="汇总 JSON，默认读取标准输入")
    parser.add_argument("--provider", choices=["rules", "env"], default="rules")
    args = parser.parse_args()
    try:
        raw = args.input.read_bytes() if args.input else sys.stdin.buffer.read()
        payload = json.loads(raw.decode("utf-8-sig"))
        provider = None
        if args.provider == "env":
            try:
                provider = OpenAICompatibleProvider.from_env()
            except (ProviderError, ValueError):
                pass
        report = generate_report(payload, provider)
        if args.provider == "env" and provider is None:
            report["mode"] = "fallback"
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
