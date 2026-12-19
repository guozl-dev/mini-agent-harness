"""Exercise only temporary synthetic SQLite ledgers."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from examples.shop import dispatch
from examples.shop_backup import backup_action


def _restore(path: Path, name: str, revision: int, confirm: str = "确认恢复") -> dict:
    return backup_action(
        path, dict(action="backup_restore", name=name, revision=revision, confirm=confirm)
    )


def _customer(path: Path, revision: int, name: str) -> dict:
    return dispatch(path, dict(action="save", table="customers", name=name, revision=revision), [])


def test_recovery_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "测试 #1.sqlite"
    assert backup_action(path, dict(action="backup_list"))["backups"] == []
    _customer(path, 0, "甲")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("INSERT INTO products(name) VALUES ('样品')")
        db.execute("INSERT INTO orders(customer,product,stage) VALUES(1,1,'待收款')")
        db.execute("INSERT INTO events(orderId,note) VALUES(1,'创建')")
        db.execute("INSERT INTO files(orderId,name,body) VALUES(1,'附件',x'00FF')")
        db.commit()
        name = backup_action(path, dict(action="backup_create"))["created"]
        db.execute("DELETE FROM files")
    _customer(path, 1, "乙")
    with pytest.raises(ValueError, match="确认"):
        _restore(path, name, 2, "")
    with pytest.raises(ValueError, match="刷新"):
        _restore(path, name, 1)
    result = _restore(path, name, 2)
    assert result["revision"] == 3
    assert [item["name"] for item in result["backups"] if item["safety"]] == [result["safety"]]
    assert dispatch(path, dict(action="download", id=1), [])["body"] == "AP8="
    with pytest.raises(ValueError, match="刷新"):
        _customer(path, 2, "丙")
    assert len(dispatch(path, dict(action="list"), [])["customers"]) == 1
    _restore(path, result["safety"], 3)
    state = dispatch(path, dict(action="list"), [])
    assert len(state["customers"]) == 2
    assert state["files"] == []
    assert state["revision"] == 4


@pytest.mark.parametrize("damage", ["broken", "schema", "foreign_key", "overflow"])
def test_bad_backup_preserves_live_data(tmp_path: Path, damage: str) -> None:
    path = tmp_path / "shop.sqlite"
    name = backup_action(path, dict(action="backup_create"))["created"]
    file = tmp_path / "shop.sqlite.backups" / name
    before = _customer(path, 0, "保留")
    if damage == "broken":
        file.write_bytes(b"invalid")
    else:
        with closing(sqlite3.connect(file)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute(
                {
                    "schema": "DROP TABLE files",
                    "foreign_key": "INSERT INTO files(orderId) VALUES(42)",
                    "overflow": "UPDATE revision SET value=9223372036854775807",
                }[damage]
            )
    with pytest.raises(ValueError):
        _restore(path, name, 1)
    assert dispatch(path, dict(action="list"), []) == before


def test_reject_paths_and_cross_ledger(tmp_path: Path) -> None:
    path = tmp_path / "shop.sqlite"
    name = backup_action(path, dict(action="backup_create"))["created"]
    other = tmp_path / "other.sqlite"
    for invalid in (name, "../shop.sqlite.backups/" + name, str(tmp_path / name), name + ":ads"):
        with pytest.raises(ValueError, match="无效"):
            _restore(other, invalid, 0)
    assert not backup_action(other, dict(action="backup_list"))["backups"]


def test_failed_safety_copy_aborts_restore(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "shop.sqlite"
    name = dispatch(path, {"action": "backup_create"}, [])["created"]
    before = _customer(path, 0, "保留")

    def fail_rename(self: Path, target: Path) -> None:
        raise OSError("simulated full disk")

    monkeypatch.setattr(Path, "rename", fail_rename)
    with pytest.raises(ValueError, match="操作失败"):
        _restore(path, name, 1)
    assert dispatch(path, dict(action="list"), []) == before
    assert [p.name for p in (tmp_path / "shop.sqlite.backups").iterdir()] == [name]


def test_restore_cannot_requeue_already_delivered_order(tmp_path: Path) -> None:
    path = tmp_path / "shop.sqlite"
    _customer(path, 0, "示例")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO products(name) VALUES ('商品')")
        db.execute("INSERT INTO orders(customer,product,stage) VALUES(1,1,'待交付')")
        db.commit()
        name = backup_action(path, dict(action="backup_create"))["created"]
        db.execute("UPDATE orders SET stage='已交付'")
        db.execute("INSERT INTO events(orderId,stage,note) VALUES(1,'已交付','已发')")
    with pytest.raises(ValueError, match="交付记录"):
        _restore(path, name, 1)
    assert dispatch(path, {"action": "list"}, [])["orders"][0]["stage"] == "已交付"
