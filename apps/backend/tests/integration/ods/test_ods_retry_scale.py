"""Independent physical-position oracle for the small and large retry cases."""

import asyncio
import json
import os
from io import BytesIO

import pytest
from ods_broker import rabbit as rabbit
from ods_broker import transport as transport
from ods_broker import worker
from ods_interruption import admit, existing, retained
from ods_retry import accept, done, initial, reject, totals
from openpyxl import Workbook
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs
from test_ods_intake import result
from test_ods_recovery import private_broker as private_broker
from test_ods_recovery import rows, status
from test_ods_worker import expect_counts

from app.db.mysql import create_engine

pytestmark = [
    pytest.mark.mysql,
    pytest.mark.asyncio,
    pytest.mark.skipif(os.getenv("PR_TEST_ODS_STACK") != "1", reason="Private ODS stack only"),
]


COUNT = 100_000
TARGETS = {
    3,
    4,
    501,
    502,
    503,
    999,
    1002,
    1003,
    5301,
    10004,
    20005,
    30006,
    40007,
    50008,
    60009,
    70010,
    80011,
    90012,
    100001,
    100002,
}
LAST = {502, 100002}


def values(n):
    return [f"P{n:07d}", f"原值-{n:08d}", str(n % 17)]


def large_book():
    book = Workbook(write_only=True)
    tab = book.create_sheet("测试表")
    fields = ["脱敏患者编号", "测试项", "组号"]
    tab.append(["类别甲"] * 3)
    tab.append(fields)
    for n in range(3, COUNT + 3):
        tab.append(values(n))
    dictionary = book.create_sheet("字段字典")
    dictionary.append(["数据域", "类别", "字段名称", "所属工作表", "列序号"])
    for col, name in enumerate(fields, 1):
        dictionary.append(["模拟", "类别甲", name, "测试表", str(col)])
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


async def verify_positions(api, sid, owners, old, errors, closed):
    actual = {}
    # Bound response sizes independently of the web pagination and cursor implementation.
    for start in range(3, COUNT + 3, 2500):
        page = await rows(
            api,
            """SELECT row_no,id,task_id,raw_data,cell_meta FROM raw_data_record
        WHERE sheet_id=:sid AND row_no>=:lo AND row_no<:hi ORDER BY row_no""",
            sid=int(sid),
            lo=start,
            hi=start + 2500,
        )
        for n, rid, tid, data, meta in page:
            if (
                n in actual
                or tid != owners.get(n)
                or json.loads(data) != values(n)
                or meta is not None
            ):
                pytest.fail(f"Unexpected position, writer, value or metadata at row {n}")
            actual[n] = rid
    assert len(actual) == len(owners) and all(actual.get(n) == rid for n, rid in old.items())
    assert await rows(api, "SELECT COUNT(*) FROM raw_data_record") == [(len(owners) + 3,)]
    issues = await rows(
        api,
        """SELECT row_no,id,task_id,status,resolved_task_id,resolved_at,
        sheet_id,error_code,severity FROM raw_import_error ORDER BY row_no""",
    )
    assert len(issues) == 20 and {r.row_no for r in issues} == TARGETS
    for n, eid, source, state, solver, when, sheet, code, severity in issues:
        assert sheet == int(sid) and code == "ROW_WRITE_FAILED" and severity == 1
        assert source == owners[5]
        assert errors.setdefault(n, eid) == eid
        assert (state, solver) == (int(n in closed), closed.get(n))
        if n in closed:
            assert when is not None and errors.setdefault(("time", n), when) == when
        else:
            assert when is None
    print("verified positions", len(actual), "open errors", 20 - len(closed))
    return actual


async def test_single_position(api, transport):
    transport.env["ODS_BATCH_ROWS"] = "100"
    first = await initial(api, transport, extra=500)
    sid = await totals(api, first, 3, 504, 1)
    old = await existing(api, first)
    before = await status(api, first["task_id"])
    path = f"/sheets/{sid}/records"
    cursor = result(await api.get(path, limit=1))["next_cursor"]
    assert cursor and len(old[1]) == 513
    print("504 rows, 503 stored, one unresolved physical row 6")
    new = await accept(api, transport, first, 1, version=False)
    with worker(transport):
        task = await done(api, transport, new)
    expect_counts(task, 2, 1, 1, 0)
    assert task["scan_complete"] and task["progress_percent"] == 100
    await retained(api, new, old)
    added = (await existing(api, new))[1] - old[1]
    (record,) = added
    assert record[1:4] == (int(sid), 6, int(new["task_id"]))
    assert json.loads(record[4]) == ["001234", "000007", "3", "4"] + [None] * 6
    assert await rows(
        api,
        """SELECT row_no,task_id,status,resolved_task_id,resolved_at IS NOT NULL
      FROM raw_import_error WHERE severity=1""",
    ) == [(6, int(first["task_id"]), 1, int(new["task_id"]), 1)]
    assert await status(api, first["task_id"]) == before
    assert await totals(api, new, 2, 504, 0) == sid
    assert result(await api.get(path, cursor=cursor), 409)["code"] == "ODS_CURSOR_EXPIRED"


async def test_hundred_thousand(api, transport, mysql):
    assert mysql.settings.app_env == "test" and api.db.url.database == mysql.settings.mysql_database
    assert len(TARGETS) == 20 and LAST < TARGETS
    transport.env["ODS_BATCH_ROWS"] = "500"
    # Only the test DDL connection gets a larger read window for MySQL CHECK validation.
    ddl = create_engine(mysql.settings.model_copy(update={"db_connect_timeout": 60}))
    try:
        raw = await asyncio.to_thread(large_book)
        async with reject(ddl, TARGETS, prefix="P"):
            with worker(transport):
                first = await admit(api, raw)
                a = await done(api, transport, first, seconds=600)
        expect_counts(a, 3, COUNT, 99980, 20)
        sid = await totals(api, first, 3, COUNT, 20)
        owners = dict.fromkeys(set(range(3, COUNT + 3)) - TARGETS, int(first["task_id"]))
        errors = {}
        old = await verify_positions(api, sid, owners, {}, errors, {})
        async with reject(ddl, LAST, prefix="P"):
            second = await accept(api, transport, first, 20)
            with worker(transport):
                b = await done(api, transport, second, seconds=600)
        expect_counts(b, 3, 20, 18, 2)
        assert await totals(api, second, 3, COUNT, 2) == sid
        closed = dict.fromkeys(TARGETS - LAST, int(second["task_id"]))
        owners.update(closed)
        old = await verify_positions(api, sid, owners, old, errors, closed)
        third = await accept(api, transport, second, 2)
        with worker(transport):
            c = await done(api, transport, third, seconds=600)
        expect_counts(c, 2, 2, 2, 0)
        assert await totals(api, third, 2, COUNT, 0) == sid
        closed.update(dict.fromkeys(LAST, int(third["task_id"])))
        owners.update(closed)
        await verify_positions(api, sid, owners, old, errors, closed)
        for i, task in enumerate((a, b, c)):
            assert task["retry_count"] == i and task["scan_complete"]
            assert task["progress_percent"] == 100
            assert await status(api, task["id"]) == task
        assert await rows(api, "SELECT COUNT(*) FROM raw_import_task") == [(3,)]
    finally:
        await ddl.dispose()
