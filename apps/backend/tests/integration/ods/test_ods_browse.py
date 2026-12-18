"""Read a known database state independently of the asynchronous parser."""

import pytest
import pytest_asyncio
from ods_workbooks import DICT, DOMAIN, FIELDS, GROUPS, definitions
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_ods_intake import FIRST, result
from test_ods_intake import api as api
from test_ods_intake import keys as keys
from test_ods_intake import request_logs as request_logs

from app.modules.ods.model import ImportErrorRow, RawRecord, Sheet

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def loaded(api):
    receipt = result(await api.upload(FIRST), 202)
    item = receipt["files"][0]
    fid, tid = int(item["file_id"]), int(item["task_id"])
    batch = int(receipt["batch_id"])
    async with AsyncSession(api.db, expire_on_commit=False) as db, db.begin():
        sheet = Sheet(
            file_id=fid,
            sheet_no=1,
            sheet_name="短表",
            sheet_type="BUSINESS",
            data_domain=DOMAIN,
            header_row=1,
            header_end_row=2,
            data_start_row=3,
            headers=[GROUPS, FIELDS],
            header_merges=["A1:B1", "C1:D1", "G1:H1"],
            status=2,
            total_rows=3,
            success_rows=3,
            scan_complete=1,
        )
        dictionary = Sheet(
            file_id=fid,
            sheet_no=2,
            sheet_name="字段字典",
            sheet_type="DICTIONARY",
            header_row=1,
            header_end_row=1,
            data_start_row=2,
            headers=[DICT],
            header_merges=[],
            status=2,
            total_rows=10,
            success_rows=10,
            scan_complete=1,
        )
        db.add_all([sheet, dictionary])
        await db.flush()

        def record(s, n, values):
            return RawRecord(
                batch_id=batch, file_id=fid, task_id=tid, sheet_id=s.id, row_no=n, raw_data=values
            )

        db.add_all(
            record(dictionary, i, row) for i, row in enumerate(reversed(list(definitions())), 2)
        )
        for n in (3, 5, 100003):
            db.add(
                record(
                    sheet,
                    n,
                    ["0001" if n != 5 else None, "private-marker", str(n), ""] + [None] * 6,
                )
            )
        issue = ImportErrorRow(
            file_id=fid,
            task_id=tid,
            sheet_id=sheet.id,
            row_no=5,
            column_no=1,
            error_level=3,
            severity=2,
            error_stage="PARSE",
            error_code="MISSING_PATIENT_ID",
            error_message="缺少脱敏患者编号",
        )
        db.add(issue)
        await db.execute(
            text(
                "UPDATE raw_import_task SET status=2,scan_complete=1,total_rows=3,"
                "success_rows=3,started_at=NOW(),finished_at=NOW()"
            )
        )
        await db.execute(
            text(
                "UPDATE raw_file SET status=2,scan_complete=1,total_rows=3,"
                "success_rows=3,sheet_count=2"
            )
        )
        await db.execute(text("UPDATE raw_import_batch SET status=2,total_rows=3,success_rows=3"))
    api.fid = str(fid)
    api.tid = str(tid)
    api.bid = str(batch)
    api.sid = str(sheet.id)
    api.did = str(dictionary.id)
    api.issue = str(issue.id)
    return api


async def test_sheets_and_dictionary(loaded):
    a = loaded
    page = result(await a.get(f"/files/{a.fid}/sheets", page_size=1))
    assert page["total"] == 2 and [s["id"] for s in page["items"]] == [a.sid]
    second = result(await a.get(f"/files/{a.fid}/sheets", page_size=1, page=2))["items"][0]
    assert second["id"] == a.did and second["sheet_type"] == "DICTIONARY"
    detail = result(await a.get(f"/sheets/{a.sid}"))
    assert detail["headers"] == [GROUPS, FIELDS] and detail["data_domain"] == DOMAIN
    assert (detail["header_row"], detail["header_end_row"], detail["data_start_row"]) == (1, 2, 3)
    rows = result(await a.get(f"/files/{a.fid}/field-dictionary", page_size=2, page=2))
    assert rows["total"] == 10 and [(r["row_no"], r["column_no"]) for r in rows["items"]] == [
        (4, 8),
        (5, 7),
    ]
    assert rows["items"][0]["remark"] == "仅供测试"
    assert rows["items"][0]["sequence"] == "D8"


async def test_records_cursor_and_selection(loaded):
    a = loaded
    path = f"/sheets/{a.sid}/records"
    first = result(await a.get(path, column_nos=[3, 1], limit=1))
    assert first["headers"] == [GROUPS, FIELDS]
    assert set(first["header_merges"]) == {"A1:B1", "C1:D1", "G1:H1"}
    assert [(c["column_no"], c["category"], c["dictionary_row_no"]) for c in first["columns"]] == [
        (1, "基础", 11),
        (3, "观察", 9),
    ]
    assert [r["raw_data"] for r in first["items"]] == [["0001", "3"]]
    cursor = first["next_cursor"]
    assert cursor and "private-marker" not in cursor
    more = result(await a.get(path, column_nos=[1, 3], cursor=cursor))
    assert [(r["row_no"], r["raw_data"]) for r in more["items"]] == [
        (5, [None, "5"]),
        (100003, ["0001", "100003"]),
    ]
    assert more["next_cursor"] is None
    located = result(await a.get(path, start_row=5))
    assert located["items"][0]["raw_data"] == [None, "private-marker", "5", ""] + [None] * 6
    assert located["columns"][3]["category"] == "观察"
    assert result(await a.get(path, start_row=100004))["items"] == []
    result(await a.get(path, column_nos=[11]), 422)
    result(await a.get(path, cursor="private-marker"), 422)
    result(await a.get(path, cursor=cursor, column_nos=[1]), 422)
    result(await a.get(f"/sheets/{a.did}/records", cursor=cursor, column_nos=[1, 3]), 422)
    async with a.db.begin() as db:
        await db.execute(
            text("UPDATE raw_file_sheet SET updated_at=updated_at+INTERVAL 1 SECOND WHERE id=:s"),
            {"s": int(a.sid)},
        )
    assert (
        result(await a.get(path, cursor=cursor, column_nos=[1, 3]), 409)["code"]
        == "ODS_CURSOR_EXPIRED"
    )


async def test_query_issue_and_location(loaded):
    a = loaded
    filters = dict(
        batch_id=a.bid,
        file_id=a.fid,
        task_id=a.tid,
        sheet_id=a.sid,
        severity=2,
        error_level=3,
        status=0,
        error_code="MISSING_PATIENT_ID",
    )
    page = result(await a.get("/import-errors", **filters))
    assert page["total"] == 1 and page["items"][0]["id"] == a.issue
    detail = result(await a.get("/import-errors/" + a.issue))
    assert (
        detail["cell_address"] == "A5"
        and detail["sheet_name"] == "短表"
        and not detail["retryable"]
    )
    assert all(detail[key] == v for key, v in filters.items())
    for key in filters:
        other = {"status": 1, "severity": 1, "error_level": 2, "error_code": "OTHER"}.get(
            key, "999999"
        )
        assert result(await a.get("/import-errors", **(filters | {key: other})))["total"] == 0
    for path in (
        "/sheets/999999",
        "/sheets/999999/records",
        "/files/999999/sheets",
        "/files/999999/field-dictionary",
        "/import-errors/999999",
    ):
        assert result(await a.get(path), 404)["code"] == "ODS_NOT_FOUND"
