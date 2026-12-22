"""Supplemental regressions for mixed cursors and interrupted dictionary import."""

import hashlib
from itertools import permutations

import pytest
from ods_trace import FILE, checked, headers, seed_file, summary
from ods_trace import seeded as seeded
from ods_trace import trace as trace
from ods_workbooks import workbook
from sqlalchemy import select
from test_ods_intake import keys as keys

from app.modules.ods import import_repository, import_service
from app.modules.ods.model import ImportErrorRow, RawFile, Sheet

pytestmark = [pytest.mark.mysql, pytest.mark.asyncio]


async def test_mixed_cursors_never_fall_back(seeded):
    c = seeded.c
    path = "/sheets/91/records"
    ordinary = checked(await c.get(path, params={"limit": 3}))["next_cursor"]
    start = (await summary(c))["sheets"][0]["first_cursor"]
    assert start and ordinary
    control = checked(await c.get(path, params={"cursor": ordinary}))
    assert control["items"][0]["row_no"] == 50
    observations = []
    for pair in permutations([start, ordinary]):
        for h in ({}, headers(), {FILE: "17"}, headers(fid=17)):
            seeded.sql.clear()
            response = await c.get(path, headers=h, params=[("cursor", v) for v in pair])
            read = any("raw_data_record" in sql for sql, _ in seeded.sql)
            observations.append((response.status_code, read))
    assert observations == [(422, False)] * 8
    assert checked(await c.get(path, params={"cursor": ordinary})) == control


@pytest.mark.parametrize("fault", ["dictionary", "mapping"])
async def test_unscanned_sheet_reason(trace, monkeypatch, mysql, fault):
    state = trace.c._transport.app.state
    root = state.settings.ods_storage_root
    payload = workbook(defect="mapping" if fault == "mapping" else None)
    (root / "17.xlsx").write_bytes(payload)
    async with trace.db.begin() as db:
        await seed_file(db, 17, 15, 1, status=0, digest=hashlib.sha256(payload).hexdigest())
        await db.execute(
            RawFile.__table__.update().where(RawFile.id == 17).values(file_size=len(payload))
        )
    monkeypatch.setenv("ODS_STORAGE_ROOT", str(root))
    cfg = import_service.ImportSettings()
    assert cfg.database_url() == mysql.settings.database_url() and cfg.ods_storage_root == root
    if fault == "dictionary":
        # Exercise the existing array CHECK on one dictionary row. No change to the schema.
        write = import_repository.write

        async def bad_dictionary_row(db, rows):
            return await write(
                db, [{**row, "raw_data": {}} if row["row_no"] == 3 else row for row in rows]
            )

        monkeypatch.setattr(import_repository, "write", bad_dictionary_row)
    await import_service.run(17)
    async with trace.sessions() as db:
        tab = await db.scalar(select(Sheet).where(Sheet.sheet_type == "BUSINESS"))
        assert tab.status == 4 and not tab.scan_complete
        problem = (await db.scalars(select(ImportErrorRow))).one()
        if fault == "dictionary":
            assert problem.sheet_id != tab.id and problem.error_code == "ROW_WRITE_FAILED"
        else:
            assert problem.sheet_id == tab.id and problem.error_code == "INVALID_LAYOUT"
    # Read the original recovery recommendation without starting dispatch or a worker.
    monkeypatch.setattr(
        state, "settings", state.settings.model_copy(update={"ods_dispatch_enabled": True})
    )
    file = checked(await trace.c.get("/files/17", headers=headers("001234")))
    t = file["patient_trace"]
    (sheet,) = t["sheets"]
    assert not t["complete"] and t["warnings"] and not sheet["queryable"]
    assert sheet["matched_count"] is None and sheet["first_cursor"] is None
    if fault == "dictionary":
        assert file["recommended_action"] == "RESCAN"
        assert "结构异常" not in sheet["reason"]
        assert "扫描" in sheet["reason"] or "未就绪" in sheet["reason"]
    else:
        assert file["action_block_reason"] == "STRUCTURE_ERROR"
        assert "结构" in sheet["reason"] or "映射" in sheet["reason"]
