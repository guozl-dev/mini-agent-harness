"""Opt-in, content-free telemetry for a single AgentLoop execution."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from html import escape
from pathlib import Path
from time import perf_counter
from typing import Literal


def _count(usage: Mapping[str, object], *keys: str) -> int | None:
    for key in keys:
        value = usage.get(key)
        if type(value) is int and 0 <= value < 2**63:
            return value
    return None


@dataclass
class _Call:
    step: int
    kind: Literal["provider", "tool"]
    start_ms: float
    tool_number: int | None = None
    duration_ms: float = 0
    ok: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None

    def record_usage(self, usage: Mapping[str, object]) -> None:
        self.input_tokens = _count(usage, "prompt_tokens", "input_tokens")
        self.output_tokens = _count(usage, "completion_tokens", "output_tokens")
        self.total_tokens = _count(usage, "total_tokens")
        if (
            self.total_tokens is None
            and self.input_tokens is not None
            and self.output_tokens is not None
        ):
            self.total_tokens = self.input_tokens + self.output_tokens


class TraceRecorder:
    """Keep only the most recent execution. No global hooks or automatic file writes."""

    def __init__(self) -> None:
        self._calls: list[_Call] = []
        self._start = 0.0
        self._duration_ms = 0.0
        self._status = "idle"

    def begin(self) -> None:
        self._calls.clear()
        self._start = perf_counter()
        self._duration_ms = 0.0
        self._status = "running"

    def finish(self, success: bool) -> None:
        self._duration_ms = round((perf_counter() - self._start) * 1000, 3)
        self._status = "finished" if success else "failed"

    @contextmanager
    def call(
        self, step: int, kind: Literal["provider", "tool"], tool_number: int | None = None
    ) -> Iterator[_Call]:
        start = perf_counter()
        call = _Call(step, kind, round((start - self._start) * 1000, 3), tool_number)
        self._calls.append(call)
        try:
            yield call
        finally:
            call.duration_ms = round((perf_counter() - start) * 1000, 3)

    def snapshot(self) -> dict:
        providers = [c for c in self._calls if c.kind == "provider"]
        tools = [c for c in self._calls if c.kind == "tool"]
        totals = {}
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            values = [getattr(c, key) for c in providers if getattr(c, key) is not None]
            totals[key] = sum(values) if values else None
            totals[key + "_reported"] = len(values)
        return {
            "status": self._status,
            "duration_ms": self._duration_ms,
            "provider_calls": len(providers),
            "tool_calls": len(tools),
            "tool_failures": sum(not c.ok for c in tools),
            **totals,
            "calls": [asdict(c) for c in self._calls],
        }

    def export(self, directory: str | Path) -> None:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        data = self.snapshot()
        (path / "trace.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        (path / "trace.html").write_text(_render(data), encoding="utf-8")


def _render(data: dict) -> str:
    def count(value: int | None) -> str:
        return "—" if value is None else f"{value:,}"

    def metric(key: str) -> str:
        return f"{count(data[key])} <small>({data[key + '_reported']}/{n})</small>"

    n = data["provider_calls"]
    duration = data["duration_ms"]
    rows = []
    for call in data["calls"]:
        label = "模型" if call["kind"] == "provider" else "工具 #" + str(call["tool_number"] or "?")
        left = 100 * call["start_ms"] / (duration or 1)
        width = 100 * call["duration_ms"] / (duration or 1)
        state = "ok" if call["ok"] else "error"
        rows.append(f"""
        <tr class="{state}"><td>{call["step"]}</td><td>{escape(label)}</td>
        <td>{"成功" if call["ok"] else "失败"}</td>
        <td>{count(call["input_tokens"])}</td><td>{count(call["output_tokens"])}</td>
        <td>{count(call["total_tokens"])}</td><td>{call["duration_ms"]:.3f}</td>
        <td><div><i style="left:{left:.4f}%;width:{width:.4f}%"></i></div></td></tr>""")
    return f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>MiniHarness · 调用链</title>
<style>
body{{margin:6vw auto;padding:0 4vw;max-width:1100px;color:#173147;background:#f5f8fa;
font:16px/1.7 system-ui,sans-serif;font-variant-numeric:tabular-nums}}
h1{{margin:0}} small,footer{{color:#506779}} section{{overflow:auto}}
table{{background:white;border-collapse:collapse;width:100%;white-space:nowrap}}
td,th{{padding:12px;text-align:right;border-bottom:1px solid #dde7eb}}
th{{background:#173147;color:white}} .error{{color:#a72f18}}
div{{min-width:210px;background:#edf3f6;height:12px;position:relative;overflow:hidden}}
i{{position:absolute;background:#00776d;height:100%;min-width:2px}}
.error i{{background:#bf4228}}footer{{margin-top:20px;font-size:14px}}
</style>
<header>MINIHARNESS · {escape(data["status"])}</header><h1>调用链</h1>
<p>总耗时 {duration:.3f} ms　模型 {n} 次　工具 {data["tool_calls"]} 次　
工具失败 {data["tool_failures"]} 次</p>
<p>Token 合计 {metric("total_tokens")}　输入 {metric("input_tokens")}　
输出 {metric("output_tokens")}</p>
<section><table><thead><tr><th>轮次</th><th>调用</th><th>状态</th><th>输入</th>
<th>输出</th><th>合计</th><th>耗时 ms</th><th>时间轴 · 0 至 {duration:.3f} ms</th>
</tr></thead><tbody>{"".join(rows)}</tbody></table></section>
<footer>括号内为已知次数 / 模型调用次数。仅汇总已知值，— 表示未知或不适用。
工具按注册顺序编号，? 表示未注册。</footer></html>"""
