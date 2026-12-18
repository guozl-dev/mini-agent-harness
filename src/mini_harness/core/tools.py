"""Tool registry with allowlist, path guard, timeout and error-to-observation.

Key rule: **exceptions never escape**. A failing tool becomes an observation the
model can react to, instead of crashing the loop.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from threading import BoundedSemaphore
from typing import Any

from ..llm.types import ToolCall, ToolSpec

ToolFn = Callable[..., str]
Guard = Callable[[ToolCall], None]


@dataclass
class ToolObservation:
    name: str
    ok: bool
    output: str = ""
    error: str = ""
    duration_ms: int = 0


class ToolRegistry:
    def __init__(self, *, timeout_s: float = 5.0, guard: Guard | None = None) -> None:
        self.timeout_s = timeout_s
        self.guard = guard
        self._timeouts: dict[str, Future[str]] = {}
        self._slots = BoundedSemaphore(8)
        self._tools: dict[str, tuple[ToolSpec, ToolFn, bool, bool]] = {}

    def register(
        self,
        spec: ToolSpec,
        fn: ToolFn,
        *,
        allowed: bool = True,
        guard_exempt: bool = False,
    ) -> None:
        if spec.name in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        # guard_exempt: MCP servers legitimately reach outside the workspace
        self._tools[spec.name] = (spec, fn, allowed, guard_exempt)

    def has(self, name: str) -> bool:
        return name in self._tools

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self, *, only_allowed: bool = True) -> list[ToolSpec]:
        return [
            spec
            for spec, _, allowed, _ in self._tools.values()
            if allowed or not only_allowed
        ]

    def execute(self, call: ToolCall) -> ToolObservation:
        started = time.perf_counter()
        entry = self._tools.get(call.name)
        if entry is None:
            return self._fail(call, "tool_not_found", started)
        spec, fn, allowed, guard_exempt = entry
        if not allowed:
            return self._fail(call, "tool_not_allowed", started)
        if self.guard is not None and not guard_exempt:
            try:
                self.guard(call)
            except Exception as exc:  # noqa: BLE001 - surfaced as observation
                return self._fail(call, f"guard_rejected: {exc}", started)

        previous = self._timeouts.get(call.name)
        if previous is not None and not previous.done():
            return self._fail(call, "previous_tool_still_running", started)
        if not self._slots.acquire(blocking=False):
            return self._fail(call, "tool_capacity_exhausted", started)
        try:
            pool = ThreadPoolExecutor(max_workers=1)
            future = pool.submit(fn, **call.arguments)
        except Exception as exc:
            self._slots.release()
            return self._fail(call, f"{type(exc).__name__}: {exc}", started)
        future.add_done_callback(lambda _: self._slots.release())
        try:
            output = future.result(timeout=self.timeout_s)
        except FutureTimeout:
            self._timeouts[call.name] = future
            return self._fail(call, f"timeout after {self.timeout_s}s", started)
        except TypeError as exc:
            return self._fail(call, f"bad_arguments: {exc}", started)
        except Exception as exc:
            return self._fail(call, f"{type(exc).__name__}: {exc}", started)
        finally:
            # Context-manager shutdown would block until the timed-out tool finishes.
            pool.shutdown(wait=False, cancel_futures=True)

        return ToolObservation(
            name=call.name,
            ok=True,
            output=str(output),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    def _fail(self, call: ToolCall, error: str, started: float) -> ToolObservation:
        return ToolObservation(
            name=call.name,
            ok=False,
            error=error,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    @staticmethod
    def path_guard(root: str) -> Guard:
        """Reject calls whose string arguments escape ``root`` (防越界写)."""
        from pathlib import Path

        base = Path(root).resolve()

        def _guard(call: ToolCall) -> None:
            for value in call.arguments.values():
                if not isinstance(value, str):
                    continue
                candidate = Path(value)
                if ("/" in value or "\\" in value) and not candidate.is_absolute():
                    resolved = (base / candidate).resolve()
                    if base not in resolved.parents and resolved != base:
                        raise PermissionError(f"path escapes workspace: {value}")

        return _guard


def _unused(_: Any) -> None:  # pragma: no cover - keeps typing import meaningful
    return None
