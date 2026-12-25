import asyncio
import json
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from sqlalchemy import insert
from starlette.requests import Request

from app.api import access
from app.main import create_app
from app.modules.ods.model import ImportErrorRow, Sheet
from scripts.export_openapi import render
from tests.integration.ods.ods_samples import xlsx
from tests.integration.rbac.business_checks import (
    BATCH,
    MARK,
    ODS,
    RECORD,
    REPROCESS,
    UPLOAD,
    VOID,
    admitted,
    allow,
    denied,
    inventory,
    locked_through_write,
    revoke_while_waiting,
    sent,
    upload,
)
from tests.integration.rbac.business_checks import business as business
from tests.integration.rbac.management_checks import fail_insert
from tests.integration.rbac.test_access_contract import (
    ACCOUNT_WRITES,
    BASIC,
    DIRECTORY,
    LITERATURE,
    MI,
    PREFIX,
    READS,
    SYSTEM,
)
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]
FILE = "/ods/files/"
RETRY = "retry-failed-rows"
RESCAN = "rescan"
VIEW_ROUTES = [
    "summary",
    "import-batches",
    "import-batches/{batch_id}",
    "import-batches/{batch_id}/files",
    "files/{file_id}",
    "files/{file_id}/sheets",
    "files/{file_id}/tasks",
    "import-tasks/{task_id}",
    "import-errors",
    "import-errors/{error_id}",
]
RAW_ROUTES = ["files/{file_id}/field-dictionary", "sheets/{sheet_id}", "sheets/{sheet_id}/records"]
WRITE_ROUTES = [
    "import-batches",
    "files/{file_id}/rescan",
    "files/{file_id}/retry-failed-rows",
    "files/{file_id}/void",
    "import-batches/{batch_id}/void",
]


TARGET = Path(__file__).resolve().parents[5] / "packages/contracts/admin-api/openapi.json"


async def test_registered_routes_and_export():
    app = create_app()
    expected = (
        BASIC
        | SYSTEM
        | DIRECTORY
        | LITERATURE
        | ACCOUNT_WRITES
        | READS
        | {
            ("GET", MI + "/next-code"),
            ("POST", MI),
            ("PATCH", MI + "/{id}"),
            ("PATCH", MI + "/{id}/status"),
            *(
                ("GET", "/ods/" + path)
                for path in [*VIEW_ROUTES, *RAW_ROUTES, "institution-options"]
            ),
            *(("POST", "/ods/" + path) for path in WRITE_ROUTES),
        }
    )
    expected = {(method, PREFIX + path) for method, path in expected}
    actual = [
        (method, c.path)
        for c in iter_route_contexts(app.routes)
        if isinstance(c.original_route, APIRoute)
        for method in c.methods
    ]
    assert len(actual) == len(expected) == 68 and set(actual) == expected
    doc = app.openapi()
    public = {
        (method.upper(), path): op
        for path, item in doc["paths"].items()
        for method, op in item.items()
    }
    assert public.keys() == expected
    assert len({op["operationId"] for op in public.values()}) == 68
    for (verb, path), op in public.items():
        if path.startswith(
            (
                PREFIX + "/ods/",
                PREFIX + MI,
                PREFIX + "/literature-diseases",
                PREFIX + "/literature-sources",
                PREFIX + "/literature-options",
                PREFIX + "/literature-counts",
                PREFIX + "/literature-results",
            )
        ):
            assert op["security"] == [{"AdminSession": []}]
            assert {"401", "403", "422", "503"} <= op["responses"].keys()
            if verb != "GET":
                assert any(
                    p["name"].lower() == "x-csrf-token" and p["required"] for p in op["parameters"]
                )
    assert not getattr(access, "PENDING", set())
    assert json.loads(render(doc)) == json.loads(await asyncio.to_thread(TARGET.read_bytes)) == doc


async def test_read_only_denied_before_stream_and_queries(business, monkeypatch):
    api = business
    touched = []
    original = Request.stream

    def watch(request):
        touched.append(request.url.path)
        return original(request)

    monkeypatch.setattr(Request, "stream", watch)
    for codes in [(), (ODS, RECORD, VOID, REPROCESS)]:
        await allow(api, *codes)
        denied(api, await upload(api, api.user))
        assert not touched
    for suffix in (
        "/files/1/rescan",
        "/files/1/retry-failed-rows",
        "/files/1/void",
        "/import-batches/1/void",
    ):
        await allow(
            api, ODS, RECORD, UPLOAD, *([VOID] if not suffix.endswith("void") else [REPROCESS])
        )
        kwargs = {"json": {"void_reason": "Test"}} if suffix.endswith("void") else {}
        denied(api, await api.client.post("/ods" + suffix, headers=api.user, **kwargs))
    assert await inventory(api) == ([[] for _ in range(6)], {})
    api.deliver.assert_not_awaited()
    touched.clear()
    body(await upload(api, api.admin), 202)
    assert touched


def upload_failure(api, response, code, actor=11):
    [item] = [e for e in api.logs if e.request_id == response.headers["x-request-id"]]
    assert (
        not item.success and item.operator_id == actor and item.action == "ods.create_import_batch"
    )
    assert item.details.error_code == code
    assert MARK not in item.model_dump_json()


