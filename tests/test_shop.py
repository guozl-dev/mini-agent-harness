"""End-to-end local store tests using only disposable data."""

import base64
from http.client import HTTPConnection
from threading import Thread

import pytest

from examples.shop import dispatch
from scripts.serve_bills import make_server


@pytest.fixture()
def api(tmp_path):
    path = tmp_path / "sample.sqlite"
    receipts = [{"token": "test", "date": "2025-01-02", "amountFen": 1200}]

    def call(action="list", **kwargs):
        revision = dispatch(path, {"action": "list"}, receipts)["revision"]
        return dispatch(path, {"action": action, "revision": revision, **kwargs}, receipts)

    call("save", table="customers", name="试用")
    call("save", table="products", name="软件", kind="定制服务", price=1200, active=True)
    return call


def test_service_lifecycle(api):
    draft = api("assist", text="创建订单 试用 软件 12.00")
    assert draft["draft"] == {"price": 1200, "customer": 1, "product": 1}
    assert not api()["orders"]
    api("save", table="orders", **draft["draft"])
    with pytest.raises(ValueError):
        api("stage", id=1, stage="已交付")
    api("stage", id=1, stage="已收款", receipt="test")
    assert "软件" in api("assist", text="查询任务")["answer"]
    for stage in ["开发中", "测试中", "待交付"]:
        api("stage", id=1, stage=stage)
    with pytest.raises(ValueError):
        api("stage", id=1, stage="已交付", note="测试")
    body = base64.b64encode(b"version one").decode()
    api("file", id=1, name="v1.txt", body=body)
    assert api("download", id=1)["body"] == body
    for stage in ["已交付", "已验收", "售后中", "待交付", "已交付", "已验收"]:
        api("stage", id=1, stage=stage, note="记录")
    assert api()["orders"][0]["stage"] == "已验收"
    assert "12.00" in api("assist", text="销售统计")["answer"]
    assert len(api()["events"]) == 12


def test_crud_races_and_receipt_reuse(api):
    api("save", table="customers", id=1, name="新名称")
    api(
        "save",
        table="products",
        id=1,
        name="下载",
        kind="虚拟商品",
        price=1200,
        delivery="说明",
        active=True,
    )
    params = dict(table="orders", product=1, customer=1, price=1200)
    api("save", **params)
    api("save", **params)
    with pytest.raises(ValueError):
        api("save", revision=1, **params)
    with pytest.raises(ValueError):
        api("delete", table="customers", id=1)
    api("stage", id=1, stage="已收款", receipt="test")
    with pytest.raises(ValueError):
        api("stage", id=2, stage="已收款", receipt="test")
    assert api()["orders"][0]["stage"] == "待收款"
    api("delete", table="orders", id=2)
    api("stage", id=1, stage="待交付")
    api("stage", id=1, stage="已交付", note="已手动发送")
    with pytest.raises(ValueError):
        api("delete", table="orders", id=1)
    assert api()["orders"][0]["delivery"] == "说明"
    assert api()["orders"][0]["buyer"] == "新名称"
    api("save", table="customers", name="临时")
    assert len(api("delete", table="customers", id=2)["customers"]) == 1


def test_shop_http(tmp_path):
    with make_server([], 0, database=tmp_path / "shop.db") as server:
        worker = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            for origin, expected in [("https://example.org", 403), ("http://127.0.0.1:5175", 200)]:
                c = HTTPConnection(*server.server_address, timeout=5)
                c.request(
                    "POST",
                    "/harness/shop",
                    '{"action":"list"}',
                    {"Origin": origin, "Content-Type": "application/json", "X-Workbench-Shop": "1"},
                )
                r = c.getresponse()
                assert r.status == expected
                assert r.getheader("Cache-Control") == "no-store"
                c.close()
        finally:
            server.shutdown()
            worker.join()


def test_receipt_backfill_is_atomic(api):
    order = dict(table="orders", product=1, customer=1, price=1200, fromReceipt="test")
    with pytest.raises(ValueError):
        api("save", **(order | {"price": 1100}))
    assert not api()["orders"]
    state = api("save", **order)
    assert state["orders"][0]["stage"] == "已收款"
    assert len(state["events"]) == 2
    with pytest.raises(ValueError):
        api("save", **order)
    assert len(api()["orders"]) == 1
    assert "软件" in api("assist", text="哪些脚本服务还没有交付？")["answer"]
    assert "12.00" in api("assist", text="一月没有匹配服务费的订单")["answer"]
    assert "有 0 笔" in api("assist", text="二月未匹配服务费的收款")["answer"]


def test_payment_link_after_import_does_not_duplicate_sales(api):
    api("sync_import", text="平台单号,买家,商品,金额元,状态\n001,试用,软件,12,已付款")
    before = api("assist", text="销售统计")["answer"]
    order = api("link_receipt", id=1, receipt="test")["orders"][0]
    assert order["receipt"] == "test" and order["stage"] == "已收款"
    assert api("assist", text="销售统计")["answer"] == before
    with pytest.raises(ValueError):
        api("link_receipt", id=1, receipt="test")
