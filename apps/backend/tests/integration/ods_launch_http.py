"""Real authentication, multipart wire lengths and independent ODS readback for 5B."""

import hashlib
import os
import secrets
import time
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import httpx
import pytest
from ods_launch import LIMIT

from tests.integration.test_local_first_admin import login

SAMPLE = "2c8500120d6ce735560434c492e1bb3ba211f32adc7f008b5cc3b29e9c758b0d"
# The local installer fixture deliberately removes PR_* from its child environment.
SAMPLE_PATH = os.environ.get("PR_TEST_ODS_SAMPLE")
BATCHES = "ods/import-batches"
BOUNDARY = "pr-ods-boundary-5b"
HEADER = (
    f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="institution_id"\r\n\r\n1\r\n'
    f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="files"; filename="sample.xlsx"\r\n'
    "Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n"
).encode()
FOOTER = f"\r\n--{BOUNDARY}--\r\n".encode()
INSTITUTION = (
    "INSERT INTO medical_institution (id,institution_code,institution_name,institution_type,status)"
    " VALUES (1,'MI000001','ODS Demo 5B',1,1)"
)


def sample():
    assert SAMPLE_PATH
    path = Path(SAMPLE_PATH)
    assert path.is_absolute() and hashlib.sha256(path.read_bytes()).hexdigest() == SAMPLE
    return path


def padded(path, length):
    # Add a stored ZIP member, leaving the XML, sheet coordinates and cell values untouched.
    def build(size):
        path.write_bytes(sample().read_bytes())
        with ZipFile(path, "a", compression=ZIP_STORED) as archive:
            with archive.open("probe.bin", "w") as stream:
                block = bytes(1024**2)
                while size:
                    n = stream.write(block[:size])
                    size -= n

    build(0)
    padding = length - len(HEADER) - len(FOOTER) - path.stat().st_size
    assert padding > 0
    build(padding)
    assert wire_size(path) == length
    return path


def wire_size(path):
    return len(HEADER) + path.stat().st_size + len(FOOTER)


def upload(client, path):
    def body():
        yield HEADER
        with path.open("rb") as handle:
            while chunk := handle.read(1024**2):
                yield chunk
        yield FOOTER

    return client.post(
        BATCHES,
        content=body(),
        timeout=120,
        headers={
            "Idempotency-Key": secrets.token_hex(16),
            "Content-Type": f"multipart/form-data; boundary={BOUNDARY}",
            "Content-Length": str(wire_size(path)),
        },
    )


def wait_for(read, expected, seconds=90):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if read() == expected:
            return
        time.sleep(1)
    pytest.fail(f"expected state did not arrive within {seconds}s")


def client_for(url, origin):
    return httpx.Client(
        base_url=url + "/api/v1/", trust_env=False, timeout=15, headers={"Origin": origin}
    )


def health(client):
    for route, field, value in (("live", "status", "ok"), ("ready", "database", "ok")):
        res = client.get("health/" + route)
        assert res.status_code == 200 and res.json()["data"][field] == value


def sign_in(client, password):
    health(client)
    assert client.get("sessions/current").status_code == 401
    login(client, password)
    assert client.get("sessions/current").status_code == 200
    assert client.get("ods/summary").status_code == 200


def accepted(response):
    assert response.status_code == 202
    (item,) = response.json()["data"]["files"]
    assert item["result"] == "ACCEPTED"
    assert all(item[k].isascii() and item[k].isdigit() for k in ("file_id", "task_id"))
    return item


def readback(client, entry):
    def data(route):
        response = client.get("ods/" + route)
        assert response.status_code == 200
        return response.json()["data"]

    task = "import-tasks/" + entry["task_id"]
    file = "files/" + entry["file_id"]
    wait_for(lambda: data(task)["status"], 2, 180)
    detail = data(file)
    assert detail["latest_task_id"] == entry["task_id"]
    for row in (detail, data(task), data("import-batches/" + detail["batch_id"])):
        assert (row["status"], row["success_rows"], row["failed_rows"]) == (2, 36, 0)
    sheets = data(file + "/sheets")["items"]
    assert [s["success_rows"] for s in sheets[1:]] == [12, 14, 2, 8]
    assert data(file + "/field-dictionary")["total"] == 35
    rows = data("sheets/" + sheets[2]["id"] + "/records")["items"]
    assert rows[0]["raw_data"][:2] == ["000001", "V000101"]


def boundary(client, folder, snapshot):
    before = snapshot()
    over = padded(folder / "oversize.xlsx", LIMIT + 1)
    assert over.stat().st_size < LIMIT
    assert upload(client, over).status_code == 413
    assert snapshot() == before
    exact = padded(folder / "exact.xlsx", LIMIT)
    return exact, accepted(upload(client, exact))
