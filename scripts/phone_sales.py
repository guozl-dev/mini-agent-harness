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
        money = "".join(value(c) for c in n[4])
        if not buyer or not title or not re.fullmatch(r"¥\d+(?:\.\d{1,2})?", money):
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
    if "订单编号" not in parts or title not in parts or money not in parts:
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
    initial = cards(screen())
    if previous == initial:
        return initial, []
    records = []
    for index, card in enumerate(initial):
        if cancel and cancel.is_set():
            break
        if index and cards(screen()) != initial:
            raise ValueError("手机列表已变化，请保持页面不动后重新读取")
        if cancel and cancel.is_set():
            break
        adb("shell", "input", "tap", str(card[-2]), str(card[-1]))
        time.sleep(0.6)
        records.append(detail(screen(), card))
        adb("shell", "input", "keyevent", "4")
        time.sleep(0.5)
    return initial, records
