"""Navigate only validated product thumbnails in the Android seller list."""

import re
import subprocess
import time
from xml.etree import ElementTree

PKG = "com.taobao.idlefish"


def adb(*args):
    try:
        return subprocess.check_output(
            ["adb", "-d", *args],
            timeout=14,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("请连接一台已授权安卓手机，打开闲鱼「我卖出的」") from exc


def screen():
    raw = adb("exec-out", "uiautomator", "dump", "/dev/tty")
    xml, end, _ = raw.partition(b"</hierarchy>")
    if not end or len(xml) > 5000000 or b"<!DOCTYPE" in xml:
        raise ValueError("未读到手机页面")
    try:
        root = ElementTree.fromstring(xml + end)
    except ElementTree.ParseError as exc:
        raise ValueError("手机页面切换中，请稍后重试") from exc
    if not len(root) or root[0].get("package") != PKG:
        raise ValueError("请将手机前台切换至闲鱼")
    nodes = [n for n in root.iter("node") if n.get("package") == PKG]
    if any(value(n) in ("安全验证", "请先登录", "滑块验证") for n in nodes):
        raise ValueError("请在手机完成验证")
    return nodes


def value(n):
    v = (n.get("text") or n.get("content-desc") or "").replace("\u200b", "").strip()
    a, sep, b = v.partition(", ")
    return a if sep and a == b else v


def cards(nodes):
    if not any(
        "卖出的宝贝" in value(n) and n.get("class") == "android.widget.EditText" for n in nodes
    ):
        raise ValueError("请打开手机闲鱼「我卖出的」列表")
    found = []
    for n in nodes:
        if (
            len(n) < 6
            or not value(n).startswith("订单")
            or not any("联系买家" in value(c) for c in n)
        ):
            continue
        if n[2].get("class") != "android.widget.ImageView" or value(n[2]):
            continue
        buyer, state, title = map(value, (n[0], n[1], n[3]))
        # Multi-quantity orders insert an extra description before the amount.
        prices = ["".join(value(c) for c in group) for group in list(n)[4:7] if len(group)]
        prices = [p for p in prices if re.fullmatch(r"¥\d+(?:\.\d{1,2})?", p)]
        if len(prices) != 1:
            continue
        money = prices[0]
        if not buyer or not title:
            continue
        x, y, r, b = map(int, re.findall(r"-?\d+", n[2].get("bounds", "")))
        if min(x, y) < 0 or r - x < 60 or b - y < 60:
            continue
        found.append((buyer, title, money, state, (x + r) // 2, (y + b) // 2))
    if not found:
        raise ValueError("没有完整可读的卖家订单卡片，请调整滚动位置")
    return found


def detail(nodes, card):
    buyer, title, money, state, *_ = card
    candidates = [value(n).splitlines() for n in nodes if "订单编号" in value(n)]
    if len(candidates) != 1:
        raise ValueError("未识别订单详情，已停止，请手动返回列表")
    parts = candidates[0]
    shortened = parts[0].removesuffix("...").rstrip("…") if parts else ""
    same_title = title in parts or (len(shortened) >= 12 and shortened in title)
    if "订单编号" not in parts or not same_title or money not in parts:
        raise ValueError("详情与卡片不符，已停止，请手动返回列表")
    number = parts[parts.index("订单编号") + 1 :][:1]
    if not number or not re.fullmatch(r"\d{10,32}", number[0]):
        raise ValueError("订单编号不完整，已停止")
    status = {"交易成功": "已付款", "待付款": "待付款", "待发货": "已付款", "已取消": "已取消"}.get(
        state, ""
    )
    if any("退款" in value(n) for n in nodes):
        status = ""
    return "订单", number[0], [number[0], buyer, title, money[1:], status]


def read_phone(cancel=None, previous=None):
    nodes = screen()
    if cancel is not None and any(value(n) == "消息" for n in nodes[:21]):
        return None, list(chat_rows(viewport(nodes, True)))
    initial = cards(nodes)
    if previous == initial:
        return initial, []
    if cancel is not None:
        return initial, [summary(card) for card in initial]
    records = []
    for index, card in enumerate(initial):
        if cancel and cancel.is_set():
            break
        if index and cards(screen()) != initial:
            raise ValueError("手机列表已变化，请保持页面不动后重新读取")
        if cancel and cancel.is_set():
            break
        records.append(open_detail(card))
    return initial, records


def bounds(n):
    points = [int(v) for v in re.findall(r"-?\d+", n.get("bounds", ""))]
    if len(points) != 4 or min(points) < 0:
        raise ValueError("手机控件位置不完整，已停止")
    return points


def viewport(nodes, chats):
    if chats:
        if not any(value(n) == "消息" for n in nodes[:21]) or not any(
            value(n) == "我的" and n.get("resource-id", "").endswith("tab_title") for n in nodes
        ):
            raise ValueError("请打开闲鱼底部「消息」会话列表")
    else:
        cards(nodes)
    views = [
        n
        for n in nodes
        if n.get("class") == "android.widget.ScrollView" and n.get("scrollable") == "true"
    ]
    if len(views) != 1:
        raise ValueError("没有唯一可滚动的闲鱼列表")
    return views[0]


def chat_rows(view):
    import json

    for item in view:
        stamp = value(item)
        if not re.fullmatch(
            r"(?:\d{1,4}[-/:月日]\d{1,2}(?:[-/]\d{1,2})?|昨天|前天|刚刚|星期[一二三四五六日]|\d+分钟前|\d+小时前)",
            stamp,
        ):
            continue
        # Nickname and preview are vertically aligned. Ignore avatar badges.
        parts = [
            (bounds(k), value(k))
            for k in item
            if k.get("class") == "android.view.View" and value(k)
        ]
        pairs = [
            (a, b) for (p, a) in parts for (q, b) in parts if abs(p[0] - q[0]) <= 3 and p[3] <= q[1]
        ]
        if len(pairs) != 1:
            continue
        name, body = pairs[0]
        if name in {
            "通知消息",
            "互动消息",
            "系统消息",
            "闲鱼小助手",
            "闲鱼客服",
            "闲鱼管家",
            "服务通知",
            "交易消息",
            "闲鱼官方",
            "闲鱼小法庭",
        }:
            continue
        fields = [name, body, stamp]
        yield "消息", json.dumps(fields), fields


def page_key(view):
    return tuple((c.get("bounds"), tuple(value(n) for n in c.iter())) for c in view)


def summary(card):
    import json

    buyer, title, price, state = card[:4]
    fields = [buyer, title, price[1:], state]
    return "速览", json.dumps(fields), fields


def lookup(fields):
    matches = [c for c in cards(screen()) if summary(c)[2] == fields]
    if len(matches) != 1:
        raise ValueError("请将目标订单滚动到手机当前屏，且只显示一条完全匹配的记录")
    return open_detail(matches[0])


def paginate(chats, cancel, pages=5):
    fast = chats == "fast"
    chats = chats is True
    if cancel.is_set():
        return
    nodes = screen()
    seen = set()
    for index in range(pages):
        if cancel.is_set():
            return
        view = viewport(nodes, chats)
        key = page_key(view)
        if key in seen:
            return
        seen.add(key)
        if fast:
            yield index + 1, [summary(c) for c in cards(nodes)]
        elif chats:
            yield index + 1, list(chat_rows(view))
        else:
            initial = cards(nodes)
            for pos, card in enumerate(initial):
                if cancel.is_set():
                    return
                if pos:
                    nodes = screen()
                if cards(nodes) != initial:
                    raise ValueError("列表已变化，请重新开始")
                if cancel.is_set():
                    return
                yield index + 1, [open_detail(card)]
        if index + 1 == pages or cancel.is_set():
            return
        if not chats and not fast:
            nodes = screen()
            view = viewport(nodes, False)
            if cards(nodes) != initial:
                raise ValueError("列表发生变化，已停止翻页")
        x, y, r, b = bounds(view)
        if b - y < 400 and fast:
            raise ValueError("可滚动区域过小，已暂停")
        if b - y < 400 or cancel.is_set():
            return
        mid = str((x + r) // 2)
        adb(
            "shell",
            "input",
            "swipe",
            mid,
            str(int(y + 0.8 * (b - y))),
            mid,
            str(int(y + 0.27 * (b - y))),
            "740",
        )
        time.sleep(0.7)
        if cancel.is_set():
            return
        nodes = screen()


def open_detail(card):
    adb("shell", "input", "tap", str(card[-2]), str(card[-1]))
    time.sleep(0.6)
    record = detail(screen(), card)
    adb("shell", "input", "keyevent", "4")
    time.sleep(0.5)
    return record
