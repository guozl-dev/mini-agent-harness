"""Verify local-only ranking using synthetic counters and an in-memory provider."""

import json

import httpx
import pytest

from examples.shop_advice import advice


@pytest.mark.parametrize("choice", ["deliver", "invalid", "timeout"])
def test_only_approved_actions_and_aggregate_inputs(monkeypatch, choice):
    state = {
        "orders": [{"stage": "待交付", "buyer": "private-name"}],
        "products": [{"active": 1, "delivery": "private-code"}],
        "receipts": [{"feeFen": 10, "token": "private-id"}],
    }

    def post(client, url, **kwargs):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert not client.trust_env and not client.follow_redirects
        assert "private" not in json.dumps(kwargs)
        if choice == "timeout":
            raise httpx.ReadTimeout("unavailable")
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "message": {"content": json.dumps({"priority": [choice]})},
                "done": True,
                "prompt_eval_count": 50,
                "eval_count": 10,
            },
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    output = advice(state, "下一步")
    assert output["mode"] == ("local" if choice == "deliver" else "fallback")
    assert "待交付 1" in output["facts"]
    assert "invalid" not in output["answer"]
    if choice == "deliver":
        assert output["inputTokens"] == 50
        assert "交付" in output["answer"]