async def test_upload_replay_and_revocation(business):
    api = business
    await allow(api, ODS, UPLOAD)
    first = await upload(api, api.user)
    receipt = body(first, 202)
    assert MARK not in first.text and receipt["accepted_count"] == 1
    sent(api, first, "ods.create_import_batch")
    task = receipt["files"][0]["task_id"]
    api.deliver.assert_awaited_once_with(api.app.state.sessions, int(task), initial=True)
    state = await inventory(api)
    assert [len(t) for t in state[0]] == [1, 1, 1, 0, 0, 0] and len(state[1]) == 1
    assert body(await upload(api, api.user), 202) == receipt
    duplicate = await upload(api, api.user, "second")
    body(duplicate, 409, "ODS_FILE_DUPLICATE")
    assert duplicate.json()["files"][0]["existing_file_id"] == receipt["files"][0]["file_id"]
    assert MARK not in duplicate.text
    conflict = await upload(api, api.user, book=xlsx("Other"))
    body(conflict, 409, "ODS_IDEMPOTENCY_CONFLICT")
    await allow(api, ODS)
    forbidden = await upload(api, api.user)
    denied(api, forbidden)
    body(await api.client.get("/ods/import-tasks/" + task, headers=api.user))
    await allow(api)
    denied(api, await api.client.get("/ods/import-tasks/" + task, headers=api.user))
    assert await inventory(api) == state and api.deliver.await_count == 1
    assert len(api.logs) == 4
    upload_failure(api, duplicate, "ODS_FILE_DUPLICATE")
    upload_failure(api, conflict, "ODS_IDEMPOTENCY_CONFLICT")
    upload_failure(api, forbidden, "AUTH_FORBIDDEN")


