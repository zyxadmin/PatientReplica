"""Exercise configured intake via signed HTTP requests and real isolated MySQL."""

import asyncio
import hashlib
import logging
import secrets
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa
from kombu import Producer
from ods_samples import xls, xlsx
from openpyxl import Workbook, load_workbook
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.util import await_only
from starlette.requests import Request

from app.core.config import Settings
from app.core.logging import JsonFormatter, logger
from app.db.mysql import create_engine
from app.db.session import session_factory
from app.main import create_app
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import KeyRing
from app.modules.ods import schema as s

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]
ORIGIN = "https://admin.example.test"
ROOT = "/api/v1/ods"
BATCH = "/import-batches"
TABLES = ("raw_import_batch", "raw_file", "raw_import_task")
A, B = xlsx(), xlsx("different")
FIRST, SECOND = ("private-marker.xlsx", A), ("示例.xlsx", B)


@pytest.fixture(scope="module")
def keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return KeyRing(
        "test", key, {"test": key.public_key()}, "test", "admin", secrets.token_bytes(32)
    )


@pytest.fixture
def request_logs():
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Capture()
    handler.setFormatter(JsonFormatter())
    old_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:

        async def verify(response):
            rid = response.headers["x-request-id"]
            matches = [
                record
                for record in records
                if record.getMessage() == "http_request"
                and getattr(record, "fields", {}).get("request_id") == rid
            ]
            (trace,) = matches
            assert trace.fields["status_code"] == response.status_code
            assert trace.levelno == (logging.ERROR if response.status_code >= 500 else logging.INFO)
            for record in records:
                assert "private-marker" not in handler.format(record)
                assert "private-marker" not in str(vars(record))

        yield verify
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)


@pytest_asyncio.fixture
async def api(mysql, migrate, keys, tmp_path, monkeypatch, request_logs):
    if not getattr(mysql, "ods_ready", False):
        # This module gets its own new container, upgrading an empty database.
        await asyncio.to_thread(migrate, "upgrade", "head")
        mysql.ods_ready = True
    root = tmp_path / "private"
    root.mkdir()
    cfg = Settings(
        _env_file=None,
        **(
            mysql.settings.model_dump()
            | {
                "trusted_origins": (ORIGIN,),
                "redis_url": "redis://:unused@127.0.0.1:1/0",
                "captcha_secret": secrets.token_hex(32),
                "rate_limit_secret": secrets.token_hex(32),
                "ods_storage_root": root,
            }
        ),
    )
    engine = create_engine(cfg)
    try:
        async with engine.begin() as db:
            assert await db.scalar(text("SELECT DATABASE()")) == mysql.settings.mysql_database
            assert (await db.scalar(text("SELECT VERSION()"))).startswith("8.4.")
            tables = set(await db.scalars(text("SHOW TABLES")))
            for table in (
                "raw_import_error",
                "raw_data_record",
                "raw_file_sheet",
                *reversed(TABLES),
                "medical_institution",
                "admin_users",
            ):
                if table in tables:
                    await db.execute(text(f"DELETE FROM {table}"))
            await db.execute(
                text("""INSERT INTO admin_users
                (id,username,real_name,phone,is_admin,password_hash,created_at,updated_at,password_updated_at)
                VALUES (:id,:name,'虚构管理员',:phone,1,'fixture',NOW(),NOW(),NOW())"""),
                [{"id": i, "name": f"tester{i}", "phone": f"1390000000{i}"} for i in (1, 2)],
            )
            await db.execute(
                text("""INSERT INTO medical_institution
                (id,institution_code,institution_name,institution_type,status) VALUES
                (1,'MI000001','虚构甲',1,1),(2,'MI000002','虚构乙',1,1),(3,'MI000003','停用丙',1,0)""")
            )
        app = create_app(cfg)
        app.state.settings = cfg
        app.state.sessions = session_factory(engine)
        app.state.auth = Authentication(
            cfg, keys, app.state.sessions, None, "", asyncio.Semaphore(1)
        )
        events = []
        app.state.operation_publisher = SimpleNamespace(submit=events.append)
        publish = Mock(side_effect=AssertionError("Intake must not start unverified consumers"))
        monkeypatch.setattr(Producer, "publish", publish)

        def headers(uid):
            token, user = keys.issue(uid, 1)
            return {
                "Origin": ORIGIN,
                "Cookie": f"__Host-pr_session={token}",
                "X-CSRF-Token": keys.csrf(user),
            }

        auth = {i: headers(i) for i in (1, 2)}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url=ORIGIN,
            event_hooks={"response": [request_logs]},
        ) as c:

            async def upload(*files, key="sample-1", org="1", uid=1, **fields):
                return await c.post(
                    ROOT + BATCH,
                    headers=auth[uid] | {"Idempotency-Key": key},
                    data={"institution_id": org, **fields},
                    files=[("files", f) for f in files],
                )

            async def get(path, **params):
                return await c.get(ROOT + path, headers=auth[2], params=params)

            yield SimpleNamespace(
                upload=upload,
                get=get,
                db=engine,
                events=events,
                root=root,
                app=app,
                auth=auth,
                c=c,
                tables=tables,
            )
        publish.assert_not_called()
        assert "private-marker" not in str(events)
    finally:
        await engine.dispose()


