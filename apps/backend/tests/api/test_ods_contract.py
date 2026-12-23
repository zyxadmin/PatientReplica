"""ODS public contract, independent of the eventual Excel reader and database."""

import json
import logging
import re
from copy import deepcopy
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient
from kombu import Producer

from app.api.dependencies import SESSION_COOKIE
from app.core.config import Settings
from app.core.logging import JsonFormatter, logger
from app.main import create_app
from app.modules.admin_users import repository
from app.modules.auth.service import Authentication
from app.modules.auth.tokens import Principal
from scripts.export_openapi import render

ROOT = "/api/v1/ods"
UPLOAD = "create_ods_import_batch"
RECORDS = "list_ods_raw_records"
LIST = "list_ods_import_batches"
ERRORS = "list_ods_import_errors"
OPS = {
    "list_ods_institution_options": ("get", "/institution-options", 200),
    "get_ods_summary": ("get", "/summary", 200),
    LIST: ("get", "/import-batches", 200),
    UPLOAD: ("post", "/import-batches", 202),
    "get_ods_import_batch": ("get", "/import-batches/{batch_id}", 200),
    "list_ods_batch_files": ("get", "/import-batches/{batch_id}/files", 200),
    "void_ods_import_batch": ("post", "/import-batches/{batch_id}/void", 200),
    "get_ods_file": ("get", "/files/{file_id}", 200),
    "list_ods_file_sheets": ("get", "/files/{file_id}/sheets", 200),
    "get_ods_field_dictionary": ("get", "/files/{file_id}/field-dictionary", 200),
    "list_ods_import_tasks": ("get", "/files/{file_id}/tasks", 200),
    "retry_ods_failed_rows": ("post", "/files/{file_id}/retry-failed-rows", 202),
    "rescan_ods_file": ("post", "/files/{file_id}/rescan", 202),
    "void_ods_file": ("post", "/files/{file_id}/void", 200),
    "get_ods_sheet": ("get", "/sheets/{sheet_id}", 200),
    RECORDS: ("get", "/sheets/{sheet_id}/records", 200),
    "get_ods_import_task": ("get", "/import-tasks/{task_id}", 200),
    ERRORS: ("get", "/import-errors", 200),
    "get_ods_import_error": ("get", "/import-errors/{error_id}", 200),
}
PAGED = {
    LIST,
    "list_ods_batch_files",
    "list_ods_file_sheets",
    "list_ods_import_tasks",
    "get_ods_field_dictionary",
    ERRORS,
}


@pytest.fixture(scope="module")
def doc():
    return create_app().openapi()


def operation(doc, name):
    method, path, _ = OPS[name]
    assert ROOT + path in doc["paths"], name
    return doc["paths"][ROOT + path][method]


def resolve(doc, node):
    if "$ref" in node:
        return doc["components"]["schemas"][node["$ref"].split("/")[-1]]
    return node


def response(doc, name, status):
    content = operation(doc, name)["responses"][str(status)]["content"]
    return resolve(doc, content["application/json"]["schema"])


def examples(doc, name, status):
    published = json.loads(render(doc))
    assert operation(published, name) == operation(doc, name)
    content = operation(published, name)["responses"][str(status)]["content"]
    return {k: v["value"] for k, v in content["application/json"]["examples"].items()}


def fields(doc, node, required):
    model = resolve(doc, node)
    assert model["type"] == "object"
    assert set(required.split()) <= set(model["required"])
    return model["properties"]


def data(doc, name):
    envelope = response(doc, name, OPS[name][2])
    props = fields(doc, envelope, "code message data request_id")
    assert props["code"]["const"] == "SUCCESS"
    assert props["request_id"]["type"] == props["message"]["type"] == "string"
    return resolve(doc, props["data"])


def item(doc, array):
    assert array["type"] == "array"
    return resolve(doc, array["items"])


def nullable(doc, node):
    variants = [resolve(doc, n) for n in node["anyOf"]]
    assert len(variants) == 2 and sum(n.get("type") == "null" for n in variants) == 1
    return next(n for n in variants if n.get("type") != "null")


def params(doc, name, location):
    return {p["name"]: p for p in operation(doc, name).get("parameters", []) if p["in"] == location}


