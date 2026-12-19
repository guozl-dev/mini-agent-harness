"""Import locally authorized order rows and record manual fulfillment."""

import csv
import re
import sqlite3
from contextlib import closing
from io import StringIO
from pathlib import Path

from examples.shop import SCHEMA, check, field, mutate, one
from examples.shop_match import apply_matches

HEADER = ["平台单号", "买家", "商品", "金额元", "状态"]


def _import(db: sqlite3.Connection, text: str) -> tuple[dict, set[str]]:
    text = text.removeprefix("\ufeff")
    reader = csv.reader(
        StringIO(text, newline=""),
        delimiter="\t" if "\t" in text.split("\n")[0] else ",",
        strict=True,
    )
    summary = dict(created=0, paid=0, cancelled=0, skipped=0)
    seen = set()
    paid = set()
    try:
        check(next(reader, []) == HEADER, "请按示例填写表头")
        for row in reader:
            if not row:
                continue
            check(len(seen) < 500, "每批最多 500 行")
            check(len(row) == len(HEADER), "列数不正确")
            data = dict(zip(HEADER, row, strict=True))
            reference = field(data, "平台单号", 100, True)
            check(reference not in seen, "本批次平台单号重复")
            seen.add(reference)
            buyer = field(data, "买家", 80, True)
            title = field(data, "商品", 80, True)
            amount = field(data, "金额元", 13, True)
            check(re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", amount), "金额请用元，最多两位小数")
            yuan, _, fraction = amount.partition(".")
            price = int(yuan) * 100 + int(fraction.ljust(2, "0"))
            check(price > 0, "金额必须大于零")
            stage = field(data, "状态", 8, True)
            check(stage in ("待付款", "已付款", "已取消"), "状态须为待付款、已付款或已取消")
            if stage == "已付款":
                paid.add(reference)
            order = db.execute(
                """SELECT o.*, c.name AS buyer FROM orders o JOIN customers c
                ON c.id=o.customer WHERE reference=?""",
                (reference,),
            ).fetchone()
            if order:
                check(
                    (order["buyer"], order["title"], order["price"]) == (buyer, title, price),
                    "与已有订单的买家、商品或金额冲突",
                )
                check(
                    not (stage == "已付款" and order["stage"] == "已取消"), "已取消订单请人工核对"
                )
                check(
                    stage != "已取消" or order["stage"] in ("待收款", "已取消"),
                    "已收款订单请人工核对退款",
                )
                if order["stage"] != "待收款" or stage == "待付款":
                    summary["skipped"] += 1
                    continue
                key = order["id"]
            else:
                product = db.execute(
                    "SELECT id FROM products WHERE name=? AND active=1", (title,)
                ).fetchone()
                check(product, "请先建立同名在售商品")
                db.execute("INSERT OR IGNORE INTO customers(name,note) VALUES(?, '')", (buyer,))
                customer = db.execute("SELECT id FROM customers WHERE name=?", (buyer,)).fetchone()
                mutate(
                    db,
                    "save",
                    dict(
                        table="orders",
                        product=product["id"],
                        customer=customer["id"],
                        price=price,
                        reference=reference,
                        note="闲鱼订单导入",
                    ),
                    [],
                )
                key = db.execute(
                    "SELECT id FROM orders WHERE reference=?", (reference,)
                ).fetchone()[0]
                summary["created"] += 1
            if stage != "待付款":
                target = "已收款" if stage == "已付款" else "已取消"
                mutate(
                    db,
                    "stage",
                    dict(id=key, stage=target, note=f"闲鱼导入 · {reference} · {stage}"),
                    [],
                )
                summary["paid" if stage == "已付款" else "cancelled"] += 1
        check(seen, "请添加订单")
    except (ValueError, csv.Error) as exc:
        raise ValueError(f"第 {reader.line_num} 行 · {exc}") from exc
    return summary, paid


def sync_action(path: Path, data: dict, receipts: list | None = None) -> dict:
    """Preview or apply one batch under the shared revision lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        action = data.get("action")
        db.execute("BEGIN" if action == "sync_list" else "BEGIN IMMEDIATE")
        revision = db.execute("SELECT value FROM revision").fetchone()[0]
        if action != "sync_list":
            check(data.get("revision") == revision, "数据已变化，请刷新后重试")
        summary = None
        matched = 0
        if action in ("sync_preview", "sync_import"):
            summary, paid = _import(db, field(data, "text", 300000, True))
            if action == "sync_preview":
                db.rollback()
                return dict(revision=revision, summary=summary)
            if receipts:
                matched = apply_matches(db, receipts, paid)
        elif action == "sync_confirm":
            key = data.get("id")
            order = one(db, "orders", key)
            check(
                order["kind"] == "虚拟商品" and order["stage"] in ("已收款", "待交付"),
                "订单不在交付队列",
            )
            check(order["delivery"] and order["delivery"].strip(), "请先填写订单交付内容")
            check(data.get("sent") is True, "请确认已实际发送")
            proof = field(data, "proof", 500, True)
            if order["stage"] == "已收款":
                mutate(db, "stage", dict(id=key, stage="待交付"), [])
            mutate(db, "stage", dict(id=key, stage="已交付", note="人工确认已发送 · " + proof), [])
        else:
            check(action == "sync_list", "未知同步操作")
        if action in ("sync_confirm", "sync_import") and db.total_changes:
            db.execute("UPDATE revision SET value=value+1")
            revision += 1
        queue = db.execute("""SELECT o.id,o.reference,o.title,o.delivery,c.name AS buyer
            FROM orders o JOIN customers c ON c.id=o.customer
            WHERE o.kind='虚拟商品' AND o.stage IN ('已收款','待交付') ORDER BY o.id""")
        return dict(
            revision=revision,
            queue=[dict(row) for row in queue],
            summary=summary,
            **({"matchedCount": matched} if action == "sync_import" else {}),
        )
