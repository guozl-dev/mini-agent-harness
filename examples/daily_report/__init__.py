"""Generate a daily operating summary from aggregate metrics only."""

import json
from datetime import date
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, field_validator, model_validator

from mini_harness.llm.provider import LLMProvider
from mini_harness.llm.types import Message


class DailyMetrics(BaseModel):
    """Validate the exact wire format before any optional model call."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    date: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    source: Literal["workbench", "import"]
    orderCount: NonNegativeInt
    nonCancelledFen: NonNegativeInt
    previousOrderCount: NonNegativeInt | None
    previousNonCancelledFen: NonNegativeInt | None

    @model_validator(mode="after")
    def check_totals(self) -> "DailyMetrics":
        for count, amount in (
            (self.orderCount, self.nonCancelledFen),
            (self.previousOrderCount, self.previousNonCancelledFen),
        ):
            if count == 0 and amount:
                raise ValueError("Positive amount without orders")
        return self

    @field_validator("date")
    @classmethod
    def check_date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value


def _change(current: int, previous: int | None) -> str:
    if previous is None:
        return "缺少前日数据"
    if current == previous:
        return "持平"
    if previous == 0:
        return "前日为零，无法计算增幅"
    with localcontext() as context:
        context.prec = len(str(current)) + len(str(previous)) + 6
        percent = Decimal(abs(current - previous)) * 100 / previous
        amount = "不足0.01%" if percent < Decimal("0.01") else f"{percent:.2f}%"
    return ("增长" if current > previous else "下降") + amount


def generate_report(payload: object, provider: LLMProvider | None = None) -> dict[str, str]:
    """Return a deterministic report with an optional model-generated suggestion."""
    data = DailyMetrics.model_validate(payload)
    orders = _change(data.orderCount, data.previousOrderCount)
    amount = _change(data.nonCancelledFen, data.previousNonCancelledFen)
    yuan, fen = divmod(data.nonCancelledFen, 100)
    summary = (
        f"{data.date} 经营日报\n"
        f"订单量（含所有状态）{data.orderCount} 单，环比{orders}。\n"
        f"非取消订单金额 {yuan}.{fen:02d} 元，环比{amount}。"
    )
    if data.previousOrderCount is None or data.previousNonCancelledFen is None:
        suggestion = "补齐前日汇总数据后再核对变化趋势。"
    elif data.orderCount == 0 or data.nonCancelledFen == 0:
        suggestion = "核对当日各状态订单是否已完整同步。"
    elif (
        data.orderCount < data.previousOrderCount
        or data.nonCancelledFen < data.previousNonCancelledFen
    ):
        suggestion = "按渠道核对两日订单量和非取消订单金额，找出降幅较大的渠道。"
    else:
        suggestion = "核对各渠道的成交表现，关注后续变化。"

    mode = "rules"
    if provider is not None:
        messages = [
            Message(
                role="system",
                content="订单数含所有状态，金额为非取消订单金额（分），不代表实收，不计算客单价。"
                "根据两日经营汇总给出一句中文核查建议，不复述数字，不推测原因。",
            ),
            Message(role="user", content=json.dumps(data.model_dump(exclude={"source", "date"}))),
        ]
        try:
            response = provider.complete(messages)
            advice = response.content.strip()
            if not advice or response.has_tool_calls:
                raise ValueError("Expected plain text advice")
        except Exception:
            mode = "fallback"
        else:
            suggestion, mode = advice, "model"

    return {
        "date": data.date,
        "source": data.source,
        "summary": summary,
        "orderChange": orders,
        "amountChange": amount,
        "suggestion": suggestion,
        "mode": mode,
    }