def result(response, status=200):
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert response.headers["x-request-id"] == body["request_id"]
    if status >= 400:
        assert body["data"] is None and body["code"] != "SUCCESS"
        assert "private-marker" not in response.text
        return body
    assert body["code"] == "SUCCESS"
    return body["data"]


async def inventory(api, batches, files):
    async with api.db.connect() as db:
        counts = [await db.scalar(text(f"SELECT COUNT(*) FROM {table}")) for table in TABLES]
        assert counts == [batches, files, files]
        rows = (
            await db.execute(
                text("""SELECT f.file_path, f.file_hash, f.file_size,
            f.institution_id, b.institution_id, f.active_hash, t.task_type, t.status
            FROM raw_file f JOIN raw_import_batch b ON b.id=f.batch_id
            JOIN raw_import_task t ON t.file_id=f.id""")
            )
        ).all()
    actual = {p.resolve() for p in api.root.rglob("*") if p.is_file()}
    assert len(rows) == len(actual) == files
    for path, digest, size, org, batch_org, active, kind, state in rows:
        assert not Path(path).is_absolute() and "private-marker" not in path
        target = (api.root / path).resolve()
        assert target.is_relative_to(api.root)
        actual.remove(target)
        raw = target.read_bytes()
        assert len(raw) == size and hashlib.sha256(raw).hexdigest() == digest == active
        assert org == batch_org and kind == state == 0


async def test_clean_install_and_configuration(api):
    assert set(TABLES) | {"raw_file_sheet", "raw_data_record", "raw_import_error"} <= api.tables
    assert api.app.state.settings.ods_storage_root == api.root


def audit_failure(api, response, action, uid=2):
    [item] = [e for e in api.events if e.request_id == response.headers["x-request-id"]]
    assert item.operator_id == uid and item.action == action and not item.success
    assert item.details.error_code == response.json()["code"]
    assert "private-marker" not in item.model_dump_json()
    return item


def intake_events(api, *expected):
    """One result per attempted batch, no events for successful receipt replays."""
    assert len(api.events) == len(expected)
    assert len({e.request_id for e in api.events}) == len(expected)
    assert len({e.event_id for e in api.events}) == len(expected)
    for item, (uid, code) in zip(api.events, expected, strict=True):
        assert item.action == "ods.create_import_batch" and item.operator_id == uid
        assert item.success is (code is None)
        if code:
            assert item.details.error_code == code
        else:
            assert item.details is None


async def test_chunked_upload_and_configured_limit(api, monkeypatch):
    # Neither Content-Length nor a multipart boundary aligned to ASGI reads is guaranteed.
    def unexpected_buffering(*args, **kwargs):
        raise AssertionError("Do not materialize the complete HTTP request body")

    monkeypatch.setattr(Request, "body", unexpected_buffering)
    cfg = api.app.state.settings
    api.app.state.settings = Settings(
        _env_file=None, **(cfg.model_dump() | {"ods_max_upload_bytes": 8192})
    )

    async def send(raw, key):
        wire = httpx.Request(
            "POST", ORIGIN, data={"institution_id": "1"}, files={"files": ("sample.xlsx", raw)}
        )
        content = wire.read()

        async def pieces():
            for i in range(0, len(content), 173):
                yield content[i : i + 173]

        return await api.c.post(
            ROOT + BATCH,
            content=pieces(),
            headers=api.auth[1]
            | {"Idempotency-Key": key, "Content-Type": wire.headers["content-type"]},
        )

    result(await send(xlsx("a" * 16384), "large"), 413)
    intake_events(api, (1, "ODS_UPLOAD_TOO_LARGE"))
    await inventory(api, 0, 0)
    result(await send(A, "small"), 202)
    await inventory(api, 1, 1)


