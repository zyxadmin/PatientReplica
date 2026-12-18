"""Signed HTTP admission, AMQP wire payload, independent Celery consumer and MySQL."""

import asyncio
import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from queue import Empty
from zipfile import ZipFile

import pytest
from kombu import Producer
from kombu.exceptions import OperationalError
from ods_broker import QUEUE, TASK, worker
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_workbooks import DICT, DOMAIN, FIELDS, GROUPS, LONG, REPORT, workbook
from ods_workbooks import definitions as dict_rows
from sqlalchemy import text
from test_ods_intake import BATCH, inventory, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs

from app.db.mysql import create_engine

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("PR_TEST_ODS_STACK") != "1", reason="Opt in to local MySQL, RabbitMQ and Worker"
    ),
]


async def test_isolated_worker_control(transport):
    with worker(transport, "backend") as registered:
        assert "backend.probe" in registered


async def test_dispatch_once_and_private(api, transport, mysql, monkeypatch):
    f = ("private-marker.xlsx", workbook())
    observed = []
    publish = Producer.publish

    async def committed(cid):
        engine = create_engine(mysql.settings)
        try:
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("""SELECT t.id, t.status, f.file_path, f.file_hash
                    FROM raw_import_task t JOIN raw_file f ON t.file_id=f.id
                    WHERE t.celery_task_id=:cid"""),
                        {"cid": cid},
                    )
                ).one()
            return (
                str(row.id),
                row.status,
                row.file_hash,
                hashlib.sha256((api.root / row.file_path).read_bytes()).hexdigest(),
            )
        finally:
            await engine.dispose()

    def observe(self, body, **kwargs):
        with ThreadPoolExecutor(1) as pool:
            observed.append(pool.submit(asyncio.run, committed(kwargs["headers"]["id"])).result(10))
        return publish(self, body, **kwargs)

    monkeypatch.setattr(Producer, "publish", observe)
    receipt = result(await api.upload(f), 202)
    digest = hashlib.sha256(f[1]).hexdigest()
    expected = [(receipt["files"][0]["task_id"], 0, digest, digest)]
    assert observed == expected
    task_id = receipt["files"][0]["task_id"]
    async with api.db.connect() as db:
        cid = await db.scalar(
            text("SELECT celery_task_id FROM raw_import_task WHERE id=:id"), {"id": int(task_id)}
        )
    try:
        message = transport.queue.get(timeout=4)
    except Empty:
        pytest.fail("No committed ODS task reached the independent queue")
    assert message.headers["task"] == TASK and message.headers["id"] == cid
    assert message.properties["delivery_mode"] == 2
    assert message.payload[:2] == [[task_id], {}]
    assert "private-marker" not in str((message.headers, message.properties, message.body))
    message.ack()
    assert result(await api.upload(f), 202) == receipt
    assert observed == expected
    with pytest.raises(Empty):
        transport.queue.get(timeout=0.5)


async def test_publish_failure_keeps_admission(api, transport, monkeypatch):
    attempts = []

    def fail(self, body, **kwargs):
        attempts.append(kwargs["headers"]["id"])
        raise OperationalError("private-marker")

    monkeypatch.setattr(Producer, "publish", fail)
    f = ("original.xlsx", workbook())
    receipt = result(await api.upload(f), 202)
    assert attempts and len(set(attempts)) == 1
    count = len(attempts)
    assert result(await api.upload(f), 202) == receipt and len(attempts) == count
    await inventory(api, 1, 1)
    task = result(await api.get("/import-tasks/" + receipt["files"][0]["task_id"]))
    assert task["status"] == 0 and task["processed_rows"] == 0


async def wait_for(api, file, terminal=True):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        task = result(await api.get("/import-tasks/" + file["task_id"]))
        if task["status"] >= 2 or (
            not terminal and task["status"] == 1 and task["processed_rows"] > 0
        ):
            return task
        await asyncio.sleep(0.12)
    pytest.fail("No import progress within the isolated test window")


def expect_counts(data, state, total, ok, failed):
    assert (data["status"], data["total_rows"], data["success_rows"], data["failed_rows"]) == (
        state,
        total,
        ok,
        failed,
    )


async def markers(stack, pattern, n=1):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        found = list(stack.work.glob(pattern))
        if len(found) >= n:
            assert len(found) == n
            return found
        await asyncio.sleep(0.04)
    pytest.fail(f"Missing Worker signal {pattern}")