def test_all_operations_and_security(doc):
    actual = {
        (method, path, op["operationId"])
        for path, methods in doc["paths"].items()
        if path.startswith(ROOT + "/")
        for method, op in methods.items()
    }
    assert actual == {(m, ROOT + path, name) for name, (m, path, _) in OPS.items()}
    for name, (method, path, success) in OPS.items():
        op = operation(doc, name)
        assert op["security"] == [{"AdminSession": []}]
        assert {s for s in op["responses"] if s.startswith("2")} == {str(success)}
        assert data(doc, name)["type"] == "object"
        errors = {401, 403, 422, 500, 503}
        ids = params(doc, name, "path")
        assert set(ids) == set(re.findall(r"{(\w+)}", path))
        for param in ids.values():
            assert param["required"] and param["schema"]["type"] == "string"
            errors.add(404)
        if method == "post":
            errors.update({403, 409})
            csrf = params(doc, name, "header")["X-CSRF-Token"]
            assert csrf["required"] and csrf["schema"]["type"] == "string"
            if name != UPLOAD and not path.endswith("/void"):
                assert "requestBody" not in op
        else:
            assert "requestBody" not in op
        if name == UPLOAD:
            errors.add(413)
        if name == RECORDS:
            errors.add(409)
        for code in errors:
            error = response(doc, name, code)
            if name != UPLOAD or code not in (409, 422):
                assert error == doc["components"]["schemas"]["ErrorResponse"]


def test_upload_and_mixed_outcomes(doc):
    header = params(doc, UPLOAD, "header")["Idempotency-Key"]
    assert header["required"] and header["schema"]["type"] == "string"
    body = operation(doc, UPLOAD)["requestBody"]
    assert body["required"] and set(body["content"]) == {"multipart/form-data"}
    form = resolve(doc, body["content"]["multipart/form-data"]["schema"])
    assert set(form["required"]) == {"institution_id", "files"}
    props = fields(doc, form, "institution_id files")
    assert set(props) == {
        "institution_id",
        "files",
        "batch_name",
        "remark",
        "data_start_date",
        "data_end_date",
    }
    assert props["institution_id"]["type"] == "string"
    assert props["files"]["minItems"] >= 1
    description = props["files"]["description"].lower()
    assert ".xlsx" in description and not re.search(r"\.xls\b", description)
    for name in ("get_ods_file", "list_ods_batch_files"):
        model = data(doc, name)
        if name == "list_ods_batch_files":
            model = item(doc, fields(doc, model, "items")["items"])
        assert set(fields(doc, model, "file_type")["file_type"]["enum"]) == {"XLS", "XLSX"}
    file = item(doc, props["files"])
    assert file["type"] == "string" and file["format"] == "binary"
    for key in ("data_start_date", "data_end_date"):
        assert nullable(doc, props[key])["format"] == "date"
    result = fields(
        doc,
        data(doc, UPLOAD),
        "batch_id batch_no accepted_count duplicate_count rejected_count files",
    )
    assert result["batch_id"]["type"] == "string"
    for key in ("accepted_count", "duplicate_count", "rejected_count"):
        assert result[key]["type"] == "integer" and result[key]["minimum"] == 0

    def outcomes(files, expected):
        union = item(doc, files)
        variants = [fields(doc, branch, "index result") for branch in union["oneOf"]]
        assert {v["result"]["const"] for v in variants} == expected
        for branch in union["oneOf"]:
            props = fields(doc, branch, "index result")
            assert props["index"]["type"] == "integer" and props["index"]["minimum"] == 0
            keys = {
                "ACCEPTED": "file_id task_id",
                "DUPLICATE": "existing_batch_id existing_file_id",
                "REJECTED": "reason_code",
            }[props["result"]["const"]]
            fields(doc, branch, keys)
            assert all(props[key]["type"] == "string" for key in keys.split())

    outcomes(result["files"], {"ACCEPTED", "DUPLICATE", "REJECTED"})
    for status in (409, 422):
        error = response(doc, UPLOAD, status)
        files = fields(doc, error, "code message data request_id")
        assert files["data"]["type"] == "null" and "files" not in error["required"]
        assert all(files[k]["type"] == "string" for k in ("code", "message", "request_id"))
        if status == 409:
            duplicate = fields(
                doc, item(doc, files["files"]), "index result existing_batch_id existing_file_id"
            )
            assert duplicate["result"]["const"] == "DUPLICATE"
            assert duplicate["index"]["type"] == "integer" and duplicate["index"]["minimum"] == 0
            assert duplicate["existing_batch_id"]["type"] == "string"
            assert duplicate["existing_file_id"]["type"] == "string"
        else:
            outcomes(files["files"], {"DUPLICATE", "REJECTED"})


