"""Reconcile Alipay exports. Merchant references are for the local receipt view only."""

import argparse
import csv
import json
import re
import zipfile
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path


def fen(value: str) -> int:
    if not re.fullmatch(r"-?[0-9]{1,15}\.[0-9]{2}", value):
        raise ValueError("金额格式不符")
    return int(value.replace(".", ""))


def reconcile(path: Path, *, receipts: list | None = None) -> dict:
    with zipfile.ZipFile(path) as archive:
        files = [f for f in archive.infolist() if not f.is_dir()]
        if len(files) != 2 or sum(f.file_size for f in files) > 16_000_000:
            raise ValueError("需要一份明细和一份汇总，解压后合计最多 16 MB")
        tables = {}
        for entry in files:
            text = archive.read(entry).decode("gb18030")
            rows = [
                [cell.strip() for cell in row]
                for row in csv.reader(text.splitlines(), strict=True)
                if row and not row[0].startswith("#")
            ]
            tables[rows[0][0]] = rows
    detail = tables["账务流水号"]
    summary = tables["类型"]
    if detail[0] != (
        "账务流水号,业务流水号,商户订单号,商品名称,发生时间,对方账号,"
        "收入金额（+元）,支出金额（-元）,账户余额（元）,交易渠道,业务类型,备注"
    ).split(",") or summary[
        0
    ] != "类型,收入笔数,收入金额（+元）,支出笔数,支出金额（-元）,总金额（元）".split(","):
        raise ValueError("不支持该表头")
    totals = [row for row in summary if row[0] == "合计"]
    if len(totals) != 1 or len(detail) < 2:
        raise ValueError("缺少唯一合计或有效明细")
    _, n_in, incoming, n_out, outgoing, net = totals[0]
    counts = Counter()
    payments = {}
    fees = Counter()
    daily = Counter()
    seen = set()
    balance = None
    month = detail[1][4][:7]
    receipt_rows = {}
    for row in detail[1:]:
        if len(row) != 12 or not row[0] or row[0] in seen:
            raise ValueError("明细列错误或流水号重复")
        seen.add(row[0])
        day = date.fromisoformat(row[4][:10]).isoformat()
        if day[:7] != month:
            raise ValueError("包含跨月明细")
        credit, debit, current = map(fen, row[6:9])
        if credit < 0 or debit > 0 or bool(credit) == bool(debit):
            raise ValueError("收支方向不明确")
        if balance is not None and balance + credit + debit != current:
            raise ValueError("逐笔余额未通过核对")
        balance = current
        counts["incomeCount"] += bool(credit)
        counts["expenseCount"] += bool(debit)
        counts["incomeFen"] += credit
        counts["expenseFen"] -= debit
        key = (row[1], row[2])
        if row[10] == "交易付款" and credit:
            if not all(key) or key in payments:
                raise ValueError("收款关联键不唯一")
            payments[key] = (day, credit)
            if receipts is not None:
                reference = re.fullmatch(r"T200P([0-9]{10,32})", row[2])
                receipt_rows[key] = {
                    **({"reference": reference[1]} if reference else {}),
                    "token": sha256(row[0].encode()).hexdigest(),
                    "date": day,
                    "amountFen": credit,
                    "time": row[4][11:19],
                }
            daily[day] += credit
        elif row[10] == "交易分账" and debit and "服务费" in row[3] + row[11]:
            if not all(key):
                raise ValueError("分账缺少关联键")
            fees[key] -= debit
            counts["feeRows"] += 1
        elif row[10] == "转账":
            counts["transferOutFen"] -= debit
            counts["transferInFen"] += credit
    counts["netFen"] = counts["incomeFen"] - counts["expenseFen"]
    if (
        counts["incomeCount"],
        counts["incomeFen"],
        counts["expenseCount"],
        -counts["expenseFen"],
        counts["netFen"],
    ) != (int(n_in), fen(incoming), int(n_out), fen(outgoing), fen(net)):
        raise ValueError("汇总与明细不符")
    if receipts is not None:
        for key, info in receipt_rows.items():
            receipts.append({**info, "feeFen": fees.get(key)})
    unmatched = [
        {"date": day, "amountFen": amount}
        for key, (day, amount) in payments.items()
        if key not in fees
    ]
    return {
        "month": month,
        "rows": len(seen),
        **counts,
        "paymentCount": len(payments),
        "paymentFen": sum(amount for _, amount in payments.values()),
        "feeFen": sum(fees.values()),
        "matched": len(payments.keys() & fees.keys()),
        "unmatchedFeeGroups": len(fees.keys() - payments.keys()),
        "unmatchedPaymentFen": sum(item["amountFen"] for item in unmatched),
        "unmatchedPayments": unmatched,
        "dailyPaymentFen": dict(sorted(daily.items())),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        results = [reconcile(path) for path in args.archives]
        if len({r["month"] for r in results}) != len(results):
            raise ValueError("月份重复")
    except (ValueError, KeyError, IndexError, OSError, RuntimeError, csv.Error, zipfile.BadZipFile):
        parser.error("账单无法读取或核对失败，请检查原始 ZIP 格式、月份和余额")
    print(json.dumps(results, indent=2))
