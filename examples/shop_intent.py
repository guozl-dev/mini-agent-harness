"""Parse local shop requests without accessing shop data."""

import re

_KINDS = {
    "待处理订单": "pending",
    "待处理": "pending",
    "待付款订单": "unpaid",
    "待发货订单": "delivery",
    "待办任务": "tasks",
    "待办": "tasks",
    "任务": "tasks",
    "销售额": "sales",
    "销售统计": "sales",
    "销售": "sales",
    "商品": "products",
    "产品": "products",
    "客户": "customers",
    "订单": "orders",
    "账单": "bills",
}


def parse_intent(text: str) -> dict:
    text = text.strip().rstrip("。？?").strip()
    draft = re.fullmatch(r"创建订单\s+(\S+)\s+(\S+)(?:\s+([0-9]+)(?:\.([0-9]{1,2}))?元?)?", text)
    if draft:
        customer, product, yuan, fraction = draft.groups()
        price = None if yuan is None else int(yuan) * 100 + int((fraction or "").ljust(2, "0"))
        return {"action": "draft", "customer": customer, "product": product, "priceFen": price}

    if "服务费" in text and re.search("未匹配|没有匹配|没匹配|未关联", text):
        m = re.search(r"(1[012]|0?[1-9]|十一|十二|[一二三四五六七八九十])月", text)
        period = ""
        if m:
            word = m[1]
            month = (
                int(word)
                if word.isdigit()
                else (
                    [
                        "一",
                        "二",
                        "三",
                        "四",
                        "五",
                        "六",
                        "七",
                        "八",
                        "九",
                        "十",
                        "十一",
                        "十二",
                    ].index(word)
                    + 1
                )
            )
            period = f"-{month:02d}-"
        return {"action": "query", "kind": "fees", "keyword": period}
    if re.search("还没交付|还没有交付|未交付|待交付的脚本", text):
        return {"action": "query", "kind": "unfinished", "keyword": ""}
    query = re.sub(r"^(?:请)?(?:帮我)?(?:查询|查看|查找|搜索|列出|显示|看看|查)\s*", "", text)
    for name, kind in _KINDS.items():
        if query.startswith(name):
            keyword = query[len(name) :].lstrip(" ：:\t")
            return {"action": "query", "kind": kind, "keyword": keyword}
    raise ValueError("不支持的请求，请查询店铺数据或使用“创建订单 客户名 商品名 [金额元]”。")