def test_no_batch_response_examples(doc):
    # Check the actual published response examples, including result order and old IDs.
    def duplicate(index, file_id):
        return dict(
            index=index, result="DUPLICATE", existing_batch_id="12", existing_file_id=file_id
        )

    def rejected(index):
        return dict(index=index, result="REJECTED", reason_code="EMPTY_FILE")

    scenarios = {
        409: {
            "all_duplicate": ("ODS_FILE_DUPLICATE", [duplicate(0, "13"), duplicate(1, "14")]),
            "key_conflict": ("ODS_IDEMPOTENCY_CONFLICT", None),
        },
        422: {
            "all_invalid": ("ODS_INVALID_FILE", [rejected(0), rejected(1)]),
            "mixed_no_acceptance": ("ODS_INVALID_FILE", [duplicate(0, "13"), rejected(1)]),
            "invalid_parameter": ("COMMON_VALIDATION_ERROR", None),
        },
    }
    for status, expected in scenarios.items():
        published = examples(doc, UPLOAD, status)
        assert published.keys() == expected.keys()
        for label, (code, files) in expected.items():
            body = published[label]
            assert body["code"] == code and body["data"] is None
            assert body["message"] and body["request_id"]
            if files is None:
                assert "files" not in body
            else:
                assert body["files"] == files


def test_filters_paging_and_ids(doc):
    for name in PAGED:
        query = params(doc, name, "query")
        assert all(not param["required"] for param in query.values())
        page = query["page"]["schema"]
        size = query["page_size"]["schema"]
        assert (page["default"], page["minimum"]) == (1, 1)
        assert (size["default"], size["minimum"], size["maximum"]) == (20, 1, 100)
        result = fields(doc, data(doc, name), "items total page page_size")
        assert all(result[k]["type"] == "integer" for k in ("page", "page_size", "total"))
        assert item(doc, result["items"])["type"] == "object"
    batches = params(doc, LIST, "query")
    assert set(batches) == set(
        "page page_size batch_no batch_name institution_id status "
        "data_start_date data_end_date created_at_start created_at_end".split()
    )
    assert nullable(doc, batches["institution_id"]["schema"])["type"] == "string"
    for key in ("data_start_date", "data_end_date", "created_at_start", "created_at_end"):
        assert nullable(doc, batches[key]["schema"])["format"] == (
            "date" if key.startswith("data_") else "date-time"
        )
    errors = params(doc, ERRORS, "query")
    assert (
        set("batch_id file_id sheet_id task_id error_level severity error_code status".split())
        <= errors.keys()
    )
    for key in ("batch_id", "file_id", "sheet_id", "task_id"):
        assert nullable(doc, errors[key]["schema"])["type"] == "string"
    records = params(doc, RECORDS, "query")
    assert set(records) == {"limit", "cursor", "start_row", "column_nos"}
    assert all(not p["required"] for p in records.values())
    assert nullable(doc, records["cursor"]["schema"])["type"] == "string"
    assert nullable(doc, records["start_row"]["schema"])["minimum"] == 1
    assert item(doc, nullable(doc, records["column_nos"]["schema"]))["minimum"] == 1


