"""Synthetic ledger and receipts only."""

import pytest

from examples.shop import dispatch

HEADER = "平台单号,买家,商品,金额元,状态\n"
A, B = "001234567890", "001234567891"


def receipt(ref=A, **changes):
    return dict(reference=ref, amountFen=105, token="test" + ref, feeFen=3) | changes


@pytest.fixture
def api(tmp_path):
    path = tmp_path / "match.sqlite"

    def call(action="list", receipts=None, **changes):
        revision = dispatch(path, {"action": "list"}, [])["revision"]
        if action == "match_receipts" and "receiptDigest" not in changes:
            changes["receiptDigest"] = call(receipts=receipts)["matching"]["receiptDigest"]
        return dispatch(path, dict(action=action, revision=revision) | changes, receipts or [])

    call("save", table="products", name="样品", kind="虚拟商品", price=105, active=True)
    return call


def batch(ref=A, status="已付款"):
    return HEADER + f"{ref},测试,样品,1.05,{status}"


def test_import_and_manual_match_are_idempotent(api):
    bills = [receipt(), receipt(B)]
    api("sync_import", text=batch(B))
    api("sync_preview", bills, text=batch())
    assert api(receipts=bills)["matching"]["eligible"] == 1
    first = api("sync_import", bills, text=batch())
    assert first["matchedCount"] == 1
    again = api("sync_import", bills, text=batch())
    assert again["revision"] == first["revision"] and again["matchedCount"] == 0
    with pytest.raises(ValueError, match="刷新"):
        api("match_receipts", bills, revision=1)
    result = api("match_receipts", bills)
    assert result["matchedCount"] == 1
    assert result["matching"] == dict(
        eligible=0,
        linked=2,
        issues=0,
        rows=[],
        receiptDigest=api(receipts=bills)["matching"]["receiptDigest"],
    )
    assert all(o["stage"] == "已收款" for o in result["orders"])
    retry = api("match_receipts", bills)
    assert retry["matchedCount"] == 0 and retry["revision"] == result["revision"]
    assert retry["events"] == result["events"]


@pytest.mark.parametrize(
    ("bills", "reason"),
    [
        ([receipt(feeFen=None)], "未匹配服务费"),
        ([receipt(feeFen=0)], "服务费异常"),
        ([receipt(feeFen=105)], "服务费异常"),
        ([receipt(amountFen=106)], "金额不符"),
        ([receipt(B)], "未找到订单"),
        ([receipt(reference=None)], "缺少平台单号"),
        ([receipt(), receipt(token="other")], "同一单号多笔收款"),
        ([receipt(), receipt(B, token="test" + A)], "流水标识缺失或重复"),
    ],
)
def test_unsafe(api, bills, reason):
    assert api("sync_import", bills, text=batch())["matchedCount"] == 0
    report = api("match_receipts", bills)
    assert not report["orders"][0]["receipt"]
    assert reason in report["matching"]["rows"][0]["reason"]


@pytest.mark.parametrize("status", ["待付款", "已取消"])
def test_not_paid(api, status):
    api("sync_import", [receipt()], text=batch(status=status))
    report = api("match_receipts", [receipt()])
    assert report["matching"]["issues"] == 1
    assert not report["orders"][0]["receipt"]


def test_link_conflict_and_rollback(api):
    with pytest.raises(ValueError):
        api("sync_import", [receipt()], text=batch() + "\n错误")
    assert not api()["orders"]
    api("sync_import", [receipt()], text=batch())
    api("sync_import", text=batch(B))
    result = api("match_receipts", [receipt(B, token="test" + A), receipt(token="changed")])
    assert result["matchedCount"] == 0
    assert result["matching"]["issues"] == 2
    assert [o["receipt"] for o in result["orders"]] == [None, "test" + A]


@pytest.mark.parametrize("changed", [[receipt(token="new")], [receipt(feeFen=5)], [receipt(B)], []])
def test_manual_match_requires_same_bills(api, changed):
    api("sync_import", text=batch() + f"\n{B},测试,样品,1.05,已付款")
    preview = api(receipts=[receipt()])
    for digest in (None, preview["matching"]["receiptDigest"]):
        with pytest.raises(ValueError, match="账单已变化"):
            api("match_receipts", changed, receiptDigest=digest)
    after = api(receipts=changed)
    assert after["revision"] == preview["revision"]
    assert after["events"] == preview["events"]
    assert all(o["receipt"] is None for o in after["orders"])