def resume(stack, name):
    (stack.work / ("resume-" + name)).touch()


async def verify_import(api, entry, mac):
    fid, tid = entry["file_id"], entry["task_id"]
    task = await wait_for(api, entry)
    expect_counts(task, 2, 4, 4, 0)
    assert task["scan_complete"] and task["processed_rows"] == 4 and task["progress_percent"] == 100
    assert task["started_at"] and task["finished_at"]
    file = result(await api.get("/files/" + fid))
    expect_counts(file, 2, 4, 4, 0)
    assert file["sheet_count"] == 2 and file["scan_complete"]
    sheets = result(await api.get(f"/files/{fid}/sheets"))["items"]
    assert [(s["sheet_no"], s["sheet_name"], s["sheet_type"]) for s in sheets] == [
        (1, "短表", "BUSINESS"),
        (2, "字段字典", "DICTIONARY"),
    ]
    business, dictionary = sheets
    expect_counts(business, 2, 4, 4, 0)
    assert business["data_domain"] == DOMAIN and dictionary["data_domain"] is None
    definitions = result(await api.get(f"/files/{fid}/field-dictionary"))
    assert definitions["total"] == 10 and definitions["items"][0]["column_no"] == 10
    item = definitions["items"][0]
    assert [
        item[key] for key in ("sequence", "category", "field_name", "sheet_name", "data_domain")
    ] == ["D10", "时间", "采样时间", "短表", DOMAIN]
    raw = result(await api.get(f"/sheets/{dictionary['id']}/records"))
    assert raw["headers"] == [DICT[::-1] if mac else DICT]
    original = list(dict_rows())[-1]
    assert raw["items"][0]["raw_data"] == (original[::-1] if mac else original)
    sid = business["id"]
    page = result(await api.get(f"/sheets/{sid}/records"))
    assert page["headers"] == [GROUPS, FIELDS]
    assert set(page["header_merges"]) == {"A1:B1", "C1:D1", "G1:H1"}
    assert [c["dictionary_row_no"] for c in page["columns"]] == list(range(11, 1, -1))
    rows = page["items"]
    assert [r["row_no"] for r in rows] == [3, 5, 6, 7]
    assert rows[0]["raw_data"] == [
        "001234",
        "000007",
        "3.20",
        None,
        "2025-03-10",
        REPORT,
        "999",
        "=4+5",
        LONG,
        "2025-02-01",
    ]
    assert rows[1]["raw_data"] == ["001234", "000007", "", "  "] + [None] * 6
    assert rows[2]["raw_data"][:4] == ["001234", "000007", "3", "4"]
    assert rows[3]["raw_data"][0] is None
    async with api.db.connect() as db:
        assert (
            await db.scalar(
                text("""SELECT COUNT(*) FROM raw_data_record
        WHERE file_id=:file AND batch_id=:batch AND task_id=:task"""),
                dict(file=int(fid), batch=int(file["batch_id"]), task=int(tid)),
            )
            == 14
        )
        meta = json.loads(
            await db.scalar(
                text("SELECT cell_meta FROM raw_data_record WHERE sheet_id=:s AND row_no=3"),
                {"s": int(sid)},
            )
        )
    assert (meta["2"]["source"], meta["2"]["format"]) == ("7", "000000")
    assert meta["5"]["source"] == ("44264" if mac else "45726")
    assert (
        meta["5"]["date_system"] == ("1904" if mac else "1900")
        and meta["5"]["format"] == "yyyy-mm-dd"
    )
    assert meta["7"]["formula"] == "=1+2" and meta["7"]["cache"] == "999"
    assert meta["8"]["formula"] == "=4+5" and meta["8"]["cache"] is None and meta["8"]["reason"]
    assert meta["9"]["source"] == LONG and meta["9"]["reason"]
    warnings = result(await api.get("/import-errors", file_id=fid, severity=2))
    assert "private-marker" not in str(warnings)
    issue = next(x for x in warnings["items"] if x["row_no"] == 7 and x["column_no"] == 1)
    assert not issue["retryable"] and issue["sheet_id"] == sid
    assert result(await api.get("/import-errors/" + issue["id"]))["cell_address"] == "A7"
    return warnings["total"]


