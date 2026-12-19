"""Poll one trusted, operator-selected export, never a whole downloads folder."""

import time
from pathlib import Path

from examples.shop_sync import sync_action


class LocalFeed:
    def __init__(self, path: Path, database: Path, load_receipts=None):
        self.load_receipts = load_receipts
        self.path = path.absolute()
        self.database = database
        self.status = "等待本机订单文件"
        self.last_check = 0.0
        self.pending: bytes | None = None
        self.processed: bytes | None = None

    def poll(self) -> None:
        if time.monotonic() - self.last_check < 2:
            return
        self.last_check = time.monotonic()
        try:
            if not self.path.is_file() or self.path.resolve() != self.path:
                self.pending = None
                self.status = "等待本机订单文件"
                return
            with self.path.open("rb") as source:
                raw = source.read(1200001)
            if len(raw) > 1200000:
                raise ValueError
            if raw != self.pending:
                self.pending = raw
                self.status = "正在确认文件写入完成"
                return
            if raw == self.processed:
                self.status = "订单文件已处理，等待更新"
                return
            current = sync_action(self.database, {"action": "sync_list"})
            receipts = self.load_receipts() if self.load_receipts else []
            sync_action(
                self.database,
                {
                    "action": "sync_import",
                    "revision": current["revision"],
                    "text": raw.decode("utf-8-sig"),
                },
                receipts,
            )
            self.processed = raw
            self.status = "订单文件已处理，等待更新"
        except Exception:
            self.pending = None
            self.status = "未导入，请检查表头、商品和状态，或手动预览排查"
