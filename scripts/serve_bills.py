"""Serve reconciled summaries of explicitly selected local Alipay archives."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from examples.alipay_reconcile import reconcile

ORIGINS = {"http://127.0.0.1:5175", "http://localhost:5175"}


class BillsServer(HTTPServer):
    def handle_error(self, request, client_address) -> None:
        # Suppress the standard traceback even if a client disconnects mid-response.
        pass


def make_server(
    archives: list[Path], port: int = 6151, *, notes: dict[str, str] | None = None
) -> HTTPServer:
    paths = tuple(archives)

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def reply(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def send_error(self, code: int, message=None, explain=None) -> None:
            self.reply(code, {"error": "invalid_request"})

        def do_GET(self) -> None:
            if self.path != "/harness/bills":
                return self.reply(404, {"error": "not_found"})
            origins = self.headers.get_all("Origin", [])
            if (
                self.headers.get_all("Host") != [f"127.0.0.1:{self.server.server_port}"]
                or self.headers.get_all("X-Workbench-Bills") != ["1"]
                or len(origins) > 1
                or (origins and origins[0] not in ORIGINS)
            ):
                return self.reply(403, {"error": "invalid_client"})
            try:
                months = sorted(map(reconcile, paths), key=lambda item: item["month"])
                for item in months:
                    if notes and item["month"] in notes:
                        item["operatorNote"] = notes[item["month"]]
                if not months or len({item["month"] for item in months}) != len(months):
                    raise ValueError
            except Exception:
                return self.reply(500, {"error": "bills_unavailable"})
            self.reply(200, {"months": months})

    return BillsServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    with make_server(args.archives) as server:
        server.serve_forever()
