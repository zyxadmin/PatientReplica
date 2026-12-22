"""Drive type 1 independently of the new API and verify partial writes with a second session."""

import asyncio
from io import BytesIO
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from ods_broker import QUEUE, TASK
from ods_interruption import existing, retained
from openpyxl import Workbook
from sqlalchemy import text
from test_ods_recovery import rows, status
from test_ods_worker import expect_counts, markers


async def seed(api, entry, count, *, sent=True):
    assert api.db.url.host == "127.0.0.1" and api.db.url.database.startswith("test_")
    tid = int(entry["task_id"])
    mid = uuid4().hex
    async with api.db.begin() as db:
        assert await db.scalar(text("SELECT DATABASE()")) == api.db.url.database
        assert await db.scalar(text("SELECT COUNT(open_row_no) FROM raw_import_error")) == count
        updated = await db.execute(
            text("""UPDATE raw_file SET status=0 WHERE
               scan_complete=1 AND status=3 AND failed_rows=:count AND id=:fid"""),
            dict(count=count, fid=int(entry["file_id"])),
        )
        assert updated.rowcount == 1
        await db.execute(text("UPDATE raw_import_batch SET status=1"))
        job = await db.execute(
            text("""INSERT INTO raw_import_task
          (file_id,task_type,parent_task_id,celery_task_id,triggered_by,
          total_rows,retry_count,dispatch_attempts,last_confirmed_at,next_dispatch_at)
          SELECT file_id,1,id,:mid,2,:count,1,:sent,
          IF(:sent=1,UTC_TIMESTAMP(6),NULL),
          IF(:sent=1,UTC_TIMESTAMP(6)+INTERVAL 5 MINUTE,UTC_TIMESTAMP(6))
          FROM raw_import_task WHERE id=:tid AND status=3 AND scan_complete=1"""),
            dict(mid=mid, count=count, sent=int(sent), tid=tid),
        )
        assert job.rowcount == 1
    return dict(entry, task_id=str(job.lastrowid)), mid


def deliver(stack, new, mid):
    stack.client.send_task(
        TASK, args=[new["task_id"]], task_id=mid, queue=QUEUE, ignore_result=True
    )


async def reached(stack, root, tid):
    for _ in range(600):
        if (root / "seen").exists():
            return
        if list(stack.work.glob(f"finished-{tid}-*")):
            pytest.fail("Worker finished type 1 before the requested transaction boundary")
        await asyncio.sleep(0.05)
    pytest.fail("No retry transaction boundary observed")


async def after_delivery(api, stack, new, *, copies=1):
    tid = new["task_id"]
    await markers(stack, f"finished-{tid}-SUCCESS-*", copies)
    job = await status(api, tid)
    assert job["status"] >= 2, "Worker returned without executing type 1"
    assert job["finished_at"] and job["task_type"] == 1
    return job


async def repaired(api, new, old, expected):
    await retained(api, new, old)
    changes = (await existing(api, new))[1] - old[1]
    assert len(changes) == len(expected)
    assert {r[2]: r[3] for r in changes} == expected
    errors = await rows(
        api,
        """SELECT row_no,resolved_task_id,resolved_at IS NOT NULL
        FROM raw_import_error WHERE severity=1 AND file_id=:fid AND status=1""",
        fid=int(new["file_id"]),
    )
    assert sorted(errors) == sorted((n, t, 1) for n, t in expected.items())
    assert await rows(
        api,
        """SELECT COUNT(*),COUNT(open_row_no) FROM raw_import_error
        WHERE file_id=:fid AND severity=1""",
        fid=int(new["file_id"]),
    ) == [(len(expected), 0)]
    current = await status(api, new["task_id"])
    count = list(expected.values()).count(int(new["task_id"]))
    expect_counts(current, 2, count, count, 0)
    assert current["scan_complete"] and current["progress_percent"] == 100


def formula_book(*, same_row=False):
    book = Workbook()
    names = ["甲表", "乙表"]
    fields = ["脱敏患者编号", "分值", "计算"]
    dictionary = book.create_sheet("字段字典")
    dictionary.append(["数据域", "类别", "字段名称", "所属工作表", "列序号"])
    for index, name in enumerate(names):
        sheet = book.create_sheet(name) if index else book.active
        sheet.title = name
        sheet.append(["组"] * 3)
        sheet.append(fields)
        for n in range(3, 4 if same_row else 7):
            target = same_row or (not index and n == 6) or (index and n == 5)
            sheet.append(["001234" if target else f"id-{index}-{n}", str(n), f"=B{n}+1"])
        if same_row:
            sheet["B3"] = str(30 + index)
        for col, field in enumerate(fields, 1):
            dictionary.append(["模拟", "组", field, name, str(col)])
    raw = BytesIO()
    book.save(raw)
    if same_row:
        return raw.getvalue()
    output = BytesIO()
    with ZipFile(raw) as source, ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            body = source.read(name)
            if name in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet3.xml"):
                root = ET.fromstring(body)
                for cell in root.findall(".//{*}c"):
                    formula = cell.find("{*}f")
                    if formula is not None:
                        formula.attrib.update(t="shared", si="7")
                        if cell.attrib["r"] == "C3":
                            formula.set("ref", "C3:C6")
                        else:
                            formula.text = None
                body = ET.tostring(root, encoding="utf-8")
            dest.writestr(name, body)
    return output.getvalue()