def test_read_models_and_actions(doc):
    def check(name, keys, *, page=False):
        model = data(doc, name)
        if page:
            model = item(doc, model["properties"]["items"])
        props = fields(doc, model, keys)
        for key, shape in props.items():
            if key == "id" or key.endswith("_id"):
                value = nullable(doc, shape) if "anyOf" in shape else shape
                assert value["type"] == "string"
        assert not {"file_path", "active_hash", "celery_task_id", "idempotency_key"} & props.keys()
        return props

    totals = "total_rows success_rows failed_rows"
    summary = check(
        "get_ods_summary",
        f"institution_count batch_count file_count business_sheet_count {totals} "
        "warning_count running_task_count waiting_task_count updated_at",
    )
    assert all(
        shape["type"] == "integer" and shape["minimum"] == 0
        for key, shape in summary.items()
        if key != "updated_at"
    )
    assert summary["updated_at"]["format"] == "date-time"
    for name in (LIST, "get_ods_import_batch", "void_ods_import_batch"):
        batch = check(
            name,
            f"id batch_no batch_name institution_id institution_name status file_count {totals} "
            "data_start_date data_end_date created_at",
            page=name == LIST,
        )
        assert set(resolve(doc, batch["status"])["enum"]) == set(range(7))
        assert batch["id"]["type"] == batch["institution_id"]["type"] == "string"
        assert nullable(doc, batch["batch_name"])["type"] == "string"
        for key in ("data_start_date", "data_end_date"):
            assert nullable(doc, batch[key])["format"] == "date"

    def processing(props):
        assert props["id"]["type"] == "string"
        assert set(resolve(doc, props["status"])["enum"]) == set(range(6))
        assert props["scan_complete"]["type"] == "boolean"

    for name in ("list_ods_batch_files", "get_ods_file", "void_ods_file"):
        file = check(
            name,
            "id batch_id file_name file_type file_size sheet_count status "
            f"scan_complete voided_at {totals}",
            page=name == "list_ods_batch_files",
        )
        processing(file)
        assert nullable(doc, file["voided_at"])["format"] == "date-time"
    for name in ("void_ods_file", "void_ods_import_batch"):
        body = operation(doc, name)["requestBody"]
        assert body["required"]
        reason = fields(doc, body["content"]["application/json"]["schema"], "void_reason")[
            "void_reason"
        ]
        assert (reason["type"], reason["minLength"], reason["maxLength"]) == ("string", 1, 255)
    for name in (
        "get_ods_import_task",
        "list_ods_import_tasks",
        "retry_ods_failed_rows",
        "rescan_ods_file",
    ):
        task = check(
            name,
            f"id file_id task_type status {totals} processed_rows progress_percent "
            "current_sheet_name scan_complete started_at finished_at",
            page=name == "list_ods_import_tasks",
        )
        processing(task)
        assert set(resolve(doc, task["task_type"])["enum"]) == {0, 1, 2}
        assert nullable(doc, task["total_rows"])["type"] == "integer"
        progress = nullable(doc, task["progress_percent"])
        assert progress["type"] == "number" and (progress["minimum"], progress["maximum"]) == (
            0,
            100,
        )
        for key in ("started_at", "finished_at"):
            assert nullable(doc, task[key])["format"] == "date-time"
    for name in (ERRORS, "get_ods_import_error"):
        error = check(
            name,
            "id batch_id file_id task_id sheet_id row_no column_no severity error_level "
            "error_code error_message error_stage status retryable",
            page=name == ERRORS,
        )
        assert set(resolve(doc, error["severity"])["enum"]) == {1, 2}
        assert error["retryable"]["type"] == "boolean"
        assert not {"raw_data", "cell_meta"} & error.keys()
        for key in ("row_no", "column_no"):
            assert nullable(doc, error[key])["minimum"] == 1
    assert nullable(doc, error["cell_address"])["type"] == "string"
    for name in ("list_ods_file_sheets", "get_ods_sheet"):
        sheet = check(
            name,
            f"id file_id sheet_no sheet_name sheet_type data_domain scan_complete status {totals}",
            page=name == "list_ods_file_sheets",
        )
        processing(sheet)
        assert set(resolve(doc, sheet["sheet_type"])["enum"]) == {
            "DICTIONARY",
            "BUSINESS",
            "UNKNOWN",
        }
        assert nullable(doc, sheet["data_domain"])["type"] == "string"
    for key in ("header_row", "header_end_row", "data_start_row"):
        assert nullable(doc, sheet[key])["minimum"] == 1
    assert nullable(doc, item(doc, item(doc, nullable(doc, sheet["headers"]))))["type"] == "string"
    assert item(doc, nullable(doc, sheet["header_merges"]))["type"] == "string"
    check(
        "get_ods_field_dictionary",
        "row_no sheet_name data_domain category field_name column_no "
        "priority data_type unit remark",
        page=True,
    )


def test_record_arrays_preserve_order_and_blanks(doc):
    records = fields(
        doc,
        data(doc, RECORDS),
        "sheet_id sheet_name data_domain headers header_merges columns items next_cursor",
    )
    assert records["sheet_id"]["type"] == "string"
    assert nullable(doc, records["next_cursor"])["type"] == "string"
    assert nullable(doc, item(doc, item(doc, records["headers"])))["type"] == "string"
    assert item(doc, records["header_merges"])["type"] == "string"
    column = fields(doc, item(doc, records["columns"]), "column_no category field_name")
    assert column["column_no"]["minimum"] == 1
    row = fields(doc, item(doc, records["items"]), "id row_no raw_data")
    assert row["id"]["type"] == "string" and row["row_no"]["minimum"] == 1
    assert nullable(doc, item(doc, row["raw_data"]))["type"] == "string"


