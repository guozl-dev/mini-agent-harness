import time
from xml.etree.ElementTree import Element, SubElement

import pytest

from scripts import edge_inbox as edge
from scripts import phone_sales as phone


def row(v="", t="Text", c="", link="", k=""):
    return dict(v=v, t=t, c=c, l=link, k=k)


def test_real_shapes():
    rows = [
        row("我卖出的"),
        row(c="itemStatus--v"),
        row("演示商品 ¥ 8 .00 卖家", "Hyperlink", "feeds-item-wrap--a", "/item", "123"),
    ]
    assert not edge.parse([dict(path="/bought", rows=rows)])
    assert edge.parse([dict(path="/personal", rows=rows)])["商品", "123"] == [
        "123",
        "演示商品",
        "8.00",
        "状态待核实",
    ]
    with pytest.raises(ValueError):
        edge.parse([dict(path="/im", rows=[row("安全验证")])])


def test_schedule(tmp_path, monkeypatch):
    chat = [row(c="conversation-item--v"), row("甲"), row("摘要"), row("12:30")]
    pages = [dict(path="/im", rows=chat + chat + [row(c="chat-main"), row("正文")])]
    monkeypatch.setattr(edge, "read_pages", lambda: pages)
    box = edge.Inbox(tmp_path / "db")
    assert box.handle("sync_scan")["entries"] == [
        {"kind": "消息", "fields": ["甲", "摘要", "12:30"]}
    ]
    assert "更新 0" in box.handle("sync_scan")["status"]
    chat[2]["v"] = "新摘要"
    box.handle("sync_start")
    try:
        for _ in range(100):
            if len(box.handle("sync_inbox")["entries"]) == 2:
                break
            time.sleep(0.01)
        assert len(box.handle("sync_inbox")["entries"]) == 2
    finally:
        assert not box.handle("sync_stop")["running"]
    assert not (tmp_path / "db").exists()


def card():
    n = Element("node", text="订单卡片")
    for v in ("甲, 甲", "交易成功, 交易成功", "", "商品, 商品", "", "联系买家"):
        SubElement(n, "node", text=v)
    n[2].attrib.update({"class": "android.widget.ImageView", "bounds": "[50,100][250,300]"})
    for v in ("¥", "8", ".00"):
        SubElement(n[4], "node", text=v + "\u200b")
    return n


def test_batch(monkeypatch, tmp_path):
    listing = [
        Element("node", {"class": "android.widget.EditText", "text": "搜索卖出的宝贝"}),
        card(),
        card(),
    ]
    details = [
        [Element("node", text=f"商品\n¥8.00\n实际到手\n¥7.90\n订单编号\n1234567890\u200b{i}\n复制")]
        for i in (1, 2)
    ]
    frames = iter([listing, details[0], listing, details[1]])
    monkeypatch.setattr(phone, "screen", lambda: next(frames))
    monkeypatch.setattr(phone.time, "sleep", lambda _: None)
    calls = []
    monkeypatch.setattr(phone, "adb", lambda *args: calls.append(args))
    box = edge.Inbox(tmp_path / "db")
    data = box.handle("sync_phone")
    assert len(data["entries"]) == 2
    assert "12345678901\t甲\t商品\t8.00\t已付款" in data["text"]
    assert len(calls) == 4
    with pytest.raises(ValueError):
        phone.cards(listing[1:])
    with pytest.raises(ValueError):
        phone.detail(details[0], ("甲", "其他", "¥8.00", "交易成功"))


def test_peer_only():
    rows = [
        row(c="conversation-item--x conversation-item-active--y"),
        row("示例"),
        row("摘要"),
        row("12:30"),
        row(c="chat-main"),
        row(c="ant-list-item"),
        row(c="avatar--x"),
        row(c="ant-dropdown-trigger message-content--abc"),
        row("收到的内容"),
        row(c="ant-list-item"),
        row(c="ant-dropdown-trigger message-content--abc"),
        row("自己发送"),
        row(c="avatar--x"),
    ]
    values = list(edge.parse([dict(path="/im", rows=rows)]).values())
    assert values == [["示例", "摘要", "12:30"], ["示例", "对方消息", "收到的内容"]]


def chat_screen():
    title = Element("node", text="消息")
    tab = Element("node", {"text": "我的", "resource-id": "app:id/tab_title"})
    view = Element(
        "node",
        {"class": "android.widget.ScrollView", "scrollable": "true", "bounds": "[0,100][700,1500]"},
    )
    for name in ("通知消息", "小甲"):
        group = SubElement(view, "node", text="12-18", bounds="[0,100][700,300]")
        for y, v in [(120, name), (180, "示例摘要")]:
            SubElement(
                group,
                "node",
                {"class": "android.view.View", "text": v, "bounds": f"[60,{y}][200,{y + 40}]"},
            )
    return [title, tab, view]


