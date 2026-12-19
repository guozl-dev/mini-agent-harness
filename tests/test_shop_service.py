from types import SimpleNamespace

import pytest

from scripts import shop_service as service


def test_reply_requires_confirmation_and_deduplicates(tmp_path, monkeypatch):
    box = SimpleNamespace(path=tmp_path / "cache")
    data = dict(action="sync_send", buyer="测试", text="您好", trigger="在吗")
    calls = []

    def transport(*args):
        calls.append(args)
        return 6 if len(calls) == 1 else 0

    monkeypatch.setattr(service, "edge_send", transport)
    with pytest.raises(ValueError):
        service.send(None, box, data)
    assert not calls
    data["confirm"] = True
    assert service.send(None, box, data) == {"waiting": True}
    assert service.send(None, box, data) == {"sent": True}
    with pytest.raises(ValueError):
        service.send(None, box, data)
    assert calls == [("测试", "您好", "", "在吗")] * 2


def test_delivery_revision_and_unknown_result(tmp_path, monkeypatch):
    box = SimpleNamespace(path=tmp_path / "cache")
    order = dict(id=3, buyer="甲", delivery="测试交付", reference="ABC123")
    monkeypatch.setattr(service, "sync_action", lambda *_: dict(queue=[order], revision=8))
    calls = []

    def failure(*args):
        calls.append(args)
        return 5

    monkeypatch.setattr(service, "edge_send", failure)
    data = dict(action="sync_deliver", id=3, buyer="甲", text="测试交付", confirm=True, revision=7)
    with pytest.raises(ValueError):
        service.send(None, box, data)
    data["revision"] = 8
    for _ in range(2):
        with pytest.raises(ValueError):
            service.send(None, box, data)
    assert calls == [("甲", "测试交付", "ABC123", "")]


def test_local_draft(monkeypatch):
    def offline(*args, **kw):
        assert kw["trust_env"] is False
        raise service.httpx.ConnectError("offline")

    monkeypatch.setattr(service.httpx, "Client", offline)
    assert service.reply("咨询")["model"] == "本机备用模板"
    with pytest.raises(ValueError):
        service.reply("  ")