def test_non_contiguous_projection_example(doc):
    # Duplicate names cannot identify a column. Request order differs from source order.
    query = params(doc, RECORDS, "query")["column_nos"]
    assert query["examples"]["projection"]["value"] == [3, 1]
    assert query.get("style", "form") == "form" and query.get("explode", True)
    body = examples(doc, RECORDS, 200)["projection"]
    assert body["code"] == "SUCCESS" and body["request_id"] and body["message"]
    page = body["data"]
    assert page["sheet_id"] == "41" and page["next_cursor"] is None
    assert page["headers"] == [
        ["评估", None, None, "基础标识"],
        ["评分", "备注", "评分", "脱敏患者编号"],
    ]
    assert page["header_merges"] == ["A1:C1"]
    assert [(c["column_no"], c["category"], c["field_name"]) for c in page["columns"]] == [
        (1, "评估", "评分"),
        (3, "评估", "评分"),
    ]
    assert [(r["row_no"], r["raw_data"]) for r in page["items"]] == [
        (3, ["001", None]),
        (4, ["", "3.20"]),
    ]


@pytest.mark.parametrize("change", ["missing", "renamed", "anonymous", "csrf", "media", "response"])
def test_export_rejects_damaged_ods_contract(doc, change):
    broken = deepcopy(doc)
    op = operation(broken, UPLOAD)
    if change == "missing":
        del broken["paths"][ROOT + "/summary"]
    elif change == "renamed":
        op["operationId"] = "unknown_upload"
    elif change == "anonymous":
        op["security"] = []
    elif change == "csrf":
        params(broken, UPLOAD, "header")["X-CSRF-Token"]["required"] = False
    elif change == "media":
        op["requestBody"]["content"].clear()
    else:
        op["responses"]["202"] = op["responses"]["500"]
    render(doc)
    with pytest.raises((KeyError, ValueError)):
        render(broken)


@pytest.fixture
def ods_app(monkeypatch, tmp_path):
    # Exercise the real auth dependencies; isolate credential and account lookups.
    app = create_app()
    settings = Settings(app_env="test").model_copy(update={"trusted_origins": ("https://test",)})
    user = Principal(1, 1, "test-session", 4102444800)
    keys = Mock(verify=Mock(return_value=user), csrf=Mock(return_value="test-csrf"))
    account = SimpleNamespace(id=1, real_name="Demo", status=1, password_version=1, is_admin=True)
    lookup = AsyncMock(return_value=account)
    monkeypatch.setattr(repository, "get_by_id", lookup)
    session = AsyncMock()
    session.__aenter__.return_value = session
    sessions = Mock(return_value=session)
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.auth = Authentication(settings, keys, sessions, Mock(), "", Mock())
    app.state.operation_publisher = Mock()
    app.state.expected_failures = []
    publish = Mock(side_effect=AssertionError("An unavailable operation cannot send messages"))
    monkeypatch.setattr(Producer, "publish", publish)
    monkeypatch.chdir(tmp_path)
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    monkeypatch.setattr(logger, "handlers", [handler])
    monkeypatch.setattr(logger, "level", logging.INFO)
    yield app, account, lookup
    assert not list(tmp_path.iterdir())
    assert "private-marker" not in stream.getvalue()
    calls = app.state.operation_publisher.submit.call_args_list
    expected = app.state.expected_failures
    assert len(calls) == len(expected)
    for call, (rid, action, code, message) in zip(calls, expected, strict=True):
        (item,) = call.args
        assert item.request_id == rid and item.action == action and not item.success
        assert item.operator_id == 1 and item.operator_name == "Demo"
        assert item.details.model_dump() == {"error_code": code, "error_message": message}
        assert "private-marker" not in item.model_dump_json()
    publish.assert_not_called()
    sessions.begin.assert_not_called()
    assert not session.method_calls
    assert all(call[0] in ("__aenter__", "__aexit__") for call in session.mock_calls)


def assert_failure(response, status, code):
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) == {"code", "data", "message", "request_id"}
    assert body["code"] == code and body["data"] is None
    assert body["request_id"] == response.headers["x-request-id"]
    assert "private-marker" not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("name", OPS)
