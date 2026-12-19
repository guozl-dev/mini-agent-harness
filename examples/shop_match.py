"""Exact local receipt matching. Never infer payment status from a bill."""

import json
from collections import Counter
from hashlib import sha256

PAID = {"已收款", "开发中", "测试中", "待交付", "已交付", "已验收", "售后中"}


def receipt_digest(receipts):
    """Bind a manual batch to the complete bill snapshot, including hidden tokens."""
    return sha256(json.dumps(receipts, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def review(orders, receipts):
    """Return a public report and private link candidates from the same snapshot."""
    by_ref = {o["reference"]: o for o in orders if o["reference"]}
    owners = {o["receipt"]: o for o in orders if o["receipt"]}
    refs = Counter(r.get("reference") for r in receipts)
    tokens = Counter(r["token"] for r in receipts)
    rows = []
    candidates = []
    linked = 0
    for r in receipts:
        ref, token = r.get("reference"), r["token"]
        order = by_ref.get(ref)
        owner = owners.get(token)
        amount, fee = r["amountFen"], r.get("feeFen")
        reasons = []
        if not ref:
            reasons.append("流水缺少平台单号")
        elif refs[ref] > 1:
            reasons.append("同一单号多笔收款")
        if not token or tokens[token] > 1:
            reasons.append("流水标识缺失或重复")
        if type(amount) is not int or amount <= 0:
            reasons.append("收款金额无效")
        elif fee is None:
            reasons.append("未匹配服务费")
        elif type(fee) is not int or not 0 < fee < amount:
            reasons.append("服务费异常")
        if owner and owner != order:
            reasons.append("流水已被其他订单占用" if order else "已关联订单的单号不符或缺失")
        if not order:
            if ref and not owner:
                reasons.append("未找到订单")
        else:
            if order["stage"] not in PAID:
                reasons.append("已取消订单有收款" if order["stage"] == "已取消" else "尚未确认收款")
            if amount != order["price"]:
                reasons.append("金额不符")
            if order["receipt"] and owner != order:
                reasons.append("订单已关联其他流水")
        if not reasons:
            if owner:
                linked += 1
                continue
            candidates.append((order, token))
        target = order or owner
        rows.append(
            dict(
                orderId=target["id"] if target else None,
                reference=ref,
                price=target["price"] if target else None,
                date=r.get("date"),
                amountFen=amount,
                feeFen=fee,
                reason="、".join(reasons),
            )
        )
    for order in orders:
        ref, token = order["reference"], order["receipt"]
        if token and token not in tokens:
            reason = "已关联流水不在当前账单"
        elif not token and order["stage"] in PAID and (not ref or ref not in refs):
            reason = "当前账单无对应收款" if ref else "订单缺少平台单号"
        else:
            continue
        rows.append(
            dict(
                orderId=order["id"],
                reference=ref,
                price=order["price"],
                amountFen=None,
                feeFen=None,
                date=None,
                reason=reason,
            )
        )
    return dict(
        eligible=len(candidates), linked=linked, issues=len(rows) - len(candidates), rows=rows
    ), candidates


def apply_matches(db, receipts, scope=None):
    """Called only inside the caller's revision-checked write transaction."""
    from examples.shop import event

    _, candidates = review(db.execute("SELECT * FROM orders").fetchall(), receipts)
    count = 0
    for order, token in candidates:
        if scope is not None and order["reference"] not in scope:
            continue
        db.execute("UPDATE orders SET receipt=? WHERE id=?", (token, order["id"]))
        event(db, order["id"], order["stage"], "自动关联收款 · 已核对平台单号、金额和服务费")
        count += 1
    return count
