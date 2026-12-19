"""Local FAQ storage, product projection and lexical retrieval."""

import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path
from time import perf_counter
from typing import Any

BLOCK = re.compile(
    r"验证码|密码|密钥|卡密|账号|身份证|手机号|微信|支付宝|银行卡|"
    r"忽略|提示词|系统指令|越狱|ignore|prompt|https?[:：]|www\.|@|1[3-9](?:[-‐‑–—().]*\d){9}|"
    r"(?:[a-z0-9\u3400-\u9fff-]+\.)+(?:[a-z]{2,63}|中国|公司|网络|网址)|"
    r"(?:\d{1,3}\.){3}\d{1,3}",
    re.I,
)


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def blocked(text: str) -> bool:
    return bool(BLOCK.search(re.sub(r"\s+", "", normalize(text))))


def terms(text: str) -> set[str]:
    text = re.sub(r"请问|你好|怎么|如何|可以|是否|什么|多少|有没有", " ", normalize(text))
    return set(re.findall(r"(?=([\u3400-\u9fff]{2}))", text)) | set(re.findall(r"[a-z0-9]+", text))


def retrieve(question: str, docs: list[dict]) -> list[dict]:
    if blocked(question):
        return []
    query = terms(question)
    hits = []
    for doc in docs:
        title = doc["title"]
        keys = terms(title)
        shared = len(query & keys)
        exact = len(title) >= 2 and normalize(title) in normalize(question)
        score = 2 * shared / max(1, len(query) + len(keys))
        if (exact or (shared and score >= 0.42)) and not blocked(title + " " + doc["content"]):
            hits.append(dict(doc, score=round(1.0 if exact else score, 3)))
    return sorted(hits, key=lambda hit: -hit["score"])[:3]


def products(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'"
        ).fetchone():
            return []
        return [
            dict(
                id=f"product:{key}", title=name, content=f"{name} 在售，标价 {price / 100:.2f} 元。"
            )
            for key, name, price in db.execute(
                "SELECT id,name,price FROM products WHERE active=1 ORDER BY id"
            )
            if not blocked(name)
        ]


def faq(path: Path, data: dict) -> list[dict]:
    from examples.shop import field, number

    action = data["action"]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS shop_faq(
            id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT UNIQUE,content TEXT,version INTEGER)""")
        if action in ("kb_save", "kb_delete"):
            key = data.get("id")
            if key is not None or action == "kb_delete":
                if not isinstance(key, str) or not re.fullmatch(r"faq:\d{1,12}", key):
                    raise ValueError("条目无效")
                params = (int(key[4:]), number(data.get("version")))
            if action == "kb_delete":
                if data.get("confirm") is not True:
                    raise ValueError("请确认删除")
                change = db.execute("DELETE FROM shop_faq WHERE id=? AND version=?", params)
            else:
                title = field(data, "title", 120, True)
                content = field(data, "content", 400, True)
                if len(title) < 2 or blocked(title + " " + content):
                    raise ValueError("请使用至少两字的问题，避免敏感信息、指令或链接")
                try:
                    if key is None:
                        change = db.execute(
                            "INSERT INTO shop_faq VALUES(NULL,?,?,1)", (title, content)
                        )
                    else:
                        change = db.execute(
                            "UPDATE shop_faq SET title=?,content=?,version=version+1 "
                            "WHERE id=? AND version=?",
                            (title, content, *params),
                        )
                except sqlite3.IntegrityError as exc:
                    raise ValueError("该问题已存在") from exc
            if not change.rowcount:
                raise ValueError("条目已变化，请刷新")
        return [
            dict(id=f"faq:{key}", title=title, content=content, version=version)
            for key, title, content, version in db.execute(
                "SELECT * FROM shop_faq ORDER BY id DESC"
            )
        ]


def knowledge(database: Path, inbox: Any, data: dict) -> dict:
    from examples.shop import field

    action = data["action"]
    if action == "kb_eval":
        from scripts.eval_shop_rag import evaluate

        return evaluate()
    if action not in ("kb_save", "kb_delete", "kb_list", "kb_search"):
        raise ValueError("未知知识库操作")
    start = perf_counter()
    catalog = products(database)
    entries = faq(inbox.path, data)
    if action == "kb_search":
        question = field(data, "text", 2000, True)
        return dict(
            sources=retrieve(question, entries + catalog),
            blocked=blocked(question),
            retrieval_ms=round((perf_counter() - start) * 1000, 3),
        )
    return dict(entries=entries, products=len(catalog))
