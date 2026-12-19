"""Read one seller order as an unsaved local draft."""

import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from examples.shop_sync import HEADER

LABEL = re.compile(
    r"^(订单编号|订单号|交易单号|买家昵称|买家|商品名称|商品标题|宝贝名称|实付款|实付金额|"
    r"买家实付|订单金额|订单状态|交易状态)(?:\s*[:：]\s*|\s+|$)(.*)$"
)


def draft(lines: list[str]) -> dict:
    tokens = [s.strip() for line in lines for s in line.splitlines() if s.strip()]
    if any(re.search("安全验证|滑块验证|请先登录|扫码登录|访问受限", s) for s in tokens):
        raise ValueError("请在 Edge 中自行完成登录或验证后重试")
    values: dict[str, list[str]] = {}
    for i, token in enumerate(tokens):
        if not (match := LABEL.fullmatch(token)):
            continue
        label, value = match.groups()
        if not value and i + 1 < len(tokens) and not LABEL.fullmatch(tokens[i + 1]):
            value = tokens[i + 1]
        values.setdefault(label, []).append(value.strip())

    def single(*labels):
        items = [v for key in labels for v in values.get(key, [])]
        return items[0] if len(items) == 1 else ""

    number = single("订单编号", "订单号", "交易单号")
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,100}", number):
        raise ValueError("请只显示一笔闲鱼卖家订单详情，并让完整订单号出现在窗口中")
    buyer = single("买家昵称", "买家")
    product = single("商品名称", "商品标题", "宝贝名称")
    amount = single("实付款", "实付金额", "买家实付", "订单金额")
    money = re.fullmatch(r"[¥￥]?\s*([0-9]{1,10}(?:\.[0-9]{1,2})?)\s*元?", amount)
    state = single("订单状态", "交易状态")
    if state not in {"已付款", "待付款", "已取消"} or any("退款" in t for t in tokens):
        state = ""
    out = io.StringIO()
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerow([number, buyer, product, money[1] if money else "", state])
    return {"count": 1, "text": out.getvalue()}


def read_edge() -> dict:
    if sys.platform != "win32":
        raise ValueError("请在 Windows 本机使用 Edge 读取订单")
    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(Path(__file__).with_name("read_goofish.ps1")),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode == 2:
            raise ValueError("请在单独的 Edge 窗口显示一个闲鱼官网订单页，避免最小化")
        result.check_returncode()
        lines = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise ValueError("读取失败，请检查 Windows PowerShell 和 Edge 页面后重试") from exc
    return draft(lines)
