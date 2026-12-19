"""Exercise offline import and confirmation using synthetic ledger entries."""

from pathlib import Path

import pytest

from examples.shop import dispatch
from examples.shop_sync import sync_action

HEADER = "平台单号,买家,商品,金额元,状态\n"
ROW = '001,"甲,乙",样品,1.05,已付款'


@pytest.fixture()
def ledger(tmp_path: Path) -> Path:
    path = tmp_path / "test.sqlite"
    for revision, kind in enumerate(("虚拟商品", "定制服务")):
        dispatch(
            path,
            dict(
                action="save",
                table="products",
                revision=revision,
                name=["样品", "服务"][revision],
                kind=kind,
                price=105,
                active=True,
                delivery="测试内容",
            ),
            [],
        )
    return path


def run(path: Path, rows: str, action: str = "sync_import", revision: int = 2) -> dict:
    return sync_action(path, dict(action=action, text=HEADER + rows, revision=revision))


def test_preview_and_retry(ledger: Path) -> None:
    rows = ROW + "\n002,丙,服务,5,已付款"
    assert run(ledger, rows, "sync_preview")["summary"]["created"] == 2
    assert not dispatch(ledger, {"action": "list"}, [])["customers"]
    result = run(ledger, rows)
    assert result["queue"] == [
        dict(id=1, reference="001", title="样品", buyer="甲,乙", delivery="测试内容")
    ]
    assert run(ledger, rows, revision=3)["revision"] == 3
    state = dispatch(ledger, {"action": "list"}, [])
    assert state["orders"][1]["price"] == 105
    assert state["orders"][0]["next"] == ["开发中"]
    with pytest.raises(ValueError, match="刷新"):
        run(ledger, rows)


@pytest.mark.parametrize(
    "bad", [ROW, "002,丙,未知,1,已付款", "002,丙,样品,1.011,待付款", "003,丁,样品,2,退款"]
)
def test_atomic(ledger: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="第 3 行"):
        run(ledger, ROW + "\n" + bad)
    assert not dispatch(ledger, {"action": "list"}, [])["orders"]


def test_update_and_confirm(ledger: Path) -> None:
    assert not run(ledger, ROW.replace("已付款", "待付款"))["queue"]
    assert run(ledger, ROW, revision=3)["summary"]["paid"] == 1
    for conflict in (ROW.replace("1.05", "2"), ROW.replace("已付款", "已取消")):
        with pytest.raises(ValueError):
            run(ledger, conflict, revision=4)
    args = dict(action="sync_confirm", id=1, revision=4, sent=True, proof="测试记录")
    for invalid in (dict(sent=False), dict(proof=" ")):
        with pytest.raises(ValueError):
            sync_action(ledger, args | invalid)
    assert not sync_action(ledger, args)["queue"]
    assert not run(ledger, ROW, revision=5)["queue"]
    assert "测试记录" in dispatch(ledger, {"action": "list"}, [])["events"][0]["note"]
    with pytest.raises(ValueError):
        sync_action(ledger, args | dict(revision=5))


def test_dispatch_tsv_cancellation(ledger: Path) -> None:
    text = (HEADER + "007,买家,样品,1,待付款").replace(",", "\t")
    data = dict(action="sync_import", text=text, revision=2)
    assert dispatch(ledger, data, [])["summary"]["created"] == 1
    data.update(text=text.replace("待付款", "已取消"), revision=3)
    assert dispatch(ledger, data, [])["summary"]["cancelled"] == 1
    assert dispatch(ledger, {"action": "sync_list"}, []) == dict(queue=[], revision=4, summary=None)
    assert dispatch(ledger, {"action": "list"}, [])["orders"][0]["stage"] == "已取消"


def test_local_feed_waits_for_stable_input_and_never_replays(ledger, tmp_path, monkeypatch):
    from examples.shop_feed import LocalFeed

    tick = iter(range(100, 200, 3))
    monkeypatch.setattr("examples.shop_feed.time.monotonic", lambda: next(tick))
    source = tmp_path / "feed.csv"
    feed = LocalFeed(source, ledger)
    source.write_text(HEADER + ROW, encoding="utf-8")
    feed.poll()
    assert not dispatch(ledger, {"action": "list"}, [])["orders"]
    feed.poll()
    feed.poll()
    state = dispatch(ledger, {"action": "list"}, [])
    assert len(state["orders"]) == 1 and state["revision"] == 3
    source.write_text("invalid", encoding="utf-8")
    feed.poll()
    feed.poll()
    assert "未导入" in feed.status
    assert dispatch(ledger, {"action": "list"}, []) == state


def test_feed_matches_after_ledger_becomes_readable(ledger, tmp_path):
    from examples.shop_feed import LocalFeed

    source = tmp_path / "incoming.csv"
    source.write_text(HEADER + ROW, encoding="utf-8")

    def unavailable():
        raise ValueError("unreadable")

    feed = LocalFeed(source, ledger, unavailable)
    feed.poll()
    feed.last_check = 0
    feed.poll()
    assert not dispatch(ledger, {"action": "list"}, [])["orders"]
    bills = [dict(reference="001", token="demo", feeFen=1, amountFen=105)]
    feed.load_receipts = lambda: bills
    for _ in range(2):
        feed.last_check = 0
        feed.poll()
    assert dispatch(ledger, {"action": "list"}, bills)["matching"]["linked"] == 1