async def test_mixed_upload_and_navigation(api):
    async def submit():
        return await api.upload(
            FIRST,
            ("copy.xlsx", A),
            ("empty.xlsx", b""),
            SECOND,
            batch_name="交付一",
            data_start_date="2025-01-01",
            data_end_date="2025-03-31",
            remark="private-marker",
        )

    request = await submit()
    body = result(request, 202)
    s.UploadReceipt.model_validate(body)
    assert (body["accepted_count"], body["duplicate_count"], body["rejected_count"]) == (2, 1, 1)
    first, copy, empty, second = body["files"]
    assert [x["index"] for x in body["files"]] == [0, 1, 2, 3]
    assert first["result"] == second["result"] == "ACCEPTED"
    batch = body["batch_id"]
    assert copy == {
        "index": 1,
        "result": "DUPLICATE",
        "existing_batch_id": batch,
        "existing_file_id": first["file_id"],
    }
    assert empty == {"index": 2, "result": "REJECTED", "reason_code": "EMPTY_FILE"}
    await inventory(api, 1, 2)
    assert result(await submit(), 202) == body
    await inventory(api, 1, 2)
    path = f"{BATCH}/{batch}"
    detail = s.BatchDetail.model_validate(result(await api.get(path)))
    assert detail.batch_no == body["batch_no"] and detail.batch_name == "交付一"
    assert (
        detail.created_by == "1"
        and detail.institution_id == "1"
        and detail.institution_name == "虚构甲"
    )
    assert detail.file_count == 2 and detail.status == detail.total_rows == 0
    page = result(await api.get(path + "/files", page_size=1))
    more = result(await api.get(path + "/files", page_size=1, page=2))
    assert page["total"] == more["total"] == 2
    assert [len(p["items"]) for p in (page, more)] == [1, 1]
    assert {p["items"][0]["id"] for p in (page, more)} == {first["file_id"], second["file_id"]}
    for item, (name, raw), kind in ((first, FIRST, "XLSX"), (second, SECOND, "XLSX")):
        fid, tid = item["file_id"], item["task_id"]
        file = result(await api.get(f"/files/{fid}"))
        assert "file_path" not in file
        info = s.FileDetail.model_validate(file)
        assert (info.id, info.batch_id, info.file_name, info.file_type) == (fid, batch, name, kind)
        assert info.uploaded_by == "1" and info.voided_at is None and not info.scan_complete
        assert info.file_hash == hashlib.sha256(raw).hexdigest() and info.file_size == len(raw)
        task = result(await api.get(f"/import-tasks/{tid}"))
        job = s.ImportTask.model_validate(task)
        assert (job.file_id, job.id, job.status, job.processed_rows) == (fid, tid, 0, 0)
        assert job.total_rows is job.progress_percent is job.parent_task_id is None
        history = result(await api.get(f"/files/{fid}/tasks"))
        assert history["total"] == 1 and history["items"] == [task]
    summary = s.OdsSummary.model_validate(result(await api.get("/summary")))
    assert (summary.institution_count, summary.batch_count, summary.file_count) == (1, 1, 2)
    assert summary.waiting_task_count == 2 and summary.running_task_count == summary.total_rows == 0
    (log,) = api.events
    assert log.action == "ods.create_import_batch" and log.operator_id == 1 and log.success
    assert log.request_id == request.headers["x-request-id"] and log.details is None


