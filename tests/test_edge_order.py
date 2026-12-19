import pytest

from scripts.edge_order import draft


def test_edge_order():
    data = draft(
        [
            "订单编号：00123",
            "买家昵称",
            "甲",
            "商品名称: 测试",
            "实付款：￥12.50",
            "交易状态：已付款",
            "地址:私密",
        ]
    )
    assert data["text"].splitlines()[1] == "00123\t甲\t测试\t12.50\t已付款"


@pytest.mark.parametrize("extra", ["请先登录", "安全验证", "订单编号：99999"])
def test_edge_reject(extra):
    with pytest.raises(ValueError):
        draft(["订单号:12345", extra])


def test_edge_uncertain():
    assert (
        draft(["订单号：12345", "订单金额：1", "实付款：2", "交易状态：已付款", "退款中"])[
            "text"
        ].splitlines()[1]
        == "12345\t\t\t\t"
    )
