"""ODS write audit at the signed ASGI boundary. Real transactions, no broker."""

from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.core.logging import logger
from app.modules.operation_logs.events import DEFINITIONS, Event
from tests.integration.rbac.business_checks import (
    BATCH,
    BOOK,
    MARK,
    ODS,
    REPROCESS,
    UPLOAD,
    VOID,
    admitted,
    allow,
    inventory,
    revoke_while_waiting,
    upload,
)
from tests.integration.rbac.business_checks import business as business
from tests.integration.rbac.management_checks import fail_insert, observe
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_rbac_migration import pytestmark as marks
from tests.integration.rbac.test_s7_writes import prepare

pytestmark = [*marks, pytest.mark.asyncio]
CREATE = "ods.create_import_batch"
SCAN = "ods.rescan_file"
RETRY = "ods.retry_failed_rows"
FILE = "ods.void_file"
GROUP = "ods.void_import_batch"
ACTIONS = [CREATE, SCAN, RETRY, FILE, GROUP]
REASONS = {
    "AUTH_FORBIDDEN": "无权访问",
    "COMMON_VALIDATION_ERROR": "参数校验失败",
    "ODS_NOT_READY": "原始数据管理接口暂未开放",
    "ODS_UNAVAILABLE": "原始数据服务暂不可用",
    "ODS_NOT_FOUND": "未找到记录",
    "ODS_FILE_DUPLICATE": "文件均已存在",
    "ODS_INVALID_FILE": "未受理文件，请核对逐项结果",
    "ODS_RESCAN_UNAVAILABLE": "当前文件无法重扫，请刷新并核对任务和原件",
    "ODS_RETRY_UNAVAILABLE": "当前文件无法重试，请刷新并核对任务和原件",
    "ODS_ACTIVE_TASK": "存在等待或运行中的导入任务",
    "ODS_ALREADY_VOIDED": "目标已作废，请刷新后查看",
}


def check(api, res, action, code=None, uid=11):
    rid = res.headers["x-request-id"]
    [msg] = [e for e in api.logs if e.request_id == rid]
    assert msg.action == action and msg.operator_id == uid and msg.operator_name == "Demo"
    assert len({e.event_id for e in api.logs}) == len(api.logs)
    assert msg.success is (code is None)
    if code:
        assert res.json()["code"] == code
        assert msg.details.model_dump() == {"error_code": code, "error_message": REASONS[code]}
    else:
        assert msg.details is None
    wire = msg.model_dump_json()
    assert Event.model_validate_json(wire) == msg
    for private in (
        MARK,
        "private-marker",
        ".xlsx",
        "13900000011",
        "fixture-hash",
        api.user["Cookie"].split("=", 1)[1],
        api.user["X-CSRF-Token"],
        api.admin["X-CSRF-Token"],
        str(api.root),
    ):
        assert private not in wire
    assert not any(
        "operation_logs" in q.lower()
        and q.lstrip().lower().startswith(("insert", "update", "delete"))
        for q, _ in api.calls
    )


async def call(api, action, target=1, expected=None, headers=None):
    h = api.user if headers is None else headers
    if action == CREATE:
        return await upload(api, h)
    prefix = BATCH if action == GROUP else "/ods/files"
    path = f"{prefix}/{target}"
    if action in (FILE, GROUP):
        return await api.client.post(path + "/void", headers=h, json={"void_reason": MARK})
    params = {} if expected is None else {"expected_latest_task_id": str(expected)}
    suffix = "/rescan" if action == SCAN else "/retry-failed-rows"
    return await api.client.post(path + suffix, headers=h, params=params)


async def test_action_catalog():
    assert len(DEFINITIONS) == 38
    assert {k for k, v in DEFINITIONS.items() if not v.record_failure} == {
        "auth.login",
        "auth.logout",
    }
    assert set(ACTIONS) == {k for k in DEFINITIONS if k.startswith("ods.")}


