"""Generate an offline trace using synthetic data only."""

import argparse
from pathlib import Path

from mini_harness.core.loop import AgentLoop
from mini_harness.core.tools import ToolRegistry
from mini_harness.core.trace import TraceRecorder
from mini_harness.llm.provider import FakeProvider
from mini_harness.llm.types import ChatResponse, ToolCall, ToolSpec


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("build/trace"))
    args = parser.parse_args()
    tools = ToolRegistry()
    tools.register(ToolSpec(name="square", description="Square a number"), lambda x: x * x)
    provider = FakeProvider(
        [
            ChatResponse(
                usage={"prompt_tokens": 100, "completion_tokens": 25},
                tool_calls=[ToolCall(id="1", name="square")],
            ),
            ChatResponse(
                usage={"input_tokens": 162, "output_tokens": 32},
                tool_calls=[ToolCall(id="2", name="square", arguments={"x": 7})],
            ),
            ChatResponse(content="49", usage={"prompt_tokens": 212, "completion_tokens": 6}),
        ]
    )
    trace = TraceRecorder()
    AgentLoop(provider, tools=tools, trace=trace).run("Square seven")
    trace.export(args.out)
    print("Synthetic trace:", args.out / "trace.html", args.out / "trace.json")


if __name__ == "__main__":
    main()