async def test_retry_key_and_institution_boundaries(api):
    async def create():
        return result(await api.upload(FIRST, SECOND, batch_name="同一请求"), 202)

    a, b = await asyncio.gather(create(), create())
    assert a == b == await create()
    for files, name in [
        ((SECOND, FIRST), "同一请求"),
        ((FIRST, SECOND), "另一请求"),
        ((("private-marker.xlsx", xlsx("changed")), SECOND), "同一请求"),
    ]:
        conflict = result(await api.upload(*files, batch_name=name), 409)
        assert conflict["code"] == "ODS_IDEMPOTENCY_CONFLICT" and "files" not in conflict
    # A new administrator owns a separate key namespace; duplicates still apply.
    duplicate = result(await api.upload(("other.xlsx", A), uid=2), 409)
    assert duplicate["code"] == "ODS_FILE_DUPLICATE"
    assert duplicate["files"] == [
        {
            "result": "DUPLICATE",
            "index": 0,
            "existing_batch_id": a["batch_id"],
            "existing_file_id": a["files"][0]["file_id"],
        }
    ]
    other = result(await api.upload(FIRST, org="2", uid=2, key="other-org"), 202)
    assert a["batch_id"] != other["batch_id"]
    await inventory(api, 2, 3)
    intake_events(
        api, (1, None), *[(1, "ODS_IDEMPOTENCY_CONFLICT")] * 3, (2, "ODS_FILE_DUPLICATE"), (2, None)
    )


async def test_same_content_concurrent_requests(api):
    responses = await asyncio.gather(api.upload(FIRST), api.upload(("again.xlsx", A), key="second"))
    ok, dup = sorted(responses, key=lambda r: r.status_code)
    created = result(ok, 202)
    existing = result(dup, 409)["files"][0]
    assert existing["existing_file_id"] == created["files"][0]["file_id"]
    assert existing["existing_batch_id"] == created["batch_id"]
    assert len(api.events) == 2
    for res, success in [(ok, True), (dup, False)]:
        [item] = [e for e in api.events if e.request_id == res.headers["x-request-id"]]
        assert (
            item.success is success
            and item.action == "ods.create_import_batch"
            and item.operator_id == 1
        )
        if not success:
            assert item.details.error_code == "ODS_FILE_DUPLICATE"
    await inventory(api, 1, 1)


async def test_no_empty_batches_and_safe_rejections(api, tmp_path):
    invalid = result(
        await api.upload(
            ("empty.xlsx", b""),
            ("private-marker.csv", A),
            ("fake.xls", A),
            ("fake.xlsx", b"private-marker"),
            ("../escape.xlsx", A),
        ),
        422,
    )
    assert invalid["code"] == "ODS_INVALID_FILE"
    assert [(f["index"], f["result"]) for f in invalid["files"]] == [
        (i, "REJECTED") for i in range(5)
    ]
    assert invalid["files"][0]["reason_code"] == "EMPTY_FILE"
    assert not (tmp_path / "escape.xlsx").exists()
    result(await api.upload(FIRST, org="3", key="disabled"), 409)
    for fields in (
        {"data_start_date": "2025-02-01", "data_end_date": "2025-01-31"},
        {"unknown": "private-marker"},
        {"institution_id": ["1", "2"]},
    ):
        bad = result(await api.upload(FIRST, key="invalid-form", **fields), 422)
        assert bad["code"] == "COMMON_VALIDATION_ERROR" and "files" not in bad
    rejected = [
        (1, "ODS_INVALID_FILE"),
        (1, "ODS_INSTITUTION_UNAVAILABLE"),
        *[(1, "COMMON_VALIDATION_ERROR")] * 3,
    ]
    intake_events(api, *rejected)
    await inventory(api, 0, 0)
    result(await api.upload(FIRST, key="created"), 202)
    mixed = result(await api.upload(FIRST, ("empty.xlsx", b""), key="mixed"), 422)
    assert mixed["code"] == "ODS_INVALID_FILE"
    assert [(f["index"], f["result"]) for f in mixed["files"]] == [
        (0, "DUPLICATE"),
        (1, "REJECTED"),
    ]
    intake_events(api, *rejected, (1, None), (1, "ODS_INVALID_FILE"))
    await inventory(api, 1, 1)