async def test_denials_before_stream(business, monkeypatch):
    api = business
    await allow(api)
    reads = []
    original = Request.stream

    def watch(request):
        if request.url.path.endswith(BATCH):
            reads.append(True)
        return original(request)

    monkeypatch.setattr(Request, "stream", watch)
    for h, status, code in [
        ({}, 401, "AUTH_UNAUTHORIZED"),
        (api.headers(11, 6), 401, "AUTH_UNAUTHORIZED"),
        (api.user | {"Origin": "https://invalid.example"}, 403, "AUTH_ORIGIN_FORBIDDEN"),
        (api.user | {"X-CSRF-Token": "bad"}, 403, "AUTH_CSRF_INVALID"),
    ]:
        body(await upload(api, h), status, code)
    body(await api.client.get(BATCH, headers=api.user), 403, "AUTH_FORBIDDEN")
    assert not api.logs
    denied = [(action, await call(api, action)) for action in ACTIONS]
    for _, res in denied:
        body(res, 403, "AUTH_FORBIDDEN")
    assert not reads and not any("raw_" in q.lower() for q, _ in api.calls)
    api.deliver.assert_not_awaited()
    assert await inventory(api) == ([[] for _ in range(6)], {})
    assert len(api.logs) == 5
    for action, res in denied:
        check(api, res, action, "AUTH_FORBIDDEN")


async def test_validation_and_unconfigured(business):
    api = business
    await allow(api, ODS, UPLOAD, REPROCESS, VOID)
    invalid = [
        (CREATE, await api.client.post(BATCH, headers=api.user)),
        (SCAN, await call(api, SCAN, expected="bad")),
        (RETRY, await call(api, RETRY, target="bad")),
        (
            FILE,
            await api.client.post("/ods/files/1/void", headers=api.user, json={"unknown": MARK}),
        ),
        (
            GROUP,
            await api.client.post(
                BATCH + "/1/void",
                headers=api.user | {"Content-Type": "application/json"},
                content=b"{",
            ),
        ),
    ]
    for _, res in invalid:
        body(res, 422, "COMMON_VALIDATION_ERROR")
    cfg = api.app.state.settings
    api.app.state.settings = cfg.model_copy(update={"ods_storage_root": None})
    unavailable = [(action, await call(api, action)) for action in ACTIONS]
    for _, res in unavailable:
        body(res, 503, "ODS_NOT_READY")
    api.deliver.assert_not_awaited()
    assert await inventory(api) == ([[] for _ in range(6)], {})
    for action, res in invalid:
        check(api, res, action, "COMMON_VALIDATION_ERROR")
    for action, res in unavailable:
        check(api, res, action, "ODS_NOT_READY")
    assert len(api.logs) == 10


async def test_upload_outcomes(business):
    api = business
    await allow(api, ODS, UPLOAD)

    async def mixed(key, *contents):
        return await api.client.post(
            BATCH,
            headers=api.user | {"Idempotency-Key": key},
            data={"institution_id": "1", "batch_name": MARK},
            files=[("files", (MARK + str(i) + ".xlsx", data)) for i, data in enumerate(contents)],
        )

    bad = MARK.encode()
    with observe(api) as trace:
        accepted = await mixed("private-marker", BOOK, bad)
    receipt = body(accepted, 202)
    assert (receipt["accepted_count"], receipt["rejected_count"]) == (1, 1)
    check(api, accepted, CREATE)
    assert trace[-2:] == ["commit", True]
    before = await inventory(api)
    assert body(await mixed("private-marker", BOOK, bad), 202) == receipt
    assert len(api.logs) == 1
    outcomes = []
    for key, contents, status, code in [
        ("duplicate", (BOOK, BOOK), 409, "ODS_FILE_DUPLICATE"),
        ("mixed", (BOOK, bad), 422, "ODS_INVALID_FILE"),
        ("invalid", (bad, bad), 422, "ODS_INVALID_FILE"),
    ]:
        with observe(api) as trace:
            res = await mixed(key, *contents)
        body(res, status, code)
        assert len(res.json()["files"]) == 2 and MARK not in res.text
        outcomes.append((res, code, trace))
    assert await inventory(api) == before
    api.deliver.assert_awaited_once()
    for res, code, trace in outcomes:
        check(api, res, CREATE, code)
        assert trace[-2:] == ["rollback", False]
    assert len(api.logs) == 4


