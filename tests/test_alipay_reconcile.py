"""Synthetic bills only."""

from pathlib import Path
from zipfile import ZipFile

import pytest

from examples.alipay_reconcile import reconcile


@pytest.mark.parametrize("fault", ["none", "duplicate", "balance", "total"])
def test_monthly_reconciliation(tmp_path: Path, fault: str) -> None:
    path = tmp_path / "sample.zip"
    detail = (
        "账务流水号,业务流水号,商户订单号,商品名称,发生时间,对方账号,"
        "收入金额（+元）,支出金额（-元）,账户余额（元）,交易渠道,业务类型,备注\n"
        "a,b,c,,2025-01-02,,5.00,0.00,6.00,,交易付款,\n"
        "d,b,c,,2025-01-02,,0.00,-0.10,5.90,,交易分账,服务费\n"
        "e,b,c,,2025-01-02,,0.00,-0.20,5.70,,交易分账,服务费\n"
    )
    summary = (
        "类型,收入笔数,收入金额（+元）,支出笔数,支出金额（-元）,总金额（元）\n"
        "合计,1,5.00,2,-0.30,4.70"
    )
    if fault == "duplicate":
        detail = detail.replace("d,b,c", "a,b,c")
    if fault == "balance":
        detail = detail.replace("5.90", "5.80")
    if fault == "total":
        summary = summary.replace("4.70", "4.50")
    detail = detail.replace(",b,c,", ",b,T200P0012345678901234567,")
    with ZipFile(path, "w") as archive:
        archive.writestr("summary.csv", summary.encode("gb18030"))
        archive.writestr("detail.csv", detail.encode("gb18030"))
    if fault != "none":
        with pytest.raises(ValueError):
            reconcile(path)
        return
    receipts = []
    result = reconcile(path, receipts=receipts)
    assert receipts[0]["reference"] == "0012345678901234567"
    assert "0012345678901234567" not in str(result)
    assert result["matched"] == 1 and result["feeRows"] == 2
    assert result["feeFen"] == 30 and result["netFen"] == 470
