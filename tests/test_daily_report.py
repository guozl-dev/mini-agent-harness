"""Offline checks for daily reporting."""

import json
import subprocess
import sys
from unittest.mock import Mock

import pytest

from examples.daily_report import generate_report
from mini_harness.llm.provider import FakeProvider

DATA = {
    "date": "2024-02-29",
    "source": "import",
    "orderCount": 3,
    "nonCancelledFen": 1,
    "previousOrderCount": 2,
    "previousNonCancelledFen": 3,
}


def test_report() -> None:
    result = generate_report(DATA)
    assert result == generate_report(DATA)
    assert result["orderChange"] == "增长50.00%"
    assert result["amountChange"] == "下降66.67%"
    assert "非取消订单金额 0.01 元" in result["summary"]
    assert "含所有状态" in result["summary"]
    assert result["mode"] == "rules"


def test_missing_and_zero() -> None:
    result = generate_report(DATA | {"previousOrderCount": None, "previousNonCancelledFen": 0})
    assert "缺少" in result["orderChange"]
    assert "无法计算" in result["amountChange"]
    result = generate_report(
        DATA
        | {
            "orderCount": 0,
            "previousOrderCount": 0,
            "nonCancelledFen": 0,
            "previousNonCancelledFen": 0,
        }
    )
    assert result["orderChange"] == "持平"
    assert result["amountChange"] == "持平"
    result = generate_report(DATA | {"orderCount": 0, "nonCancelledFen": 0})
    assert result["amountChange"] == "下降100.00%"


@pytest.mark.parametrize(
    "patch",
    [
        {"date": "2025-02-29"},
        {"date": "20240229"},
        {"source": "other"},
        {"orderCount": True},
        {"orderCount": 0},
        {"previousOrderCount": 0},
        {"nonCancelledFen": 1.0},
        {"previousOrderCount": -1},
        {"previousNonCancelledFen": "1"},
        {"phone": "private"},
    ],
)
def test_invalid(patch: dict[str, object]) -> None:
    provider = FakeProvider(["ignored"])
    with pytest.raises(ValueError):
        generate_report(DATA | patch, provider)
    assert not provider.calls


def test_required() -> None:
    with pytest.raises(ValueError):
        generate_report({key: value for key, value in DATA.items() if key != "previousOrderCount"})


def test_model() -> None:
    provider = FakeProvider(["核对渠道明细。"])
    report = generate_report(DATA, provider)
    assert report["summary"] == generate_report(DATA)["summary"]
    assert report["mode"] == "model"
    assert report["suggestion"] == "核对渠道明细。"
    assert json.loads(provider.calls[0][1].content) == {
        key: value for key, value in DATA.items() if key not in {"date", "source"}
    }


def test_model_failure() -> None:
    broken = Mock()
    broken.complete.side_effect = TimeoutError("secret")
    for provider in [broken, FakeProvider([" "])]:
        assert generate_report(DATA, provider) == generate_report(DATA) | {"mode": "fallback"}


def test_cli() -> None:
    output = subprocess.check_output(
        [sys.executable, "-m", "examples.daily_report"], input=json.dumps(DATA).encode()
    )
    assert json.loads(output) == generate_report(DATA)
