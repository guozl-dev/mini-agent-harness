"""Single-user local shop ledger. No marketplace or remote model requests."""

import base64
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from examples.shop_intent import parse_intent
from examples.shop_match import apply_matches, receipt_digest, review
from mini_harness.core.tools import ToolRegistry
from mini_harness.llm.types import ToolCall, ToolSpec

SCHEMA = """
CREATE TABLE IF NOT EXISTS products(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, note TEXT, kind TEXT,
 price INTEGER, active INTEGER, delivery TEXT);
CREATE TABLE IF NOT EXISTS customers(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS orders(
 id INTEGER PRIMARY KEY AUTOINCREMENT, customer INTEGER REFERENCES customers,
 product INTEGER REFERENCES products, title TEXT, kind TEXT, price INTEGER,
 reference TEXT UNIQUE, receipt TEXT UNIQUE, note TEXT, due TEXT, stage TEXT, delivery TEXT,
 created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, orderId INTEGER REFERENCES orders ON DELETE CASCADE,
 stage TEXT, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS files(
 id INTEGER PRIMARY KEY AUTOINCREMENT, orderId INTEGER REFERENCES orders ON DELETE CASCADE,
 name TEXT, body BLOB, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS revision(id INTEGER PRIMARY KEY, value INTEGER);
INSERT OR IGNORE INTO revision VALUES(1,0);
"""
FLOW = {
    "待收款": ["已收款", "已取消"],
    "已收款": ["开发中", "待交付"],
    "开发中": ["测试中"],
    "测试中": ["开发中", "待交付"],
    "待交付": ["已交付"],
    "已交付": ["已验收", "售后中"],
    "已验收": ["售后中"],
    "售后中": ["待交付", "已验收"],
    "已取消": [],
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def field(data, name, limit=2000, required=False):
    value = data.get(name, "")
    check(
        isinstance(value, str) and len(value) <= limit and "\x00" not in value,
        "请检查输入长度或格式",
    )
    value = value.strip()
    check(not required or value, "请填写必填项")
    return value


def number(n):
    check(type(n) is int and 0 < n < 10**12, "金额或编号无效")
    return n


def next_steps(row):
    if row["stage"] == "已收款":
        return ["开发中" if row["kind"] == "定制服务" else "待交付"]
    return FLOW[row["stage"]]


def one(db, table, key):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (number(key),)).fetchone()
    check(row is not None, "记录不存在，请刷新")
    return row


def event(db, oid, stage, note):
    db.execute("INSERT INTO events(orderId,stage,note) VALUES(?,?,?)", (oid, stage, note))


