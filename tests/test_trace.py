import json

import pytest

from mini_harness.core.loop import AgentLoop
from mini_harness.core.tools import ToolRegistry
from mini_harness.core.trace import TraceRecorder
from mini_harness.llm.provider import FakeProvider
from mini_harness.llm.types import ChatResponse, ToolCall, ToolSpec


def test_trace_is_ordered_content_free_and_offline(tmp_path):
    secret = "SECRET</td><script>bad()</script>"
    tools = ToolRegistry()
    tools.register(ToolSpec(name=secret, description=secret), lambda text: text)
    provider = FakeProvider(
        [
            ChatResponse(
                model=secret,
                usage={"prompt_tokens": 3, "completion_tokens": 2, "details": {"key": secret}},
                tool_calls=[
                    ToolCall(id=secret, name=secret, arguments={"text": secret}),
                    ToolCall(id=secret, name=secret + "unknown"),
                ],
            ),
            ChatResponse(
                content=secret,
                usage={"input_tokens": 7, "output_tokens": 1, "total_tokens": 9},
            ),
        ]
    )
    trace = TraceRecorder()
    loop = AgentLoop(provider, tools=tools, trace=trace, system_prompt=secret)
    assert loop.run(secret).content == secret
    trace.export(tmp_path)
    raw = (tmp_path / "trace.json").read_text(encoding="utf-8")
    html = (tmp_path / "trace.html").read_text(encoding="utf-8")
    assert "SECRET" not in raw + html
    assert "<script" not in html and "http:" not in html and "https:" not in html
    data = json.loads(raw)
    assert data == trace.snapshot()
    assert data["status"] == "finished"
    assert data["total_tokens"] == 14
    assert data["input_tokens"] == 10 and data["output_tokens"] == 3
    assert data["tool_calls"] == 2 and data["tool_failures"] == 1
    calls = data["calls"]
    assert [(c["step"], c["kind"], c["ok"], c["tool_number"]) for c in calls] == [
        (1, "provider", True, None),
        (1, "tool", True, 1),
        (1, "tool", False, None),
        (2, "provider", True, None),
    ]
    assert all(0 <= c["duration_ms"] <= data["duration_ms"] for c in calls)
    starts = [c["start_ms"] for c in calls]
    assert starts == sorted(starts)


def test_missing_usage_budget_failure_and_reset():
    trace = TraceRecorder()
    provider = FakeProvider(
        [
            ChatResponse(
                usage={"prompt_tokens": True, "output_tokens": -1, "total_tokens": "SECRET"},
                tool_calls=[ToolCall(id="x", name="missing")],
            ),
            ChatResponse(usage={"total_tokens": 0}),
        ]
    )
    loop = AgentLoop(provider, trace=trace, tools=ToolRegistry(), max_steps=1)
    assert loop.run("first").status == "failed"
    data = trace.snapshot()
    assert data["status"] == "failed"
    assert data["total_tokens"] is data["input_tokens"] is data["output_tokens"] is None
    assert data["total_tokens_reported"] == 0
    loop.run("second")
    data = trace.snapshot()
    assert data["total_tokens"] == 0 and data["total_tokens_reported"] == 1
    assert len(data["calls"]) == 1


def test_provider_exception_propagates_without_message():
    class Broken(FakeProvider):
        def complete(self, *args, **kwargs):
            raise RuntimeError("SECRET")

    trace = TraceRecorder()
    with pytest.raises(RuntimeError, match="SECRET"):
        AgentLoop(Broken([""]), trace=trace).run("task")
    data = trace.snapshot()
    assert data["status"] == "failed" and not data["calls"][0]["ok"]
    assert "SECRET" not in json.dumps(data)


def test_resume_preserves_round_numbers_and_partial_totals():
    trace = TraceRecorder()
    provider = FakeProvider(
        [
            ChatResponse(usage={"input_tokens": 4}, tool_calls=[ToolCall(id="1", name="absent")]),
            ChatResponse(usage={"total_tokens": 8}),
        ]
    )
    loop = AgentLoop(provider, tools=ToolRegistry(), trace=trace)
    run_id = loop.store.create_run("resume")
    loop.store.save_step(run_id, 1, "planning", [{"role": "user", "content": "resume"}])
    loop.resume(run_id)
    data = trace.snapshot()
    assert [call["step"] for call in data["calls"]] == [2, 2, 3]
    assert data["total_tokens"] == 8 and data["total_tokens_reported"] == 1
    assert data["provider_calls"] == 2 and data["input_tokens"] == 4