async def test_parallel_and_duplicate_delivery(api, transport):
    transport.env["OBSERVE"] = "parallel"
    with worker(transport), worker(transport):
        receipt = result(
            await api.upload(
                ("private-marker.xlsx", workbook()), ("other.xlsx", workbook(mac=True))
            ),
            202,
        )
        first, second = receipt["files"]
        t, u = first["task_id"], second["task_id"]

        def repeat():
            transport.client.send_task(TASK, args=[t], queue=QUEUE, ignore_result=True)

        gates = await markers(transport, "gate-*", 2)
        starts = [(await markers(transport, f"start-{ident}-*"))[0] for ident in (t, u)]
        assert len({p.name.split("-")[-1] for p in starts}) == 2
        repeat()
        for gate in gates:
            resume(transport, gate.name)
        await markers(transport, f"finished-{t}-SUCCESS-*", 2)
        await markers(transport, f"finished-{u}-SUCCESS-*")
        one, two = await asyncio.gather(
            verify_import(api, first, False), verify_import(api, second, True)
        )
        snapshot = result(await api.get("/import-tasks/" + first["task_id"]))

        async def identifiers():
            async with api.db.connect() as db:
                return list(await db.scalars(text("SELECT id FROM raw_data_record ORDER BY id")))

        before = await identifiers()
        repeat()
        await markers(transport, f"finished-{t}-SUCCESS-*", 3)
        assert before == await identifiers()
        assert result(await api.get("/import-tasks/" + first["task_id"])) == snapshot
        async with api.db.connect() as db:
            assert await db.scalar(text("SELECT COUNT(*) FROM raw_data_record")) == 28
            assert await db.scalar(text("SELECT COUNT(*) FROM raw_import_task")) == 2
    expect_counts(result(await api.get(BATCH + "/" + receipt["batch_id"])), 2, 8, 8, 0)
    s = result(await api.get("/summary"))
    assert (
        s["warning_count"],
        s["business_sheet_count"],
        s["success_rows"],
        s["total_rows"],
        s["failed_rows"],
    ) == (one + two, 2, 8, 8, 0)
    assert s["running_task_count"] == s["waiting_task_count"] == 0


async def test_structural_errors_and_empty(api, transport):
    files = [
        (d + ".xlsx", workbook(defect=d))
        for d in ("identifier", "merge", "mapping", "duplicate", "category", "dictionary")
    ]
    files.extend(
        [
            ("tamper.xlsx", workbook()),
            ("broken.xlsx", b"PK\x03\x04private-marker"),
            ("empty.xlsx", workbook(empty=True)),
        ]
    )
    transport.env["OBSERVE"] = "parallel"
    with worker(transport):
        receipt = result(await api.upload(*files), 202)
        assert receipt["accepted_count"] == len(files)
        async with api.db.connect() as db:
            path = await db.scalar(
                text("SELECT file_path FROM raw_file WHERE file_name='tamper.xlsx'")
            )
        target = api.root / path
        raw = target.read_bytes()
        target.write_bytes(raw[:10] + bytes([raw[10] ^ 1]) + raw[11:])
        resume(transport, (await markers(transport, "gate-*"))[0].name)
        for i, entry in enumerate(receipt["files"]):
            task = await wait_for(api, entry)
            file = result(await api.get("/files/" + entry["file_id"]))
            if i == 8:
                expect_counts(task, 5, 0, 0, 0)
                expect_counts(file, 5, 0, 0, 0)
                continue
            assert task["status"] == file["status"] == 4
            assert file["success_rows"] == file["failed_rows"] == 0
            issues = result(await api.get("/import-errors", file_id=entry["file_id"], severity=1))
            assert issues["total"] >= 1 and "private-marker" not in str(issues)
            assert all(x["error_level"] in (1, 2) and not x["retryable"] for x in issues["items"])
            assert issues["items"][0]["error_stage"] == ("HEADER" if i < 6 else "READ")
            if i == 4:
                detail = result(await api.get("/import-errors/" + issues["items"][0]["id"]))
                assert (
                    detail["sheet_name"],
                    detail["cell_address"],
                    detail["row_no"],
                    detail["column_no"],
                ) in {("短表", "J1", 1, 10), ("字段字典", "C2", 2, 3)}
    batch = result(await api.get(BATCH + "/" + receipt["batch_id"]))
    assert batch["status"] == 4 and batch["failed_rows"] == 0
    async with api.db.connect() as db:
        assert (
            await db.scalar(
                text("""SELECT COUNT(*) FROM raw_data_record r
        JOIN raw_file_sheet s ON s.id=r.sheet_id WHERE s.sheet_type='BUSINESS'""")
            )
            == 0
        )