def mutate(db, action, data, receipts):
    key = data.get("id")
    table = data.get("table")
    if action in ("save", "delete"):
        check(table in ("orders", "products", "customers"), "未知类型")
        current = one(db, table, key) if key is not None else None
        if action == "delete":
            check(current is not None, "缺少记录")
            if table == "orders":
                check(current["stage"] in ("待收款", "已取消"), "已收款订单保留履约记录")
            db.execute(f"DELETE FROM {table} WHERE id=?", (key,))
            return
        values = {"note": field(data, "note")}
        if table != "orders":
            values["name"] = field(data, "name", 80, True)
        if table == "products":
            check(data.get("kind") in ("虚拟商品", "定制服务"), "请选择商品类型")
            values.update(
                kind=data["kind"],
                price=number(data.get("price")),
                active=int(data.get("active") in (1, True)),
                delivery=field(data, "delivery", 8000),
            )
        if table == "orders":
            due = field(data, "due", 10)
            if due:
                check(date.fromisoformat(due).isoformat() == due, "日期无效")
            values.update(due=due, delivery=field(data, "delivery", 8000))
            if not current or current["stage"] == "待收款":
                product = one(db, "products", data.get("product"))
                customer = one(db, "customers", data.get("customer"))
                check(
                    product["active"] or current and current["product"] == product["id"],
                    "该商品已下架",
                )
                values.update(
                    product=product["id"],
                    customer=customer["id"],
                    title=product["name"],
                    kind=product["kind"],
                    price=number(data.get("price")),
                    reference=field(data, "reference", 100) or None,
                )
                if not current:
                    values["stage"] = "待收款"
                    if "delivery" not in data:
                        values["delivery"] = product["delivery"]
            else:
                check(current["stage"] != "已取消", "已取消的订单不可修改")
        if current:
            assignments = ",".join(f"{col}=?" for col in values)
            db.execute(f"UPDATE {table} SET {assignments} WHERE id=?", (*values.values(), key))
        else:
            cols = ",".join(values)
            placeholders = ",".join("?" for _ in values)
            key = db.execute(
                f"INSERT INTO {table}({cols}) VALUES({placeholders})", tuple(values.values())
            ).lastrowid
        if table == "orders":
            event(
                db,
                key,
                current["stage"] if current else "待收款",
                "更新订单" if current else "创建订单",
            )
        if table == "orders" and current is None and data.get("fromReceipt"):
            mutate(
                db,
                "stage",
                {"id": key, "stage": "已收款", "receipt": data["fromReceipt"]},
                receipts,
            )
        return
    order = one(db, "orders", key)
    if action == "link_receipt":
        check(
            order["stage"] not in ("待收款", "已取消") and not order["receipt"],
            "只能补关联未绑定流水的已收款订单",
        )
        token = field(data, "receipt", 80, True)
        check(
            any(
                r["token"] == token
                and r["amountFen"] == order["price"]
                and (
                    not order["reference"]
                    or not r.get("reference")
                    or r["reference"] == order["reference"]
                )
                for r in receipts
            ),
            "收款金额或平台单号不符，或流水不存在",
        )
        db.execute("UPDATE orders SET receipt=? WHERE id=?", (token, key))
        event(db, key, order["stage"], "补关联收款，未重复计入收入")
        return
    if action == "file":
        check(order["stage"] not in ("已取消", "已验收"), "订单已结束")
        name = field(data, "name", 160, True)
        check("/" not in name and chr(92) not in name, "文件名无效")
        body = base64.b64decode(field(data, "body", 5600000, True), validate=True)
        check(0 < len(body) <= 4194304, "文件大小须在 4 MiB 以内")
        version = db.execute(
            "INSERT INTO files(orderId,name,body) VALUES(?,?,?)", (key, name, body)
        ).lastrowid
        event(db, key, order["stage"], f"保存交付版本 #{version} · {name}")
        return
    check(action == "stage", "未知操作")
    target = data.get("stage")
    check(target in next_steps(order), "请按履约顺序推进")
    note = field(data, "note")
    if target == "已收款":
        token = field(data, "receipt", 80)
        if token:
            check(
                any(
                    r["token"] == token
                    and r["amountFen"] == order["price"]
                    and (
                        not order["reference"]
                        or not r.get("reference")
                        or r["reference"] == order["reference"]
                    )
                    for r in receipts
                ),
                "收款金额或平台单号不符，或流水不存在",
            )
            db.execute("UPDATE orders SET receipt=? WHERE id=?", (token, key))
            note = "关联账单收款 " + note
        else:
            check(note, "请记录手动确认收款的依据")
            note = "手动确认收款 · " + note
    if target == "已交付":
        check(
            order["delivery"]
            or db.execute("SELECT id FROM files WHERE orderId=?", (key,)).fetchone(),
            "先填写交付内容或保存交付文件",
        )
        check(note, "请记录实际交付方式或凭据")
    if target == "售后中":
        check(note, "请填写售后问题")
    db.execute("UPDATE orders SET stage=? WHERE id=?", (target, key))
    event(db, key, target, note)


def snapshot(db, receipts):
    def rows(sql):
        return [dict(r) for r in db.execute(sql)]

    orders = rows("""SELECT o.*,c.name AS buyer FROM orders o JOIN customers c
        ON o.customer=c.id ORDER BY o.id DESC""")
    for o in orders:
        o["next"] = next_steps(o)
    return dict(
        products=rows("SELECT * FROM products ORDER BY id DESC"),
        customers=rows("SELECT * FROM customers ORDER BY id DESC"),
        orders=orders,
        files=rows("SELECT id,orderId,name,created FROM files ORDER BY id DESC"),
        events=rows("SELECT * FROM events ORDER BY id DESC"),
        receipts=receipts,
        matching={**review(orders, receipts)[0], "receiptDigest": receipt_digest(receipts)},
        revision=db.execute("SELECT value FROM revision").fetchone()[0],
    )