def test_messages_no_chat_entry(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(phone, "screen", chat_screen)
    monkeypatch.setattr(phone, "adb", lambda *args: calls.append(args))
    monkeypatch.setattr(phone.time, "sleep", lambda _: None)
    box = edge.Inbox(tmp_path / "db")
    box.batch(True)
    assert len(calls) == 1 and calls[0][2] == "swipe"
    assert box.handle("sync_inbox")["entries"] == [
        {"kind": "消息", "fields": ["小甲", "示例摘要", "12-18"]}
    ]
    assert len(phone.read_phone(box.stop)[1]) == 1
    assert len(calls) == 1
    box.stop.set()
    box.batch(True)
    assert len(calls) == 1


def test_overlap_and_disconnect(tmp_path, monkeypatch):
    def pages(*args):
        row = ("订单", "123", ["123", "示例", "商品", "1", "待付款"])
        yield 1, [row]
        yield 2, [row]
        raise ValueError("手机断开")

    monkeypatch.setattr(phone, "paginate", pages)
    box = edge.Inbox(tmp_path / "db")
    box.batch(False)
    assert "手机断开" in box.status
    assert len(box.handle("sync_inbox")["entries"]) == 1


def test_abbreviated_detail():
    from xml.etree.ElementTree import Element

    title = "测试脚本资料测试脚本资料"
    node = Element("node", text=title + "\n¥8.00\n订单编号\n111111111111")
    assert (
        phone.detail([node], ("甲", title + "完整标题", "¥8.00", "交易成功"))[1] == "111111111111"
    )
    with pytest.raises(ValueError):
        phone.detail([node], ("甲", title + "完整标题", "¥9.00", "交易成功"))


def test_quick_mode_never_opens_detail(monkeypatch, tmp_path):
    view = Element(
        "node",
        {"class": "android.widget.ScrollView", "scrollable": "true", "bounds": "[0,100][700,1500]"},
    )
    item = card()
    view.append(item)
    nodes = [
        Element("node", {"class": "android.widget.EditText", "text": "搜索卖出的宝贝"}),
        view,
        item,
    ]
    monkeypatch.setattr(phone, "screen", lambda: nodes)
    calls = []
    monkeypatch.setattr(phone, "adb", lambda *args: calls.append(args))
    monkeypatch.setattr(phone.time, "sleep", lambda _: None)
    box = edge.Inbox(tmp_path / "db")
    box.batch("fast")
    assert [c[2] for c in calls] == ["swipe"]
    data = box.handle("sync_inbox")
    assert data["entries"][0]["kind"] == "速览"
    assert len(data["text"].splitlines()) == 1
    assert phone.read_phone(box.stop)[1][0][0] == "速览"
    with pytest.raises(ValueError):
        phone.lookup(["不匹配"])
    assert len(calls) == 1
    monkeypatch.setattr(
        phone, "open_detail", lambda c: ("订单", "1", ["1", c[0], c[1], "8", "已付款"])
    )
    assert len(box.lookup(data["entries"][0]["fields"])["entries"]) == 2


def test_order_with_quantity_line():
    item = card()
    item.insert(4, Element("node", text="购买数量:2件"))
    title = Element("node", {"class": "android.widget.EditText", "text": "搜索卖出的宝贝"})
    assert phone.cards([title, item])[0][:4] == ("甲", "商品", "¥8.00", "交易成功")
    item.insert(5, item[5])
    with pytest.raises(ValueError):
        phone.cards([title, item])


def quick(name):
    return phone.summary((name, "测试", "¥1", "交易成功"))


def test_incremental_cached_boundary(monkeypatch, tmp_path):
    visited = []

    def pages(mode, cancel, limit):
        assert mode == "fast"
        for index, names in enumerate(["甲", "甲", "新", "乙", "乙丙", "旧"], 1):
            visited.append(index)
            yield index, [quick(name) for name in names]

    monkeypatch.setattr(phone, "paginate", pages)
    box = edge.Inbox(tmp_path / "db")
    box.save({(k, r): fields for k, r, fields in map(quick, "甲乙丙")})
    box.batch("fast", 10)
    assert visited == [1, 2, 3, 4, 5]
    assert "增量扫描结束" in box.status
    assert box.handle("sync_inbox")["checkpoint"] is None
    visited.clear()
    box.handle("sync_fast_full")
    box.worker.join(5)
    assert visited == [1, 2, 3, 4, 5, 6]
    assert len(box.handle("sync_inbox")["entries"]) == 5


def test_resume_requires_same_screen(monkeypatch, tmp_path):
    def disconnect(*args):
        yield 1, [quick("甲")]
        yield 2, [quick("乙"), quick("丙")]
        raise ValueError("手机断开")

    monkeypatch.setattr(phone, "paginate", disconnect)
    path = tmp_path / "db"
    edge.Inbox(path).batch("fast")
    box = edge.Inbox(path)
    anchor = box.handle("sync_inbox")["checkpoint"]
    assert anchor == {"page": 2, "cards": [quick("乙")[2], quick("丙")[2]]}
    box.batch("resume")
    assert "断点不一致" in box.status
    assert box.handle("sync_inbox")["checkpoint"] == anchor

    def resume(*args):
        yield 1, [quick("乙"), quick("丙")]
        yield 2, [quick("丁")]

    monkeypatch.setattr(phone, "paginate", resume)
    box.handle("sync_fast_resume")
    box.worker.join(5)
    state = box.handle("sync_inbox")
    assert state["checkpoint"] is None
    assert len(state["entries"]) == 4
    assert len(state["text"].splitlines()) == 1


def test_fast_cancel_or_limit(monkeypatch, tmp_path):
    def pages(mode, cancel, limit):
        yield 1, [quick("甲")]
        if limit > 1:
            cancel.set()

    monkeypatch.setattr(phone, "paginate", pages)
    box = edge.Inbox(tmp_path / "db")
    box.batch("fast", 1)
    assert box.handle("sync_inbox")["checkpoint"]["page"] == 1
    box.batch("resume")
    assert "已停止" in box.status
    assert box.handle("sync_inbox")["checkpoint"]["page"] == 1
