from base64 import urlsafe_b64encode

import pytest
from sqlalchemy import insert

from app.main import create_app
from app.modules.ods.model import ImportErrorRow, RawRecord, Sheet
from tests.integration.rbac.business_checks import (
    BATCH,
    MARK,
    ODS,
    RECORD,
    UPLOAD,
    admitted,
    allow,
    denied,
    locked_through_write,
    revoke_while_waiting,
    sent,
)
from tests.integration.rbac.business_checks import business as business
from tests.integration.rbac.test_access_contract import MI, PREFIX, VIEW
from tests.integration.rbac.test_access_http import api as api
from tests.integration.rbac.test_access_http import body
from tests.integration.rbac.test_access_http import isolated as isolated
from tests.integration.rbac.test_access_http import seeded as seeded
from tests.integration.rbac.test_admin_changes import rows
from tests.integration.rbac.test_rbac_migration import pytestmark as marks

pytestmark = [*marks, pytest.mark.asyncio]
CREATE = "medical_institutions.create"
UPDATE = "medical_institutions.update"
STATUS = "medical_institutions.change_status"
NEXT = MI + "/next-code"
OPTIONS = "/ods/institution-options"
PATIENT = "X-ODS-Patient-No"
ENCODED = urlsafe_b64encode(MARK.encode()).decode().rstrip("=")
DATA = {"institution_name": "Example", "institution_type": 1}


async def test_options_contract():
    doc = create_app().openapi()
    op = doc["paths"][PREFIX + OPTIONS]["get"]
    assert op["security"] == [{"AdminSession": []}]
    assert {"200", "401", "403", "422", "503"} <= op["responses"].keys()
    params = {p["name"]: p for p in op["parameters"]}
    assert {"purpose", "institution_name", "page", "page_size"} <= params.keys()
    assert params["purpose"]["required"] and set(params["purpose"]["schema"]["enum"]) == {
        "upload",
        "filter",
    }

    def model(ref):
        return doc["components"]["schemas"][ref["$ref"].split("/")[-1]]["properties"]

    result = model(op["responses"]["200"]["content"]["application/json"]["schema"])
    page = model(result["data"])
    assert set(model(page["items"]["items"])) == {"id", "institution_name"}


async def test_only_create_and_only_view(api):
    await allow(api, CREATE)
    preview = body(await api.client.get(NEXT, headers=api.user))
    assert preview == {"institution_code": "MI000002"}
    res = await api.client.post(MI, headers=api.user, json=DATA | {"status": 0})
    info = body(res, 201)
    assert info["status"] == 0 and info["institution_code"] == preview["institution_code"]
    sent(api, res, CREATE)
    for path in (MI, MI + "/1", MI + "/summary"):
        api.calls.clear()
        denied(api, await api.client.get(path, headers=api.user), "medical_institution")
    await allow(api, VIEW)
    body(await api.client.get(MI, headers=api.user))
    for method, path, data in [
        ("GET", NEXT, None),
        ("POST", MI, DATA),
        ("PATCH", MI + "/1", {"remark": "No"}),
        ("PATCH", MI + "/1/status", {"status": 0}),
    ]:
        api.calls.clear()
        denied(
            api,
            await api.client.request(method, path, json=data, headers=api.user),
            "medical_institution",
        )


async def test_edit_and_status(api):
    await allow(api, VIEW, UPDATE)
    res = await api.client.patch(MI + "/1", headers=api.user, json={"remark": "New"})
    assert body(res)["remark"] == "New"
    sent(api, res, UPDATE)
    assert (
        await api.client.patch(MI + "/1", headers=api.user, json={"status": 0})
    ).status_code == 422
    api.calls.clear()
    denied(
        api,
        await api.client.patch(MI + "/1/status", headers=api.user, json={"status": 0}),
        "medical_institution",
    )
    await allow(api, VIEW, STATUS)
    api.calls.clear()
    denied(
        api,
        await api.client.patch(MI + "/1", headers=api.user, json={"remark": "X"}),
        "medical_institution",
    )
    for status, action in [(0, "disable"), (1, "enable")]:
        res = await api.client.patch(MI + "/1/status", headers=api.user, json={"status": status})
        assert body(res)["status"] == status
        sent(api, res, "medical_institutions." + action)
        if not status:
            await allow(api, VIEW, UPDATE, STATUS)
            body(
                await api.client.patch(MI + "/1", headers=api.user, json={"remark": "X"}),
                409,
                "INSTITUTION_DISABLED",
            )
    assert body(await api.client.get(MI + "/1", headers=api.user))["remark"] == "New"