def assist(state, text):
    intent = parse_intent(text)
    registry = ToolRegistry()

    def lookup():
        if intent["action"] == "draft":

            def match(table, name):
                return next((r for r in state[table] if r["name"] == name), None)

            c = match("customers", intent["customer"])
            p = match("products", intent["product"])
            if not c or not p or not p["active"]:
                return {"answer": "未找到对应客户或在售商品，请先建档，名称需完全一致。"}
            price = p["price"] if intent["priceFen"] is None else number(intent["priceFen"])
            return {
                "answer": "已准备草稿，核对后保存才会创建订单。",
                "draft": {"customer": c["id"], "product": p["id"], "price": price},
            }
        kind = intent["kind"]
        keyword = intent["keyword"].lower()
        if kind == "fees":
            items = [
                r for r in state["receipts"] if r.get("feeFen") is None and keyword in r["date"]
            ]
            lines = [f"有 {len(items)} 笔收款未匹配同月服务费，请核对免收或跨月扣费。"]
            for r in items[:20]:
                lines.append(f"{r['date']} · {r['amountFen'] / 100:.2f} 元")
            return {"answer": "\n".join(lines)}
        if kind == "bills":
            receipts = state["receipts"]
            used = {o["receipt"] for o in state["orders"]}
            unlinked = sum(r["token"] not in used for r in receipts)
            return {"answer": f"账单有 {len(receipts)} 笔交易收款，{unlinked} 笔尚未关联本地订单。"}
        source = kind if kind in ("products", "customers") else "orders"
        rows = state[source]
        if kind == "unfinished":
            rows = [
                o
                for o in rows
                if o["stage"] in ("已收款", "开发中", "测试中", "待交付", "售后中")
                and o["kind"] == "定制服务"
            ]
        if kind in ("unpaid", "delivery"):
            stage = "待收款" if kind == "unpaid" else "待交付"
            rows = [o for o in rows if o["stage"] == stage]
        if kind in ("pending", "tasks"):
            rows = [o for o in rows if o["stage"] not in ("已验收", "已取消")]
            if kind == "tasks":
                rows = [o for o in rows if o["kind"] == "定制服务" and o["stage"] != "待收款"]
        if keyword:
            rows = [
                r
                for r in rows
                if keyword
                in " ".join(
                    str(r.get(k) or "")
                    for k in ("id", "buyer", "title", "name", "reference", "stage")
                ).lower()
            ]
        if kind == "sales":
            paid = [o for o in rows if o["stage"] not in ("待收款", "已取消")]
            amount = sum(o["price"] for o in paid)
            return {
                "answer": f"本地已收款订单 {len(paid)} 笔，共 {amount / 100:.2f} 元。"
                "未关联的历史账单不重复计入。"
            }
        lines = [f"找到 {len(rows)} 条记录，最多展示 20 条。"]
        for r in rows[:20]:
            info = r.get("name") or f"{r['buyer']} · {r['title']} · {r['stage']}"
            lines.append(f"#{r['id']} {info}")
        return {"answer": "\n".join(lines)}

    tool = "draft_order" if intent["action"] == "draft" else "lookup_" + intent["kind"]
    registry.register(
        ToolSpec(name=tool, description="Local shop request"), lambda: json.dumps(lookup())
    )
    result = registry.execute(ToolCall(id="shop", name=tool))
    check(result.ok, "无法完成，请核对名称与金额")
    return {**json.loads(result.output), "tool": tool, "durationMs": result.duration_ms}


def dispatch(path: Path, data: dict, receipts: list) -> dict:
    action = data.get("action")
    if isinstance(action, str) and action.startswith("backup_"):
        from examples.shop_backup import backup_action

        return backup_action(path, data)
    if isinstance(action, str) and action.startswith("sync_"):
        from examples.shop_sync import sync_action

        return sync_action(path, data, receipts)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        if action == "advice":
            from examples.shop_advice import advice

            return advice(snapshot(db, receipts), field(data, "text", 300, True))
        if action == "download":
            row = one(db, "files", data.get("id"))
            return {"name": row["name"], "body": base64.b64encode(row["body"]).decode()}
        if action == "assist":
            return assist(snapshot(db, receipts), field(data, "text", 300, True))
        if action != "list":
            db.execute("BEGIN IMMEDIATE")
            check(
                data.get("revision") == db.execute("SELECT value FROM revision").fetchone()[0],
                "数据已变化，请先刷新",
            )
            if action == "match_receipts":
                check(
                    data.get("receiptDigest") == receipt_digest(receipts),
                    "账单已变化或缺少预览，请刷新后重新核对",
                )
                matched = apply_matches(db, receipts)
                if matched:
                    db.execute("UPDATE revision SET value=value+1")
                return {**snapshot(db, receipts), "matchedCount": matched}
            try:
                mutate(db, action, data, receipts)
            except sqlite3.IntegrityError as exc:
                raise ValueError("名称、平台单号或收款已占用，或存在关联订单，无法操作") from exc
            db.execute("UPDATE revision SET value=value+1")
        return snapshot(db, receipts)
