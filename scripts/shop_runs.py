"""Local operational metrics. Never store prompts, completions, customer or receipt IDs."""

import sqlite3
import time
import uuid
from contextlib import closing

ACTIONS = {"assist", "advice", "sync_reply", "kb_search", "kb_eval"}
TOOLS = {
    "lookup_products",
    "lookup_orders",
    "lookup_customers",
    "lookup_sales",
    "draft_order",
    "shop_summary",
}


def metric(value):
    return min(value, 10**9) if type(value) is int and value >= 0 else 0


class RunLog:
    def __init__(self, database):
        self.path = database.with_name(database.name + ".runs.sqlite3")

    def write(self, action, started, result, status):
        if action not in ACTIONS:
            return
        tool = result.get("tool")
        mode = (
            "error"
            if status >= 400
            else "fallback"
            if result.get("fallback") or result.get("mode") == "fallback"
            else "ok"
        )
        sources = result.get("sources") or []
        row = (
            uuid.uuid4().hex[:12],
            int(time.time()),
            action,
            tool if tool in TOOLS else action,
            mode,
            max(1, round((time.perf_counter() - started) * 1000)),
            round(float(result.get("retrieval_ms", 0)), 2)
            if type(result.get("retrieval_ms")) in (float, int)
            else 0,
            len(sources) if isinstance(sources, list) else 0,
            metric(result.get("input_tokens", result.get("inputTokens"))),
            metric(result.get("output_tokens", result.get("outputTokens"))),
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=0.5)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs(
            trace TEXT, created INTEGER, action TEXT, tool TEXT, status TEXT, elapsed INTEGER,
            retrieval INTEGER,hits INTEGER, input INTEGER, output INTEGER)""")
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)", row)
            db.execute(
                "DELETE FROM runs WHERE rowid NOT IN ("
                "SELECT rowid FROM runs ORDER BY rowid DESC LIMIT 200)"
            )

    def read(self):
        if not self.path.exists():
            return {"runs": []}
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return {
                "runs": [
                    dict(r) for r in db.execute("SELECT * FROM runs ORDER BY rowid DESC LIMIT 200")
                ]
            }
