"""HTTP checks using synthetic archives only."""

import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from zipfile import ZipFile

import pytest

from scripts.serve_bills import make_server


def bill(path: Path, month: str) -> Path:
    detail = (
        "账务流水号,业务流水号,商户订单号,商品名称,发生时间,对方账号,"
        "收入金额（+元）,支出金额（-元）,账户余额（元）,交易渠道,业务类型,备注\n"
        f"secret1,secret2,secret3,,{month}-02,secret4,5.00,0.00,6.00,,交易付款,\n"
        f"a,b,c,,{month}-03,,2.00,0.00,8.00,,交易付款,\n"
        f"d,b,c,,{month}-03,,0.00,-0.10,7.90,,交易分账,服务费\n"
    )
    summary = (
        "类型,收入笔数,收入金额（+元）,支出笔数,支出金额（-元）,总金额（元）\n"
        "合计,2,7.00,1,-0.10,6.90"
    )
    with ZipFile(path, "w") as archive:
        archive.writestr("detail.csv", detail.encode("gb18030"))
        archive.writestr("summary.csv", summary.encode("gb18030"))
    return path


@pytest.fixture
def fetch(tmp_path):
    archives = [bill(tmp_path / "secret.zip", "2025-02"), bill(tmp_path / "a.zip", "2025-01")]
    with make_server(archives, port=0, notes={"2025-01": "春节休息"}) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()

        def request(status, path="/harness/bills", method="GET", marker=True, **headers):
            if marker:
                headers["X-Workbench-Bills"] = "1"
            conn = HTTPConnection(*server.server_address, timeout=3)
            try:
                conn.request(method, path, headers=headers)
                response = conn.getresponse()
                assert response.status == status
                assert response.getheader("Cache-Control") == "no-store"
                assert response.getheader("Access-Control-Allow-Origin") is None
                data = response.read()
                assert b"secret" not in data
                return json.loads(data)
            finally:
                conn.close()

        try:
            yield request
        finally:
            server.shutdown()
            thread.join()


def test_bills(fetch, capsys):
    for headers in [{}, {"Origin": "http://localhost:5175"}, {"Origin": "http://127.0.0.1:5175"}]:
        months = fetch(200, **headers)["months"]
        assert [item["month"] for item in months] == ["2025-01", "2025-02"]
        assert months[0]["operatorNote"] == "春节休息"
        assert "operatorNote" not in months[1]
        assert months[0]["unmatchedPayments"] == [{"date": "2025-01-02", "amountFen": 500}]
        assert months[0]["unmatchedPaymentFen"] == 500
    fetch(403, marker=False)
    fetch(403, Host="localhost:6151")
    fetch(403, Origin="http://example.org")
    fetch(404, path="/harness/bills?secret=1")
    fetch(501, method="POST")
    assert capsys.readouterr() == ("", "")


def test_failure_is_generic(fetch, tmp_path):
    path = tmp_path / "secret.zip"
    bill(path, "2025-01")
    assert fetch(500) == {"error": "bills_unavailable"}
    path.write_bytes(b"secret")
    assert fetch(500) == {"error": "bills_unavailable"}
