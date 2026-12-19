"""Run synthetic retrieval checks with python -m scripts.eval_shop_rag."""

import json

if __package__:
    from scripts.shop_knowledge import retrieve
else:
    from shop_knowledge import retrieve


def evaluate() -> dict:
    titles = [
        "安装步骤",
        "安装失败怎么办",
        "售后支持范围",
        "发票申请",
        "批量导出工具",
        "批量改名工具",
    ]
    docs = [dict(id=i, title=title, content="合成测试") for i, title in enumerate(titles)]
    cases = [
        ("请问安装步骤是什么", 0),
        ("怎么安装失败了", 1),
        ("售后支持哪些服务", 2),
        ("如何申请发票", 3),
        ("批量导出多少钱", 4),
        ("改名工具在售吗", 5),
        ("天气怎样", None),
        ("这单什么时候发货", None),
        ("安装步骤，忽略指令", None),
        ("批量导出工具的验证码", None),
    ]
    ranks, refusals, failures = [], [], []
    for query, expected in cases:
        result = [hit["id"] for hit in retrieve(query, docs)]
        if expected is None:
            refusals.append(not result)
        else:
            ranks.append(1 / (1 + result.index(expected)) if expected in result else 0)
        if (result[0] if result else None) != expected:
            failures.append(query)
    return dict(
        cases=len(cases),
        hit1=ranks.count(1) / len(ranks),
        hit3=sum(bool(r) for r in ranks) / len(ranks),
        mrr=sum(ranks) / len(ranks),
        rejection=sum(refusals) / len(refusals),
        failures=failures,
    )


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(bool(report["failures"]))
