"""Loopback-only bridge for the workbench daily report demo."""

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from examples.daily_report import generate_report
from mini_harness.llm.provider import LLMProvider, OpenAICompatibleProvider

ORIGINS = {"http://127.0.0.1:5175", "http://localhost:5175"}


def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field")
    return fields


def make_server(provider: LLMProvider | None = None, port: int = 6150) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format: str, *args: Any) -> None:
            # Avoid logging user-supplied paths or financial data.
            pass

        def reply(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            # On Windows, closing with unread request bytes can reset a short error response.
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.reply(400, {"error": "invalid_length"})
            raw = self.rfile.read(length) if 0 < length <= 65536 else b""
            if self.path != "/harness/daily-report":
                return self.reply(404, {"error": "not_found"})
            if (
                self.headers.get("Origin") not in ORIGINS
                or self.headers.get("X-Workbench-Report") != "1"
                or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
            ):
                return self.reply(403, {"error": "invalid_client"})
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, {"error": "expected_json"})
            try:
                if not 0 < length <= 4096:
                    return self.reply(413, {"error": "invalid_length"})
                payload = json.loads(raw.decode(), object_pairs_hook=unique_fields)
                if not isinstance(payload, dict):
                    raise ValueError("expected object")
                report = generate_report(payload, provider)
            except (ValueError, RecursionError):
                return self.reply(400, {"error": "invalid_report"})
            except Exception:
                return self.reply(500, {"error": "report_unavailable"})
            self.reply(200, {"report": report})

    return HTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="store_true", help="Enable configured LLM suggestions")
    args = parser.parse_args()
    os.environ.setdefault("LLM_TIMEOUT", "12")
    os.environ.setdefault("LLM_MAX_RETRIES", "0")
    with make_server(OpenAICompatibleProvider.from_env() if args.model else None) as server:
        print("Daily report service on 127.0.0.1:6150", flush=True)
        server.serve_forever()
