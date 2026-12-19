"""Local SQLite snapshots and transactional shop recovery."""

import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4

_NAME = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9]{6}-(manual|safety)-[0-9a-f]{12}\.sqlite")
_TABLES = ("products", "customers", "orders", "events", "files", "sqlite_sequence")


def _safe_file(folder: Path, name: str) -> bool:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return False
    item = folder / name
    return item.is_file() and item.resolve() == item and item.stat().st_nlink == 1


def _list(folder: Path) -> list[dict]:
    return [
        dict(name=item.name, size=item.stat().st_size, safety="-safety-" in item.name)
        for item in sorted(folder.iterdir(), reverse=True)
        if _safe_file(folder, item.name)
    ]


def _schema(db: sqlite3.Connection, alias: str) -> list[tuple]:
    return db.execute(
        f"SELECT type,name,sql FROM {alias}.sqlite_schema ORDER BY type,name"
    ).fetchall()


def _validate(db: sqlite3.Connection, alias: str, expected: list[tuple]) -> int:
    if (
        _schema(db, alias) != expected
        or db.execute(f"PRAGMA {alias}.integrity_check").fetchall() != [("ok",)]
        or db.execute(f"PRAGMA {alias}.foreign_key_check").fetchone()
    ):
        raise ValueError("数据库损坏或结构不兼容")
    rows = db.execute(f"SELECT id,value FROM {alias}.revision").fetchall()
    if len(rows) != 1 or rows[0][0] != 1 or not isinstance(rows[0][1], int) or rows[0][1] < 0:
        raise ValueError("数据库版本记录无效")
    return rows[0][1]


def _save(path: Path, folder: Path, kind: str, expected: list[tuple]) -> str:
    name = f"{datetime.now():%Y%m%d-%H%M%S-%f}-{kind}-{uuid4().hex[:12]}.sqlite"
    temp = folder / (name + ".part")
    temp.touch(mode=0o600, exist_ok=False)
    try:
        # The writer holds BEGIN IMMEDIATE. Back up its committed state via a separate reader.
        with (
            closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source,
            closing(sqlite3.connect(temp)) as target,
        ):
            source.backup(target)
            _validate(target, "main", expected)
        temp.rename(folder / name)
    finally:
        temp.unlink(missing_ok=True)
    return name


def backup_action(path: Path, data: dict) -> dict:
    """List, create or restore snapshots belonging to this shop only."""
    from examples.shop import SCHEMA

    action = data.get("action")
    if action not in ("backup_list", "backup_create", "backup_restore"):
        raise ValueError("未知备份操作")
    try:
        path = path.resolve()
        folder = path.with_name(path.name + ".backups")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.resolve() != folder:
            raise ValueError("备份目录无效")
        with closing(sqlite3.connect(path.as_uri(), uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            revision = db.execute("SELECT value FROM revision WHERE id=1").fetchone()[0]
            if action == "backup_list":
                return dict(revision=revision, backups=_list(folder))

            with closing(sqlite3.connect(":memory:")) as model:
                model.executescript(SCHEMA)
                expected = _schema(model, "main")
            if action == "backup_create":
                name = _save(path, folder, "manual", expected)
                return dict(revision=revision, backups=_list(folder), created=name)

            if data.get("confirm") != "确认恢复":
                raise ValueError("请输入确认恢复")
            if type(data.get("revision")) is not int or data["revision"] != revision:
                raise ValueError("数据已变化，请先刷新备份列表")
            name = data.get("name")
            if not _safe_file(folder, name):
                raise ValueError("备份文件不存在或名称无效")
            db.execute("ATTACH DATABASE ? AS saved", ((folder / name).as_uri() + "?mode=ro",))
            saved = _validate(db, "saved", expected)
            # A restore cannot undo a message the seller has already sent.
            lost = db.execute("""
                SELECT e.orderId FROM main.events e JOIN main.orders o ON o.id=e.orderId
                WHERE e.stage='已交付' AND NOT EXISTS (
                    SELECT 1 FROM saved.events s JOIN saved.orders b ON b.id=s.orderId
                    WHERE s.id=e.id AND s.orderId=e.orderId AND s.stage=e.stage
                      AND s.created=e.created AND s.note IS e.note AND b.reference IS o.reference
                ) LIMIT 1
            """).fetchone()
            if lost:
                raise ValueError(f"恢复会丢失订单 #{lost[0]} 的交付记录，请选择交付后的备份")
            safety = _save(path, folder, "safety", expected)
            for table in reversed(_TABLES):
                db.execute(f"DELETE FROM main.{table}")
            for table in _TABLES:
                db.execute(f"INSERT INTO main.{table} SELECT * FROM saved.{table}")
            revision = max(revision, saved) + 1
            db.execute("UPDATE main.revision SET value=?", (revision,))
            _validate(db, "main", expected)
            return dict(revision=revision, backups=_list(folder), safety=safety)
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise ValueError("备份操作失败，请检查文件完整性、可用空间和数据库占用情况") from exc