async def test_upload_insert_rollback(business):
    api = business
    await allow(api, ODS, UPLOAD)
    with observe(api) as trace, fail_insert(api, "raw_import_task"):
        res = await upload(api, api.user)
    body(res, 503, "ODS_UNAVAILABLE")
    assert await inventory(api) == ([[] for _ in range(6)], {})
    api.deliver.assert_not_awaited()
    check(api, res, CREATE, "ODS_UNAVAILABLE")
    assert trace[-2:] == ["rollback", False]


@pytest.mark.parametrize("action", [SCAN, RETRY, FILE, GROUP])
async def test_missing_and_revoked(business, action):
    api = business
    permission = REPROCESS if action in (SCAN, RETRY) else VOID
    await allow(api, ODS, permission)
    missing = await call(api, action, 999)
    body(missing, 404, "ODS_NOT_FOUND")
    bid, fid, tid = await prepare(api, action == RETRY)
    target = bid if action == GROUP else fid
    before = await inventory(api)
    results = []

    async def post():
        res = await call(api, action, target, tid)
        results.append(res)
        return res

    await revoke_while_waiting(api, post, permission)
    assert await inventory(api) == before
    api.deliver.assert_not_awaited()
    check(api, missing, action, "ODS_NOT_FOUND")
    check(api, results[0], action, "AUTH_FORBIDDEN")
    assert len(api.logs) == 3


@pytest.mark.parametrize("action", [SCAN, RETRY])
async def test_conflict_and_dispatch_failure(business, action):
    api = business
    _, fid, tid = await prepare(api, action == RETRY)
    await allow(api, ODS, REPROCESS)
    before = await inventory(api)
    stale = await call(api, action, fid, tid + 1)
    code = "ODS_RETRY_UNAVAILABLE" if action == RETRY else "ODS_RESCAN_UNAVAILABLE"
    body(stale, 409, code)
    assert await inventory(api) == before
    api.deliver.assert_not_awaited()
    api.deliver.side_effect = RuntimeError(MARK)
    with observe(api) as trace:
        res = await call(api, action, fid, tid)
    body(res, 500, "COMMON_INTERNAL_ERROR")
    assert MARK not in res.text
    assert len((await inventory(api))[0][2]) == 2
    api.deliver.assert_awaited_once()
    check(api, res, action)
    assert trace[-2:] == ["commit", True]
    check(api, stale, action, code)
    assert len(api.logs) == 3


@pytest.mark.parametrize("action", [FILE, GROUP])
async def test_void_outcomes(business, action):
    api = business
    bid, fid, _ = await admitted(api)
    target = bid if action == GROUP else fid
    await allow(api, ODS, VOID)
    active = await call(api, action, target)
    body(active, 409, "ODS_ACTIVE_TASK")
    await api.write(
        "UPDATE raw_import_task SET status=2,finished_at=NOW()", "UPDATE raw_file SET status=2"
    )
    before = await inventory(api)

    def stop(session):
        raise SQLAlchemyError(MARK)

    event.listen(Session, "before_commit", stop)
    try:
        with observe(api) as failed:
            rolled = await call(api, action, target)
    finally:
        event.remove(Session, "before_commit", stop)
    body(rolled, 503, "ODS_UNAVAILABLE")
    assert await inventory(api) == before
    with observe(api) as saved:
        success = await call(api, action, target)
    body(success)
    check(api, success, action)
    assert saved[-2:] == ["commit", True]
    again = await call(api, action, target)
    body(again, 409, "ODS_ALREADY_VOIDED")
    assert (await inventory(api))[0][1][0]["void_reason"] == MARK
    api.deliver.assert_not_awaited()
    check(api, active, action, "ODS_ACTIVE_TASK")
    check(api, rolled, action, "ODS_UNAVAILABLE")
    assert failed[-2:] == ["rollback", False]
    check(api, again, action, "ODS_ALREADY_VOIDED")
    assert len(api.logs) == 5