@pytest.mark.parametrize(
    ("code", "method", "suffix", "payload"),
    [
        (CREATE, "POST", "", DATA),
        (UPDATE, "PATCH", "/1", {"remark": "Never"}),
        (STATUS, "PATCH", "/1/status", {"status": 0}),
    ],
)
async def test_institution_recheck(api, code, method, suffix, payload):
    before = await rows(api, "SELECT * FROM medical_institution")
    await allow(api, VIEW, code)
    await revoke_while_waiting(
        api, lambda: api.client.request(method, MI + suffix, headers=api.user, json=payload), code
    )
    assert await rows(api, "SELECT * FROM medical_institution") == before


async def test_limited_options(business):
    api = business
    await api.write("""INSERT INTO medical_institution
    (id,institution_code,institution_name,institution_type,status,remark)
    VALUES(2,'MI000002','Demo old',1,0,'SYNTH_PRIVATE'),(3,'MI000003','Other',1,1,NULL)""")

    async def options(purpose, **params):
        return await api.client.get(
            OPTIONS, params={"purpose": purpose, **params}, headers=api.user
        )

    for codes, purpose in [
        ([], "filter"),
        ([VIEW], "upload"),
        ([VIEW], "filter"),
        ([ODS], "upload"),
    ]:
        await allow(api, *codes)
        denied(api, await options(purpose), "medical_institution")
    await allow(api, ODS)
    page = body(await options("filter", institution_name="Demo"))
    assert page["total"] == 2
    assert sorted(page["items"], key=lambda item: item["id"]) == [
        {"id": "1", "institution_name": "Demo"},
        {"id": "2", "institution_name": "Demo old"},
    ]
    await allow(api, ODS, UPLOAD)
    page = body(await options("upload"))
    assert page["total"] == 2 and {i["id"] for i in page["items"]} == {"1", "3"}
    assert all(set(i) == {"id", "institution_name"} for i in page["items"])
    assert body(await options("upload", page_size=1, page=2))["items"] == page["items"][1:]
    assert (await options("other")).status_code == 422
    body(await api.client.get(MI, headers=api.user), 403, "AUTH_FORBIDDEN")


async def sample(api):
    bid, fid, tid = await admitted(api)
    await api.write(
        "UPDATE raw_import_batch SET status=2",
        "UPDATE raw_file SET sheet_count=2,status=2,scan_complete=1,total_rows=2,success_rows=2",
        "UPDATE raw_import_task SET status=2,scan_complete=1,finished_at=NOW(),"
        "current_sheet_name='SYNTH_PRIVATE'",
    )
    async with api.db.begin() as db:
        for sid, kind, head in [
            (71, "BUSINESS", [[MARK, "Group"], ["脱敏患者编号", MARK]]),
            (72, "DICTIONARY", [["字段名称", "所属工作表", "列序号", "数据域"]]),
        ]:
            await db.execute(
                insert(Sheet).values(
                    id=sid,
                    file_id=fid,
                    sheet_no=sid - 70,
                    sheet_type=kind,
                    sheet_name=MARK + kind,
                    data_domain=MARK,
                    headers=head,
                    header_row=1,
                    header_end_row=len(head),
                    data_start_row=len(head) + 1,
                    header_merges=[],
                    status=2,
                    scan_complete=1,
                    total_rows=2,
                    success_rows=2,
                )
            )
        for sid, n, values in [
            (71, 3, [MARK, "A"]),
            (71, 4, [MARK, "B"]),
            (72, 2, [MARK, MARK + "BUSINESS", "2", MARK]),
        ]:
            await db.execute(
                insert(RawRecord).values(
                    file_id=fid, batch_id=bid, task_id=tid, sheet_id=sid, row_no=n, raw_data=values
                )
            )
        await db.execute(
            insert(ImportErrorRow).values(
                id=81,
                file_id=fid,
                task_id=tid,
                sheet_id=71,
                error_level=3,
                severity=2,
                error_stage="READ",
                row_no=3,
                column_no=1,
                error_message=MARK,
                error_code="ODS_READ_ERROR",
            )
        )
    return f"{BATCH}/{bid}", f"/ods/files/{fid}", f"/ods/import-tasks/{tid}", str(fid)


