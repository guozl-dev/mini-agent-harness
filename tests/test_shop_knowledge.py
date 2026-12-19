"""Synthetic local shop RAG tests."""

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from examples.shop import SCHEMA
from scripts import shop_service as service
from scripts.eval_shop_rag import evaluate


@pytest.fixture
def shop(tmp_path: Path) -> tuple:
    database = tmp_path / "shop.db"
    with closing(sqlite3.connect(database)) as db, db:
        db.executescript(SCHEMA)
        db.executemany(
            "INSERT INTO products(name,price,active,note,delivery) "
            "VALUES(?,1234,?,'内部备注','交付凭据')",
            [("导出工具", 1), ("图像工具", 0)],
        )
    return database, SimpleNamespace(path=tmp_path / "cache")


def test_crud_and_retrieval(shop: tuple) -> None:
    save = dict(action="kb_save", title="发票申请", content="请说明开票类型")
    first = service.knowledge(*shop, save)["entries"][0]
    with pytest.raises(ValueError):
        service.knowledge(*shop, save)
    updated = service.knowledge(*shop, {**save, **first, "content": "请先联系人工"})["entries"][0]
    assert updated["version"] == 2
    with pytest.raises(ValueError):
        service.knowledge(*shop, dict(action="kb_delete", **first, confirm=True))
    with pytest.raises(ValueError):
        service.knowledge(*shop, dict(action="kb_delete", **updated))
    assert (
        service.knowledge(*shop, dict(action="kb_search", text="如何申请发票"))["sources"][0][
            "content"
        ]
        == "请先联系人工"
    )
    assert not service.knowledge(*shop, dict(action="kb_delete", **updated, confirm=True))[
        "entries"
    ]


def test_safe_sources(shop: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(**kwargs: object) -> None:
        pytest.fail("No model call expected")

    monkeypatch.setattr(service.httpx, "Client", unexpected)
    for q in ("天气", "导出工具的验证码", "图像工具多少钱"):
        answer = service.reply(q, *shop)
        assert answer["fallback"] and not answer["sources"]
    assert evaluate()["failures"] == []


def test_grounded_answer(shop: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    responses = iter(["导出工具 在售，标价 12.34 元。", "免费送你", "转人工"])

    class Local:
        def __init__(self, **kwargs: object) -> None:
            assert kwargs["trust_env"] is kwargs["follow_redirects"] is False

        def __enter__(self) -> "Local":
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def post(self, url: str, json: dict) -> "Local":
            assert url == "http://127.0.0.1:11434/api/chat"
            assert all(secret not in str(json) for secret in ("内部备注", "交付凭据", "图像工具"))
            return self

        def raise_for_status(self) -> "Local":
            return self

        def json(self) -> dict:
            return dict(
                done=True, message=dict(content=next(responses)), prompt_eval_count=11, eval_count=3
            )

    monkeypatch.setattr(service.httpx, "Client", Local)
    answer = service.reply("导出工具多少钱", *shop)
    assert answer["citation"] == "product:1" and not answer["fallback"]
    assert answer["input_tokens"] == 11 and answer["output_tokens"] == 3
    assert answer["latency_ms"] >= answer["retrieval_ms"]
    for _ in range(2):
        assert service.reply("导出工具多少钱", *shop)["fallback"]

    def offline(**kwargs: object) -> None:
        raise service.httpx.ConnectError("offline")

    monkeypatch.setattr(service.httpx, "Client", offline)
    assert service.reply("导出工具多少钱", *shop)["fallback"]


@pytest.mark.parametrize(
    "private",
    [
        "a@example.org",
        "138-0000-0000",
        "demo.cn/test",
        "店铺.中国",
        "www．test．com",
        "138 0000 0000",
    ],
)
def test_exclude_contacts(shop: tuple, private: str) -> None:
    with pytest.raises(ValueError):
        service.knowledge(*shop, dict(action="kb_save", title="售后咨询", content=private))
    with closing(sqlite3.connect(shop[0])) as db, db:
        db.execute(
            "INSERT INTO products(name,price,active) VALUES(?,100,1)", ("售后咨询" + private,)
        )
    with closing(sqlite3.connect(shop[1].path)) as db, db:
        db.execute("INSERT INTO shop_faq VALUES(NULL,'售后咨询',?,1)", (private,))
    result = service.knowledge(*shop, dict(action="kb_search", text="售后咨询"))
    assert not result["sources"] and result["retrieval_ms"] >= 0
    assert service.knowledge(*shop, dict(action="kb_search", text=private))["blocked"]