@contextmanager
def interrupted_commit(api, monkeypatch, mode):
    engine = api.db.sync_engine
    dialect = engine.dialect
    commit = dialect.do_commit
    lost = []
    blocked = []

    def interrupt(connection):
        if lost:
            return commit(connection)
        if mode == "rolled":
            dialect.do_rollback(connection)
        else:
            commit(connection)
        lost.append(True)
        raise SQLAlchemyError(MARK)

    def unavailable(conn, cursor, statement, params, ctx, many):
        if lost and mode == "unknown":
            blocked.append(True)
            raise SQLAlchemyError(MARK)

    event.listen(engine, "before_cursor_execute", unavailable)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(dialect, "do_commit", interrupt)
            yield
        assert lost == [True]
        if mode == "unknown":
            assert blocked
    finally:
        event.remove(engine, "before_cursor_execute", unavailable)


@pytest.mark.parametrize("mode", ["saved", "rolled", "unknown"])
@pytest.mark.parametrize("action", [CREATE, SCAN, RETRY])
async def test_reconcile(business, monkeypatch, action, mode):
    api = business
    await allow(api, ODS, UPLOAD, REPROCESS)
    fid, tid = 1, None
    if action != CREATE:
        _, fid, tid = await prepare(api, action == RETRY)
    prior = list(api.logs)
    before = await inventory(api)
    warning = Mock()
    monkeypatch.setattr(logger, "warning", warning)
    with interrupted_commit(api, monkeypatch, mode):
        res = await call(api, action, fid, tid)
    after = await inventory(api)
    if mode == "rolled":
        body(res, 503, "ODS_UNAVAILABLE")
        assert after == before
        api.deliver.assert_not_awaited()
        check(api, res, action, "ODS_UNAVAILABLE")
        return
    assert len(after[0][2]) == len(before[0][2]) + 1 and len(after[1]) == 1
    if mode == "saved":
        body(res, 202)
        api.deliver.assert_awaited_once()
        check(api, res, action)
    else:
        body(res, 503, "ODS_UNAVAILABLE")
        api.deliver.assert_not_awaited()
        assert api.logs == prior
        assert res.headers["x-request-id"] in str(warning.call_args_list)
        assert MARK not in str(warning.call_args_list)
    if action == CREATE:
        count = len(api.logs)
        replay = body(await upload(api, api.user), 202)
        assert replay["batch_id"] == str(after[0][0][0]["id"])
        assert len(api.logs) == count and await inventory(api) == after
        assert api.deliver.await_count == int(mode == "saved")


@pytest.mark.parametrize("action", [FILE, GROUP])
async def test_void_unknown(business, monkeypatch, action):
    api = business
    bid, fid, _ = await prepare(api, False)
    await allow(api, ODS, VOID)
    warning = Mock()
    monkeypatch.setattr(logger, "warning", warning)
    prior = list(api.logs)
    with interrupted_commit(api, monkeypatch, "lost"):
        res = await call(api, action, bid if action == GROUP else fid)
    body(res, 503, "ODS_UNAVAILABLE")
    assert (await inventory(api))[0][1][0]["voided_by"] == 11
    assert api.logs == prior
    assert res.headers["x-request-id"] in str(warning.call_args_list)
    assert MARK not in str(warning.call_args_list)


async def test_publisher_and_dispatch_errors(business, monkeypatch):
    api = business
    await allow(api, ODS, UPLOAD)
    warning = Mock()
    monkeypatch.setattr(logger, "warning", warning)

    def offline(message):
        api.logs.append(message)
        raise OSError(MARK)

    api.app.state.operation_publisher.submit = offline
    api.deliver.side_effect = RuntimeError(MARK)
    saved = await upload(api, api.user)
    body(saved, 500, "COMMON_INTERNAL_ERROR")
    check(api, saved, CREATE)
    duplicate = await upload(api, api.user, key="second")
    body(duplicate, 409, "ODS_FILE_DUPLICATE")
    assert len((await inventory(api))[0][2]) == 1
    api.deliver.assert_awaited_once()
    check(api, duplicate, CREATE, "ODS_FILE_DUPLICATE")
    assert len(api.logs) == 2
    for res in (saved, duplicate):
        assert res.headers["x-request-id"] in str(warning.call_args_list)
    assert MARK not in str(warning.call_args_list)
