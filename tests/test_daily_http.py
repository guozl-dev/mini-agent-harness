"""Exercise the live loopback endpoint without platform or model credentials."""

from threading import Thread

import httpx

from scripts.serve_daily_report import make_server


def test_workbench_http_contract() -> None:
    server = make_server(port=0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    data = {
        "date": "2026-12-18",
        "source": "import",
        "orderCount": 12,
        "nonCancelledFen": 14000,
        "previousOrderCount": 10,
        "previousNonCancelledFen": 12000,
    }
    headers = {"Origin": "http://127.0.0.1:5175", "X-Workbench-Report": "1"}
    path = "/harness/daily-report"
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False
        ) as client:
            assert client.post(path, json=data).status_code == 403
            client.headers.update(headers)
            assert client.post(path, json=data).json()["report"]["mode"] == "rules"
            assert client.post(path, json={**data, "name": "redact"}).status_code == 400
            assert client.post(path, json=data, headers={"Origin": "null"}).status_code == 403
            assert client.post(path, json={"foo": "x" * 4096}).status_code == 413
            assert client.post(path, content=b"bad").status_code == 415
            assert client.post(path + "/other", json=data).status_code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