async def test_real_xlsx_round_trip(api):
    book = Workbook()
    sheet = book.active
    sheet.title = "短表"
    sheet.append(["基础", None, "报告"])
    sheet.merge_cells("A1:B1")
    sheet.append(["脱敏患者编号", "就诊流水号", "原文"])
    report = "  private-marker\n" + "虚构报告🙂\n" * 2000
    sheet.append(["00123", "V01", report])
    sheet.append(["00123", "V02", None])
    dictionary = book.create_sheet("字段字典")
    dictionary.append(["数据域", "类别", "字段名称", "所属工作表", "列序号"])
    for index, field in enumerate(sheet[2], 1):
        dictionary.append(
            ["完整域/观察", "基础" if index <= 2 else "报告", field.value, "短表", index]
        )
    output = BytesIO()
    book.save(output)
    raw = output.getvalue()
    file = (
        "虚构原始数据.xlsx",
        raw,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    receipt = result(await api.upload(file), 202)
    assert receipt["accepted_count"] == 1
    assert result(await api.upload(file), 202) == receipt
    assert len(api.events) == 1
    await inventory(api, 1, 1)
    (item,) = receipt["files"]
    detail = result(await api.get(f"/files/{item['file_id']}"))
    assert (detail["file_name"], detail["file_type"]) == (file[0], "XLSX")
    assert detail["file_hash"] == hashlib.sha256(raw).hexdigest()
    task = result(await api.get(f"/import-tasks/{item['task_id']}"))
    assert task["file_id"] == item["file_id"] and task["status"] == 0
    (stored,) = (p for p in api.root.rglob("*") if p.is_file())
    assert stored.read_bytes() == raw
    saved = load_workbook(BytesIO(stored.read_bytes()))
    assert saved.sheetnames == ["短表", "字段字典"]
    assert saved.active["A3"].value == "00123" and saved.active["C3"].value == report
    assert saved.active["B4"].value == "V02" and "A1:B1" in saved.active.merged_cells
    saved.close()


async def test_existing_file_type_in_list_and_detail(api):
    # Simulate a pre-change file without passing it through the new upload boundary.
    created = result(await api.upload(FIRST), 202)
    batch_id = created["batch_id"]
    content = xls()
    (api.root / "historical.xls").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    async with api.db.begin() as db:
        row = await db.execute(
            text("""INSERT INTO raw_file
            (batch_id, institution_id, file_name, file_type, file_path, file_size,
             file_hash, uploaded_by)
            VALUES (:batch, 1, '历史原件.xls', 'XLS', 'historical.xls', :size, :digest, 1)"""),
            {"batch": int(batch_id), "size": len(content), "digest": digest},
        )
        file_id = str(row.lastrowid)
    page = result(await api.get(f"{BATCH}/{batch_id}/files"))
    assert page["total"] == 2
    assert {file["id"]: file["file_type"] for file in page["items"]} == {
        created["files"][0]["file_id"]: "XLSX",
        file_id: "XLS",
    }
    detail = result(await api.get(f"/files/{file_id}"))
    assert (detail["id"], detail["batch_id"], detail["file_name"], detail["file_type"]) == (
        file_id,
        batch_id,
        "历史原件.xls",
        "XLS",
    )
    assert detail["file_hash"] == digest


async def test_xlsx_only_no_legacy_task(api):
    old = ("legacy.xls", xls())
    bad = result(await api.upload(old, ("renamed.xlsx", old[1])), 422)
    assert [f["reason_code"] for f in bad["files"]] == [
        "UNSUPPORTED_FILE_TYPE",
        "INVALID_FILE_SIGNATURE",
    ]
    await inventory(api, 0, 0)
    intake_events(api, (1, "ODS_INVALID_FILE"))
    good = result(await api.upload(old, ("UPPER.XLSX", A), key="mixed-old"), 202)
    assert [f["result"] for f in good["files"]] == ["REJECTED", "ACCEPTED"]
    assert good["accepted_count"] == good["rejected_count"] == 1
    intake_events(api, (1, "ODS_INVALID_FILE"), (1, None))
    await inventory(api, 1, 1)


async def test_filters_paging_and_missing_resources(api):
    assert result(await api.get(BATCH))["total"] == 0
    for i in (1, 2):
        result(
            await api.upload(
                FIRST,
                org=str(i),
                key=str(i),
                batch_name=f"交付{i}",
                data_start_date=f"2025-0{i}-01",
                data_end_date=f"2025-0{i}-15",
            ),
            202,
        )
    first = result(await api.get(BATCH, page_size=1))
    second = result(await api.get(BATCH, page_size=1, page=2))
    assert first["total"] == second["total"] == 2
    latest = first["items"][0]
    earliest = second["items"][0]
    assert [latest["institution_id"], earliest["institution_id"]] == ["2", "1"]
    for filters in (
        {"batch_no": earliest["batch_no"]},
        {"batch_name": "交付1"},
        {"institution_id": "1"},
        {"data_start_date": "2025-01-15", "data_end_date": "2025-01-31"},
    ):
        assert result(await api.get(BATCH, **filters))["items"] == [earliest]
    created = earliest["created_at"]
    assert result(await api.get(BATCH, created_at_end=created))["total"] == 0
    assert result(await api.get(BATCH, created_at_start=created, status=0))["total"] == 2
    assert result(await api.get(BATCH, status=2))["total"] == 0
    for path in (
        "/import-batches/99999",
        "/import-batches/99999/files",
        "/files/99999",
        "/files/99999/tasks",
        "/import-tasks/99999",
    ):
        result(await api.get(path), 404)


async def test_disable_race(api):
    reached = asyncio.Event()

    def observe(conn, cursor, statement, params, ctx, many):
        if "medical_institution" in statement.lower():
            reached.set()

    event.listen(api.db.sync_engine, "before_cursor_execute", observe)
    task = None
    try:
        async with api.db.begin() as db:
            await db.execute(text("UPDATE medical_institution SET status=0 WHERE id=1"))
            reached.clear()
            task = asyncio.create_task(api.upload(FIRST))
            done, _ = await asyncio.wait(
                [task, waiter := asyncio.create_task(reached.wait())],
                timeout=5,
                return_when=asyncio.FIRST_COMPLETED,
            )
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
            if task in done:
                result(task.result(), 409)
            assert reached.is_set()
        result(await asyncio.wait_for(task, 8), 409)
        intake_events(api, (1, "ODS_INSTITUTION_UNAVAILABLE"))
        await inventory(api, 0, 0)
    finally:
        event.remove(api.db.sync_engine, "before_cursor_execute", observe)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def can_disable(competitor):
    # The disabling writer must acquire this exact row lock. Never wait for a timeout.
    try:
        async with competitor.begin():
            assert (
                await competitor.scalar(
                    text("SELECT status FROM medical_institution WHERE id=1 FOR UPDATE NOWAIT")
                )
                == 1
            )
    except DBAPIError as exc:
        assert exc.orig.args[0] == 3572  # ER_LOCK_NOWAIT
        return False
    return True


async def test_institution_lock_probe(api):
    # Negative and positive controls independent of the upload implementation.
    async with api.db.connect() as other:
        assert await can_disable(other)
        async with api.db.begin() as owner:
            await owner.execute(text("SELECT id FROM medical_institution WHERE id=1 FOR UPDATE"))
            assert not await can_disable(other)
        assert await can_disable(other)


async def test_admission_holds_institution_until_commit(api):
    write_transactions = []
    committed = []
    async with api.db.connect() as other:

        def before_insert(conn, cursor, sql, params, ctx, many):
            if "insert into raw_import_batch" in sql.lower().replace("`", ""):
                assert not await_only(can_disable(other))
                write_transactions.append(conn.get_transaction())

        def before_commit(conn):
            if write_transactions and conn.get_transaction() is write_transactions[-1]:
                assert not await_only(can_disable(other))
                committed.append(conn.get_transaction())

        event.listen(api.db.sync_engine, "before_cursor_execute", before_insert)
        event.listen(api.db.sync_engine, "commit", before_commit)
        try:
            result(await api.upload(FIRST), 202)
        finally:
            event.remove(api.db.sync_engine, "before_cursor_execute", before_insert)
            event.remove(api.db.sync_engine, "commit", before_commit)
        assert len(write_transactions) == 1 and write_transactions[0] is not None
        assert committed == write_transactions
        assert await can_disable(other)
        async with other.begin():
            await other.execute(text("UPDATE medical_institution SET status=0 WHERE id=1"))
        result(await api.upload(SECOND, key="after-disable"), 409)
    await inventory(api, 1, 1)


async def test_rollback_during_task_insert(api):
    triggered = []
    orphan = api.root / "unconfirmed.xlsx"
    orphan.write_bytes(A)

    def fail(conn, cursor, statement, params, ctx, many):
        if "insert into raw_import_task" in statement.lower().replace("`", ""):
            triggered.append(True)
            raise SQLAlchemyError("private-marker")

    event.listen(api.db.sync_engine, "before_cursor_execute", fail)
    try:
        result(await api.upload(FIRST, SECOND), 503)
    finally:
        event.remove(api.db.sync_engine, "before_cursor_execute", fail)
    assert triggered
    intake_events(api, (1, "ODS_UNAVAILABLE"))
    assert orphan.read_bytes() == A
    orphan.rename(api.root.parent / "existing-orphan")
    await inventory(api, 0, 0)
    result(await api.upload(FIRST, SECOND), 202)
    await inventory(api, 1, 2)


async def test_lost_commit_ack_preserves_original(api, monkeypatch):
    dialect = api.db.sync_engine.dialect
    commit = dialect.do_commit
    lost = []

    def lose_ack(conn):
        commit(conn)
        if not lost:
            lost.append(True)
            raise SQLAlchemyError("private-marker")

    with monkeypatch.context() as patch:
        patch.setattr(dialect, "do_commit", lose_ack)
        initial = await api.upload(FIRST)
    assert lost
    assert initial.status_code in (202, 503)
    await inventory(api, 1, 1)
    replay = result(await api.upload(FIRST), 202)
    if initial.status_code == 202:
        assert replay == result(initial, 202)
    else:
        result(initial, 503)
    await inventory(api, 1, 1)
    assert len(api.events) <= 1


async def test_storage_failure_and_missing_original(api):
    # Occupy the configured directory with a file. No storage writes may fall back elsewhere.
    api.root.rmdir()
    api.root.write_bytes(b"keep")
    failure = result(await api.upload(FIRST), 503)
    assert failure["code"] != "ODS_NOT_READY"
    assert api.root.read_bytes() == b"keep"
    intake_events(api, (1, "ODS_STORAGE_UNAVAILABLE"))
    api.root.unlink()
    api.root.mkdir()
    await inventory(api, 0, 0)
    result(await api.upload(FIRST), 202)
    await inventory(api, 1, 1)
    (original,) = (p for p in api.root.rglob("*") if p.is_file())
    original.rename(api.root.parent / "held-by-test")
    failure = result(await api.upload(FIRST, key="new"), 503)
    assert failure["code"] != "ODS_NOT_READY"
    async with api.db.connect() as db:
        for table in TABLES:
            assert await db.scalar(text(f"SELECT COUNT(*) FROM {table}")) == 1
    assert not [p for p in api.root.rglob("*") if p.is_file()]
    intake_events(api, (1, "ODS_STORAGE_UNAVAILABLE"), (1, None), (1, "ODS_STORAGE_UNAVAILABLE"))


async def test_downgrade_protects_accepted_files(api, migrate):
    result(await api.upload(FIRST), 202)
    before = await asyncio.to_thread(migrate, "current")
    failure = await asyncio.to_thread(migrate, "downgrade", "20261218_02", fail=True)
    assert "Refusing to remove populated RBAC data" in failure
    assert await asyncio.to_thread(migrate, "current") == before
    async with api.db.connect() as db:
        assert set(await db.scalars(text("SHOW TABLES"))) == api.tables
        assert await db.scalar(text("SELECT COUNT(*) FROM admin_users")) == 2
    await inventory(api, 1, 1)

    # Remove only our synthetic accounts, retaining the accepted batch and its original.
    async with api.db.begin() as db:
        await db.execute(text("DELETE FROM admin_users WHERE id IN (1,2)"))
    await asyncio.to_thread(migrate, "downgrade", "20261221_01")
    old_tables = api.tables - {
        "departments",
        "roles",
        "user_departments",
        "user_roles",
        "role_permissions",
        "literature_source",
        "literature_disease",
    }
    async with api.db.connect() as db:
        assert set(await db.scalars(text("SHOW TABLES"))) == old_tables
    old = await asyncio.to_thread(migrate, "current")
    assert "20261221_01" in old
    failure = await asyncio.to_thread(migrate, "downgrade", "20261218_02", fail=True)
    assert "Cannot drop populated ODS tables" in failure
    assert await asyncio.to_thread(migrate, "current") == old
    async with api.db.connect() as db:
        assert set(await db.scalars(text("SHOW TABLES"))) == old_tables
    await inventory(api, 1, 1)
    await asyncio.to_thread(migrate, "upgrade", "head")
    assert await asyncio.to_thread(migrate, "current") == before
    async with api.db.connect() as db:
        assert set(await db.scalars(text("SHOW TABLES"))) == api.tables
    await inventory(api, 1, 1)