async def test_declared_only_operations(ods_app, name):
    """Keep the full unavailable contract while ODS storage is not configured."""
    app, account, lookup = ods_app
    method, path, _ = OPS[name]
    url = ROOT + re.sub(r"{\w+}", "1", path)
    payload = {}
    if name == UPLOAD:
        payload = {
            "data": {"institution_id": "1"},
            "files": [("files", ("a.xlsx", b"private-marker")), ("files", ("b.xlsx", b"data"))],
            "headers": {"Idempotency-Key": "ods-contract-sample-001"},
        }
    elif path.endswith("/void"):
        payload = {"json": {"void_reason": "private-marker"}}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:

        async def send():
            return await client.request(method, url, **payload)

        assert_failure(await send(), 401, "AUTH_UNAUTHORIZED")
        lookup.assert_not_awaited()
        client.cookies.set(SESSION_COOKIE, "sample")
        if method == "post":
            client.headers["Origin"] = "https://test"
            assert_failure(await send(), 403, "AUTH_CSRF_INVALID")
            client.headers["X-CSRF-Token"] = "test-csrf"
            client.headers["Origin"] = "https://untrusted.example"
            assert_failure(await send(), 403, "AUTH_ORIGIN_FORBIDDEN")
            client.headers["Origin"] = "https://test"
        account.status = 0
        assert_failure(await send(), 401, "AUTH_UNAUTHORIZED")
        account.status = 1
        account.password_version = 2
        assert_failure(await send(), 401, "AUTH_UNAUTHORIZED")
        account.password_version = 1
        lookup.reset_mock()
        if path == "/institution-options":
            # Missing purpose is invalid even without a storage root.
            assert_failure(await send(), 422, "COMMON_VALIDATION_ERROR")
        else:
            unavailable = await send()
            assert_failure(unavailable, 503, "ODS_NOT_READY")
            if method == "post":
                action = {
                    UPLOAD: "ods.create_import_batch",
                    "rescan_ods_file": "ods.rescan_file",
                    "retry_ods_failed_rows": "ods.retry_failed_rows",
                    "void_ods_file": "ods.void_file",
                    "void_ods_import_batch": "ods.void_import_batch",
                }[name]
                app.state.expected_failures.append(
                    (
                        unavailable.headers["x-request-id"],
                        action,
                        "ODS_NOT_READY",
                        "原始数据管理接口暂未开放",
                    )
                )
        lookup.assert_awaited_once_with(app.state.sessions.return_value, 1)


@pytest.mark.asyncio
async def test_configured_upload_auth_precedes_body(ods_app, tmp_path):
    app, account, _ = ods_app
    app.state.settings = Settings(app_env="test", ods_storage_root=tmp_path).model_copy(
        update={"trusted_origins": ("https://test",)}
    )
    app.state.auth.settings = app.state.settings
    reads = []

    async def stream():
        reads.append(True)
        yield b"private-marker"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        client.headers.update(
            {
                "Origin": "https://test",
                "Idempotency-Key": "safe-probe",
                "Content-Type": "multipart/form-data; boundary=probe",
            }
        )

        async def send():
            return await client.post(ROOT + "/import-batches", content=stream())

        assert_failure(await send(), 401, "AUTH_UNAUTHORIZED")
        client.cookies.set(SESSION_COOKIE, "sample")
        assert_failure(await send(), 403, "AUTH_CSRF_INVALID")
        client.headers["X-CSRF-Token"] = "test-csrf"
        account.status = 0
        assert_failure(await send(), 401, "AUTH_UNAUTHORIZED")
        assert not reads


@pytest.mark.asyncio
async def test_ods_validation_redacts_input(ods_app):
    app, _, _ = ods_app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        client.cookies.set(SESSION_COOKIE, "sample")
        for path in (
            "/import-batches?page_size=101",
            "/sheets/1/records?start_row=0",
            "/files/private-marker",
        ):
            assert_failure(await client.get(ROOT + path), 422, "COMMON_VALIDATION_ERROR")
        client.headers.update({"Origin": "https://test", "X-CSRF-Token": "test-csrf"})
        for body in ({"void_reason": "  "}, {"void_reason": "a", "who": "private-marker"}):
            response = await client.post(ROOT + "/files/1/void", json=body)
            assert_failure(response, 422, "COMMON_VALIDATION_ERROR")
            app.state.expected_failures.append(
                (
                    response.headers["x-request-id"],
                    "ods.void_file",
                    "COMMON_VALIDATION_ERROR",
                    "参数校验失败",
                )
            )
        missing_key = await client.post(
            ROOT + "/import-batches",
            data={"institution_id": "1"},
            files={"files": ("a.xlsx", b"private-marker")},
        )
        assert_failure(missing_key, 422, "COMMON_VALIDATION_ERROR")
        app.state.expected_failures.append(
            (
                missing_key.headers["x-request-id"],
                "ods.create_import_batch",
                "COMMON_VALIDATION_ERROR",
                "参数校验失败",
            )
        )