async def test_write_failure_progress_and_reconciliation(api, transport):
    # A real batch INSERT must isolate the failing row and retain its good neighbour.
    async with api.db.begin() as db:
        await db.execute(
            text("""ALTER TABLE raw_data_record ADD CONSTRAINT `private-marker`
            CHECK (row_no<>6 OR JSON_UNQUOTE(JSON_EXTRACT(raw_data,'$[0]'))<>'001234')""")
        )
    try:
        transport.env["OBSERVE"] = "chunks"
        with worker(transport):
            receipt = result(await api.upload(("write.xlsx", workbook(extra=500))), 202)
            entry = receipt["files"][0]
            for index, (rows, failed) in enumerate([([], []), ([3, 5], []), ([3, 5, 7], [6])], 1):
                await markers(transport, f"commit-{index}")
                if index == 2:
                    for signal in ("multi-1", "multi-2", "rejected", "rolled-back"):
                        await markers(transport, signal)
                async with api.db.connect() as db:
                    assert (
                        list(
                            await db.scalars(
                                text("""SELECT r.row_no FROM raw_data_record r
                        JOIN raw_file_sheet s ON r.sheet_id=s.id
                        WHERE s.sheet_type='BUSINESS' ORDER BY r.row_no""")
                            )
                        )
                        == rows
                    )
                    assert (
                        list(
                            await db.scalars(
                                text(
                                    "SELECT row_no FROM raw_import_error "
                                    "WHERE severity=1 AND status=0"
                                )
                            )
                        )
                        == failed
                    )
                    assert (
                        await db.execute(
                            text("SELECT success_rows,failed_rows FROM raw_import_task")
                        )
                    ).one() == (len(rows), len(failed))
                active = result(await api.get("/import-tasks/" + entry["task_id"]))
                assert active["status"] == 1 and active["processed_rows"] == len(rows) + len(failed)
                if index > 1:
                    assert active["current_sheet_name"] == "短表"
                    assert (
                        active["progress_percent"] is None or 0 < active["progress_percent"] < 100
                    )
                resume(transport, f"commit-{index}")
            task = await wait_for(api, entry)
        expect_counts(task, 3, 504, 503, 1)
        assert task["processed_rows"] == 504 and task["progress_percent"] == 100
        path = "/files/" + entry["file_id"]
        sheet = result(await api.get(path + "/sheets"))["items"][0]
        for row in (
            sheet,
            result(await api.get(path)),
            result(await api.get(BATCH + "/" + receipt["batch_id"])),
        ):
            expect_counts(row, 3, 504, 503, 1)
        issues = result(await api.get("/import-errors", severity=1))
        assert issues["total"] == 1 and "private-marker" not in str(issues)
        issue = issues["items"][0]
        assert issue["sheet_id"] == sheet["id"] and issue["row_no"] == 6
        assert issue["retryable"] and issue["error_stage"] == "WRITE" and issue["error_level"] == 3
        rows = result(await api.get(f"/sheets/{sheet['id']}/records"))["items"]
        assert [r["row_no"] for r in rows[:4]] == [3, 5, 7, 8]
        async with api.db.connect() as db:
            positions = await db.scalars(
                text("SELECT row_no FROM raw_data_record WHERE sheet_id=:s ORDER BY row_no"),
                {"s": int(sheet["id"])},
            )
            assert list(positions) == [3, 5, *range(7, 508)]
    finally:
        async with api.db.begin() as db:
            await db.execute(text("ALTER TABLE raw_data_record DROP CHECK `private-marker`"))