async def test_stream_revoked_before_admission(business):
    api = business
    await allow(api, ODS, UPLOAD)
    request = api.client.build_request(
        "POST",
        BATCH,
        headers=api.user | {"Idempotency-Key": "during"},
        data={"institution_id": "1"},
        files={"files": ("demo.xlsx", xlsx())},
    )
    content = await request.aread()
    started = asyncio.Event()
    release = asyncio.Event()

    async def stream():
        yield content[:-64]
        started.set()
        await asyncio.wait_for(release.wait(), 12)
        yield content[-64:]

    task = asyncio.create_task(api.client.post(BATCH, headers=request.headers, content=stream()))
    signal = asyncio.create_task(started.wait())
    try:
        await asyncio.wait([task, signal], timeout=8, return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            pytest.fail(f"Upload did not pause inside stream: {(await task).status_code}")
        assert started.is_set() and not any("for update" in s.lower() for s, _ in api.calls)
        change = await asyncio.wait_for(
            api.client.put(
                "/roles/10/permissions",
                headers=api.admin,
                json={"version": 1, "permission_codes": [ODS]},
            ),
            6,
        )
        body(change)
        release.set()
        response = await asyncio.wait_for(task, 8)
        body(response, 403, "AUTH_FORBIDDEN")
        assert sum(e.action == "ods.create_import_batch" for e in api.logs) == 1
        upload_failure(api, response, "AUTH_FORBIDDEN")
        assert await inventory(api) == ([[] for _ in range(6)], {})
        api.deliver.assert_not_awaited()
    finally:
        release.set()
        for job in (task, signal):
            if not job.done():
                job.cancel()
        await asyncio.gather(task, signal, return_exceptions=True)


async def test_upload_recheck_rollback_and_disabled_org(business):
    api = business
    await allow(api, ODS, UPLOAD)
    attempts = []

    async def post():
        response = await upload(api, api.user)
        attempts.append(response)
        return response

    await revoke_while_waiting(api, post, UPLOAD)
    await allow(api, ODS, UPLOAD)
    await api.write("UPDATE medical_institution SET status=0")
    disabled = await upload(api, api.user)
    body(disabled, 409, "ODS_INSTITUTION_UNAVAILABLE")
    await api.write("UPDATE medical_institution SET status=1")
    with fail_insert(api, "raw_import_task"):
        res = await upload(api, api.user)
        assert res.status_code == 503
    assert await inventory(api) == ([[] for _ in range(6)], {})
    assert len(api.logs) == 3
    upload_failure(api, attempts[0], "AUTH_FORBIDDEN")
    upload_failure(api, disabled, "ODS_INSTITUTION_UNAVAILABLE")
    upload_failure(api, res, "ODS_UNAVAILABLE")
    api.deliver.assert_not_awaited()


async def prepare(api, retry):
    bid, fid, tid = await admitted(api)
    complete = int(retry)
    await api.write(
        "UPDATE raw_import_batch SET status=3",
        f"UPDATE raw_file SET status=3,scan_complete={complete},failed_rows=1,total_rows=1",
        f"UPDATE raw_import_task SET status=3,scan_complete={complete},finished_at=NOW()",
    )
    async with api.db.begin() as db:
        if retry:
            await db.execute(
                insert(Sheet).values(
                    id=71,
                    file_id=fid,
                    sheet_no=1,
                    sheet_type="BUSINESS",
                    sheet_name=MARK,
                    headers=[["A"], ["B"]],
                    header_row=1,
                    header_end_row=2,
                    data_start_row=3,
                    status=3,
                    scan_complete=1,
                    total_rows=1,
                    failed_rows=1,
                )
            )
        await db.execute(
            insert(ImportErrorRow).values(
                file_id=fid,
                task_id=tid,
                sheet_id=71 if retry else None,
                row_no=3 if retry else None,
                error_level=3 if retry else 1,
                severity=1,
                error_stage="WRITE",
                error_code="ROW_WRITE_FAILED" if retry else "ODS_STORAGE_ERROR",
                error_message=MARK,
            )
        )
    return bid, fid, tid


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("admin", [True, False])
async def test_reprocess_and_conflict(business, retry, admin):
    api = business
    _, fid, tid = await prepare(api, retry)
    path = FILE + str(fid) + "/" + (RETRY if retry else RESCAN)
    headers = api.admin if admin else api.user

    async def post(expected=tid):
        return await api.client.post(
            path, headers=headers, params={"expected_latest_task_id": str(expected)}
        )

    await allow(api, ODS, REPROCESS)
    before = await inventory(api)
    if not admin:
        await revoke_while_waiting(api, post, REPROCESS)
        assert await inventory(api) == before
        api.deliver.assert_not_awaited()
        await allow(api, ODS, REPROCESS)
    code = "ODS_RETRY_UNAVAILABLE" if retry else "ODS_RESCAN_UNAVAILABLE"
    body(await post(tid + 1), 409, code)
    assert await inventory(api) == before
    res = await post()
    successor = body(res, 202)
    assert successor["task_type"] == (1 if retry else 2) and successor["parent_task_id"] == str(tid)
    assert MARK not in res.text
    sent(api, res, "ods.retry_failed_rows" if retry else "ods.rescan_file", 33 if admin else 11)
    api.deliver.assert_awaited_once_with(api.app.state.sessions, int(successor["id"]), initial=True)
    body(await post(), 409, code)
    await allow(api, ODS, VOID)
    body(
        await api.client.post(
            FILE + str(fid) + "/void", headers=headers, json={"void_reason": "x"}
        ),
        409,
        "ODS_ACTIVE_TASK",
    )
    state, files = await inventory(api)
    assert len(state[2]) == 2 and state[1][0]["voided_at"] is None and files == before[1]


@pytest.mark.parametrize("batch", [True, False])
async def test_void_recheck_and_receipt(business, batch):
    api = business
    bid, fid, _ = await admitted(api)
    path = (f"{BATCH}/{bid}" if batch else FILE + str(fid)) + "/void"

    async def post():
        return await api.client.post(path, headers=api.user, json={"void_reason": MARK})

    await allow(api, ODS, VOID)
    body(await post(), 409, "ODS_ACTIVE_TASK")
    await api.write(
        "UPDATE raw_import_task SET status=2,finished_at=NOW()", "UPDATE raw_file SET status=2"
    )
    before = await inventory(api)
    await revoke_while_waiting(api, post, VOID)
    assert await inventory(api) == before
    await allow(api, ODS, VOID)
    res = await post()
    data = body(res)
    assert data["id"] == str(bid if batch else fid) and MARK not in res.text
    sent(api, res, "ods.void_import_batch" if batch else "ods.void_file")
    state, files = await inventory(api)
    assert state[1][0]["voided_by"] == 11 and state[1][0]["void_reason"] == MARK
    assert state[0][0]["status"] == 6 and files == before[1]
    body(await post(), 409, "ODS_ALREADY_VOIDED")
    api.deliver.assert_not_awaited()


@pytest.mark.parametrize("admin", [True, False])
async def test_invalid_file_receipt(business, admin):
    api = business
    await allow(api, ODS, UPLOAD)
    before = await inventory(api)
    res = await upload(api, api.admin if admin else api.user, book=MARK.encode())
    body(res, 422, "ODS_INVALID_FILE")
    assert res.json()["files"] == [
        {"index": 0, "result": "REJECTED", "reason_code": "INVALID_FILE_SIGNATURE"}
    ]
    assert MARK not in res.text and await inventory(api) == before
    assert len(api.logs) == 1
    upload_failure(api, res, "ODS_INVALID_FILE", 33 if admin else 11)
    api.deliver.assert_not_awaited()


async def test_upload_holds_relations_until_commit(business):
    api = business
    await allow(api, ODS, UPLOAD)
    result = await locked_through_write(
        api, lambda: upload(api, api.user), "insert into raw_import_task", UPLOAD
    )
    receipt = body(result, 202)
    sent(api, result, "ods.create_import_batch")
    task = receipt["files"][0]["task_id"]
    state = await inventory(api)
    assert len(state[0][2]) == len(state[1]) == 1
    api.calls.clear()
    denied(api, await upload(api, api.user))
    assert body(await api.client.get("/ods/import-tasks/" + task, headers=api.user))["id"] == task
    assert await inventory(api) == state
    api.deliver.assert_awaited_once_with(api.app.state.sessions, int(task), initial=True)