async def test_overview_and_raw(business):
    api = business
    batch, file, task, _ = await sample(api)
    assert body(await api.client.get("/ods/summary", headers=api.admin))["batch_count"] == 1
    await api.write(
        "UPDATE raw_file SET void_reason='SYNTH_PRIVATE', voided_at=NOW(), voided_by=33",
        "UPDATE raw_import_batch SET status=6,file_count=0",
    )
    assert body(await api.client.get("/ods/summary", headers=api.admin))["batch_count"] == 0
    paths = [
        "/ods/summary",
        BATCH,
        batch,
        batch + "/files",
        file,
        file + "/sheets",
        file + "/tasks",
        task,
        "/ods/import-errors",
        "/ods/import-errors/81",
    ]
    raw = [file + "/field-dictionary", "/ods/sheets/71", "/ods/sheets/71/records"]
    for path in paths + raw:
        api.calls.clear()
        denied(api, await api.client.get(path, headers=api.empty))
    for path in paths[1:] + raw:
        response = await api.client.get(path, headers=api.admin)
        body(response)
        assert MARK in response.text
    await allow(api, ODS)
    for path in paths:
        api.calls.clear()
        res = await api.client.get(path, headers=api.user)
        data = body(res)
        assert "no-store" in res.headers["cache-control"]
        assert MARK not in res.text and "脱敏患者编号" not in res.text
        assert not data.get("patient_trace")
        assert not any("raw_data_record" in q.lower() for q, _ in api.calls)
        assert not any(
            key in res.text
            for key in ('"raw_data"', '"headers"', '"first_cursor"', '"matched_total"')
        )
        if "items" in data:
            assert data["items"] and data["total"] == len(data["items"])
        elif path == "/ods/summary":
            assert data["batch_count"] == 0
        else:
            assert data["id"] == path.split("/")[-1]
    for path in raw:
        api.calls.clear()
        denied(api, await api.client.get(path, headers=api.user))
    await allow(api, ODS, RECORD)
    for path in raw:
        res = await api.client.get(path, headers=api.user)
        body(res)
        assert MARK in res.text


@pytest.mark.parametrize("admin", [True, False])
async def test_patient_headers_and_cursor(business, admin):
    api = business
    _, file, _, fid = await sample(api)
    records = "/ods/sheets/71/records"

    async def get(path, values, **params):
        actor = api.admin if admin else api.user
        headers = [*actor.items(), *((PATIENT, v) for v in values)]
        if path == records:
            headers.append(("X-ODS-File-Id", fid))
        api.calls.clear()
        return await api.client.get(path, headers=headers, params=params)

    await allow(api, ODS)
    assert not body(await get(file, [])).get("patient_trace")
    if not admin:
        for values in [[""], ["!"], [ENCODED, ENCODED], [ENCODED]]:
            denied(api, await get(file, values))
    await allow(api, ODS, RECORD)
    for values in [[""], ["!"], [ENCODED, ENCODED]]:
        body(await get(file, values), 422, "COMMON_VALIDATION_ERROR")
    trace = body(await get(file, [ENCODED]))["patient_trace"]
    assert trace["matched_total"] == 2
    cursor = trace["sheets"][0]["first_cursor"]
    page = body(await get(records, [ENCODED], cursor=cursor, limit=1))
    assert page["items"][0]["raw_data"] == [MARK, "A"]
    token = page["next_cursor"]
    assert token and token != cursor
    body(await get(records, [], cursor=token), 422, "COMMON_VALIDATION_ERROR")
    body(await get(records, [ENCODED, ENCODED], cursor=token), 422, "COMMON_VALIDATION_ERROR")
    assert body(await get(records, [ENCODED], cursor=token, limit=1))["items"][0]["raw_data"] == [
        MARK,
        "B",
    ]
    await allow(api, ODS)
    if not admin:
        denied(api, await get(records, [ENCODED], cursor=token))


async def test_name_filter_cannot_probe_hidden_text(business):
    api = business
    await sample(api)

    async def find(headers, value):
        return await api.client.get(BATCH, headers=headers, params={"batch_name": value})

    for name, total in [(MARK, 1), ("no-match", 0)]:
        assert body(await find(api.admin, name))["total"] == total
    await allow(api, ODS)
    for name in (MARK, "no-match"):
        api.calls.clear()
        denied(api, await find(api.user, name))
    await allow(api, ODS, RECORD)
    for name, total in [(MARK, 1), ("no-match", 0)]:
        assert body(await find(api.user, name))["total"] == total


async def test_institution_holds_relations_until_commit(api):
    await allow(api, VIEW, UPDATE)

    async def change():
        return await api.client.patch(MI + "/1", headers=api.user, json={"remark": "Accepted"})

    result = await locked_through_write(api, change, "update medical_institution", UPDATE)
    assert body(result)["remark"] == "Accepted"
    sent(api, result, UPDATE)
    api.calls.clear()
    denied(api, await change(), "medical_institution")
    assert body(await api.client.get(MI + "/1", headers=api.user))["remark"] == "Accepted"