@pytest.mark.skipif(
    not os.getenv("PR_TEST_ODS_SAMPLE"), reason="Path to the frozen synthetic workbook"
)
async def test_delivered_sample(api, transport):
    from pathlib import Path

    sample = Path(os.environ["PR_TEST_ODS_SAMPLE"])
    raw = await asyncio.to_thread(sample.read_bytes)
    assert (
        hashlib.sha256(raw).hexdigest()
        == "2c8500120d6ce735560434c492e1bb3ba211f32adc7f008b5cc3b29e9c758b0d"
    )
    with worker(transport):
        receipt = result(await api.upload((sample.name, raw)), 202)
        entry = receipt["files"][0]
        expect_counts(await wait_for(api, entry), 2, 36, 36, 0)
    path = "/files/" + entry["file_id"]
    expect_counts(result(await api.get(path)), 2, 36, 36, 0)
    expect_counts(result(await api.get(BATCH + "/" + receipt["batch_id"])), 2, 36, 36, 0)
    sheets = result(await api.get(path + "/sheets"))["items"]
    assert [s["sheet_name"] for s in sheets] == [
        "字段字典",
        "慢阻肺基础（J44）",
        "J44详细评估",
        "肺移植手术记录",
        "胸片与胸部影像报告",
    ]
    assert [s["success_rows"] for s in sheets[1:]] == [12, 14, 2, 8]
    assert result(await api.get(path + "/field-dictionary"))["total"] == 35
    summary = result(await api.get("/summary"))
    assert summary["business_sheet_count"] == 4 and summary["total_rows"] == 36
    records = []
    for sheet in sheets[1:]:
        rows = result(await api.get(f"/sheets/{sheet['id']}/records"))["items"]
        assert len(rows) == sheet["success_rows"]
        records.append([r["raw_data"] for r in rows])
    assert len({row[0] for row in records[0]}) == 6 and len({row[1] for row in records[0]}) == 12
    assert records[1][0][:2] == records[1][1][:2] == ["000001", "V000101"]
    assert records[1][1][7] is None and "\n" in records[3][1][7]
    assert records[2][0][5:7] == ["2025-10-09 14:05", "2025-10-09 19:00"]
    async with api.db.connect() as db:
        assert await db.scalar(text("SELECT COUNT(*) FROM raw_data_record")) == 71


async def test_good_sheet_survives_invalid_neighbour(api, transport):
    with worker(transport):
        receipt = result(await api.upload(("partial.xlsx", workbook(defect="partial"))), 202)
        entry = receipt["files"][0]
        task = await wait_for(api, entry)
    path = "/files/" + entry["file_id"]
    for row in (
        task,
        result(await api.get(path)),
        result(await api.get(BATCH + "/" + receipt["batch_id"])),
    ):
        assert (row["status"], row["success_rows"], row["failed_rows"]) == (3, 4, 0)
    sheets = result(await api.get(path + "/sheets"))["items"]
    assert [(s["sheet_name"], s["status"]) for s in sheets] == [
        ("短表", 2),
        ("字段字典", 2),
        ("另一域", 4),
    ]
    issue = result(await api.get("/import-errors", severity=1))["items"][0]
    assert issue["sheet_id"] == sheets[2]["id"] and issue["error_level"] == 2
    assert not issue["retryable"] and issue["error_stage"] == "HEADER"


@pytest.mark.parametrize("limit", ["exact", "expanded", "shared"])
@pytest.mark.skipif(not os.getenv("PR_TEST_ODS_SAMPLE"), reason="Frozen sample required")
async def test_archive_limits(api, transport, limit):
    from pathlib import Path

    raw = await asyncio.to_thread(Path(os.environ["PR_TEST_ODS_SAMPLE"]).read_bytes)
    with ZipFile(BytesIO(raw)) as archive:
        expanded = sum(info.file_size for info in archive.infolist())
        shared = archive.getinfo("xl/sharedStrings.xml").file_size
    transport.env.update(
        ODS_MAX_EXPANDED_BYTES=str(expanded - int(limit == "expanded")),
        ODS_MAX_SHARED_STRINGS_BYTES=str(shared - int(limit == "shared")),
    )
    with worker(transport):
        receipt = result(await api.upload(("archive.xlsx", raw)), 202)
        entry = receipt["files"][0]
        task = await wait_for(api, entry)
    if limit == "exact":
        expect_counts(task, 2, 36, 36, 0)
        return
    expect_counts(task, 4, 0, 0, 0)
    expect_counts(result(await api.get("/files/" + entry["file_id"])), 4, 0, 0, 0)
    issues = result(await api.get("/import-errors", severity=1))
    assert issues["total"] == 1
    issue = issues["items"][0]
    assert (
        issue["error_stage"] == "READ"
        and issue["error_code"] == "ODS_RESOURCE_LIMIT"
        and issue["error_level"] == 1
        and not issue["retryable"]
    )
    async with api.db.connect() as db:
        assert await db.scalar(text("SELECT COUNT(*) FROM raw_data_record")) == 0
