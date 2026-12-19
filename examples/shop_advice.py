"""On-device advice. No proxy, configurable URL, remote fallback or tool execution."""

import json
from collections import Counter
from time import perf_counter
from typing import Any

import httpx

MODEL = "qwen2.5:3b"


def advice(state: dict, question: str) -> dict[str, Any]:
    """Give the local model aggregate counts only, never shop records or file contents."""
    counts = Counter(o["stage"] for o in state["orders"])
    missing = sum(row.get("feeFen") is None for row in state["receipts"])
    summary = {
        "各状态订单数": dict(counts),
        "在售商品数": sum(p["active"] for p in state["products"]),
        "账单收款笔数": len(state["receipts"]),
        "未匹配服务费笔数": missing,
    }
    facts = " · ".join(f"{key} {value}" for key, value in counts.items()) or "本地无订单"
    facts += f" · 收款 {len(state['receipts'])} 笔 · 缺少服务费匹配 {missing} 笔"
    choices = {}
    if counts["售后中"]:
        choices["support"] = "先查看售后记录，确认复现条件和下一次回复时间。"
    if counts["待交付"] or counts["已收款"]:
        choices["deliver"] = "检查已收款订单的商品类型和承诺时间，核对内容后再交付。"
    if counts["开发中"] or counts["测试中"]:
        choices["test"] = "查看定制任务的到期日，为待测试版本保存回归结果。"
    if counts["待收款"]:
        choices["payment"] = "逐笔比对收款时间和金额；未确认到账前不交付。"
    if counts["已交付"]:
        choices["accept"] = "核对已交付订单的实际验收反馈，未获确认时保留当前状态。"
    if missing:
        choices["fees"] = "检查未匹配服务费的收款，先排查免收与跨月扣费，不直接认定为少收款。"
    choices["review"] = "核对商品与交付模板，检查本机业务库的最近备份。"
    messages = [
        {
            "role": "system",
            "content": "根据问题选择最有帮助的建议，按优先级返回一到三个候选编号。只返回 JSON。",
        },
        {
            "role": "user",
            "content": json.dumps(
                {"问题": question, "统计": summary, "备选": choices}, ensure_ascii=False
            ),
        },
    ]
    schema = {
        "type": "object",
        "required": ["priority"],
        "properties": {
            "priority": {
                "type": "array",
                "minItems": 1,
                "maxItems": 3,
                "items": {"type": "string", "enum": list(choices)},
            }
        },
    }
    start = perf_counter()
    result = {
        "facts": facts,
        "tool": "shop_summary",
        "model": MODEL,
        "mode": "fallback",
        "answer": "本机模型不可用，已保留统计。请检查 Ollama 和本地 qwen2.5:3b 模型。",
    }
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=45) as client:
            response = client.post(
                "http://127.0.0.1:11434/api/chat",
                json={
                    "model": MODEL,
                    "stream": False,
                    "format": schema,
                    "messages": messages,
                    "options": {"temperature": 0, "num_predict": 240, "num_ctx": 2048},
                },
            )
            response.raise_for_status()
            body = response.json()
            ids = json.loads(body["message"]["content"])["priority"]
            if (
                body.get("done") is True
                and isinstance(ids, list)
                and 1 <= len(ids) <= 3
                and all(key in choices for key in ids)
            ):
                answer = "\n".join(
                    f"{i}. {choices[k]}" for i, k in enumerate(dict.fromkeys(ids), 1)
                )
                result.update(
                    mode="local",
                    answer=answer[:1800],
                    inputTokens=body.get("prompt_eval_count"),
                    outputTokens=body.get("eval_count"),
                )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {**result, "durationMs": round((perf_counter() - start) * 1000)}
