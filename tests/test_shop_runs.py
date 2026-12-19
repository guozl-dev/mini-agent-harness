import time

from scripts.shop_runs import RunLog


def test_local_runs_privacy(tmp_path):
    log = RunLog(tmp_path / "shop.sqlite")
    assert log.read() == {"runs": []}
    for i in range(201):
        log.write(
            "sync_reply",
            time.perf_counter(),
            dict(
                tool="private",
                text="private",
                sources=["private"],
                retrieval_ms=1.25,
                input_tokens=i,
                fallback=i == 200,
            ),
            200,
        )
    rows = log.read()["runs"]
    assert len(rows) == 200
    assert "private" not in str(rows)
    assert rows[0]["input"] == 200 and rows[0]["hits"] == 1
    assert rows[0]["status"] == "fallback" and rows[0]["retrieval"] == 1.25
    log.write("kb_search", time.perf_counter(), {"error": "private"}, 400)
    assert log.read()["runs"][0]["status"] == "error"
