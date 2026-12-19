"""Serve reconciled summaries of explicitly selected local Alipay archives."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from examples.alipay_reconcile import reconcile

ORIGINS = {"http://127.0.0.1:5175", "http://localhost:5175"}


class BillsServer(HTTPServer):
    feed = None

    inbox = None

    def server_close(self):
        if self.inbox:
            self.inbox.stop.set()
        super().server_close()

    def service_actions(self) -> None:
        if self.feed is not None:
            self.feed.poll()

    def handle_error(self, request, client_address) -> None:
        # Suppress the standard traceback even if a client disconnects mid-response.
        pass


def make_server(
    archives: list[Path],
    port: int = 6151,
    *,
    notes: dict[str, str] | None = None,
    database: Path | None = None,
    orders_file: Path | None = None,
) -> HTTPServer:
    from scripts.edge_inbox import Inbox

    inbox = Inbox(database) if database else None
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

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.reply(400, {"error": "输入格式错误"})
            raw = self.rfile.read(size) if 0 < size <= 65536 else None
            if self.path != "/harness/shop":
                return self.reply(501, {"error": "invalid_request"})
            if database is None:
                return self.reply(404, {"error": "未启用本地业务库"})
            if (
                self.headers.get_all("Host") != [f"127.0.0.1:{self.server.server_port}"]
                or self.headers.get_all("X-Workbench-Shop") != ["1"]
                or len(self.headers.get_all("Origin", [])) != 1
                or self.headers.get("Origin") not in ORIGINS
                or self.headers.get_content_type() != "application/json"
            ):
                return self.reply(403, {"error": "请求来源不受支持"})
            try:
                if not 0 < size <= 5800000:
                    return self.reply(413, {"error": "请求内容过大"})
                data = json.loads(raw if raw is not None else self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                return self.reply(400, {"error": "输入格式错误"})
            receipts = []
            unavailable = False
            try:
                needs_bills = data.get("action") not in ("download",) and not str(
                    data.get("action")
                ).startswith(("backup_", "sync_"))
                months = (
                    [reconcile(p, receipts=receipts)["month"] for p in paths] if needs_bills else []
                )
                if len(set(months)) != len(months):
                    raise ValueError
            except Exception:
                receipts = []
                unavailable = True
            try:
                if unavailable and (
                    data.get("action") == "advice"
                    or data.get("action") == "assist"
                    and any(k in str(data.get("text", "")) for k in ("账单", "服务费"))
                ):
                    return self.reply(503, {"error": "账单不可用，请检查文件后重试"})
                from examples.shop import dispatch

                if data.get("action") == "sync_reply":
                    from scripts.shop_service import reply

                    result = reply(data.get("text"))
                elif inbox and data.get("action") in ("sync_send", "sync_deliver"):
                    from scripts.shop_service import send

                    result = send(database, inbox, data)
                elif inbox and data.get("action") == "sync_lookup":
                    result = inbox.lookup(data.get("fields"))
                elif inbox and data.get("action") in (
                    "sync_fast",
                    "sync_history",
                    "sync_all_orders",
                    "sync_orders_pages",
                    "sync_chat_pages",
                    "sync_both",
                    "sync_phone",
                    "sync_scan",
                    "sync_inbox",
                    "sync_start",
                    "sync_stop",
                ):
                    result = inbox.handle(data["action"])
                elif data.get("action") == "sync_edge":
                    from scripts.edge_order import read_edge

                    result = read_edge()
                else:
                    result = dispatch(database, data, receipts)
            except ValueError as exc:
                return self.reply(
                    400,
                    {
                        "error": str(exc)
                        if any("一" <= ch <= "龥" for ch in str(exc))
                        else "输入格式无效"
                    },
                )
            except Exception:
                return self.reply(500, {"error": "本机业务库不可用，请检查启动环境"})
            if data.get("action") == "sync_list":
                result["feedStatus"] = self.server.feed.status if self.server.feed else ""
            self.reply(200, {**result, "billsUnavailable": unavailable})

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

    feed = None
    if orders_file is not None:
        from examples.shop_feed import LocalFeed

        if database is None or orders_file.suffix.lower() not in {".csv", ".tsv"}:
            raise ValueError("本机自动同步需要业务库和指定的 CSV 或 TSV")
        feed = LocalFeed(orders_file, database)
    server = BillsServer(("127.0.0.1", port), Handler)
    server.inbox = inbox
    server.feed = feed
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="*", type=Path)
    parser.add_argument("--database", type=Path)
    args = parser.parse_args()
    if not args.archives and not args.database:
        parser.error("请指定业务库或至少一份账单")
    with make_server(args.archives, database=args.database) as server:
        server.serve_forever()
