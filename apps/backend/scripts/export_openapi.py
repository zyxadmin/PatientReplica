"""Generate the admin contract without starting ASGI or opening a database."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
TARGET = BACKEND.parents[1] / "packages/contracts/admin-api/openapi.json"
METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def check_references(value: Any, document: dict[str, Any]) -> None:
    if isinstance(value, list):
        for child in value:
            check_references(child, document)
    elif isinstance(value, dict):
        if "$ref" in value:
            ref = value["$ref"]
            if not ref.startswith("#/"):
                raise ValueError(f"Non-local reference: {ref}")
            node = document
            for part in ref[2:].split("/"):
                node = node[part.replace("~1", "/").replace("~0", "~")]
        for child in value.values():
            check_references(child, document)


def check_sessions(document: dict[str, Any]) -> None:
    paths = document["paths"]
    login = paths["/api/v1/sessions"]["post"]
    current = paths["/api/v1/sessions/current"]["get"]
    logout = paths["/api/v1/sessions/current"]["delete"]
    for op, name, codes in (
        (login, "create_session", {200, 400, 401, 403, 429, 503}),
        (current, "get_current_session", {200, 401, 503}),
        (logout, "delete_current_session", {204, 403}),
    ):
        if op["operationId"] != name or any(
            str(code) not in op["responses"] for code in codes | {422, 500}
        ):
            raise ValueError(f"Incomplete session operation: {name}")
    scheme = document["components"]["securitySchemes"]["AdminSession"]
    if (scheme["type"], scheme["in"], scheme["name"]) != ("apiKey", "cookie", "__Host-pr_session"):
        raise ValueError("Expected a session Cookie")
    if current.get("security") != [{"AdminSession": []}] or login.get("security"):
        raise ValueError("Unexpected session authentication")
    if not any(p["name"] == "X-CSRF-Token" and p["in"] == "header" for p in logout["parameters"]):
        raise ValueError("Missing logout CSRF header")
    if "content" in logout["responses"]["204"]:
        raise ValueError("Logout must not have a response body")
    for op, code in ((login, "200"), (logout, "204")):
        if "Set-Cookie" not in op["responses"][code]["headers"]:
            raise ValueError("Missing Set-Cookie")
    if "Retry-After" not in login["responses"]["429"]["headers"]:
        raise ValueError("Missing login retry information")
    schemas = document["components"]["schemas"]
    for op in (login, current):
        ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        data = schemas[ref.split("/")[-1]]["properties"]["data"]["$ref"]
        fields = schemas[data.split("/")[-1]]["properties"]
        if set(fields) != {"id", "username", "real_name", "csrf_token", "expires_at"}:
            raise ValueError("Unexpected identity fields")


def check_account_writes(document: dict[str, Any]) -> None:
    paths = document["paths"]
    schemas = document["components"]["schemas"]
    for key in ("Registration", "AdminEdit", "AdminDetail"):
        if "memberships" not in schemas[key]["properties"]:
            raise ValueError(f"Missing memberships: {key}")
    filters = {p["name"] for p in paths["/api/v1/admin-users"]["get"]["parameters"]}
    if (
        not {"role_id", "department_id", "is_admin"} <= filters
        or "departments" not in schemas["AdminRow"]["properties"]
    ):
        raise ValueError("Incomplete admin directory")
    image = paths["/api/v1/registration-captchas"]["post"]
    create = paths["/api/v1/admin-users"]["post"]
    change = paths["/api/v1/admin-users/me/password"]["patch"]
    edit = paths["/api/v1/admin-users/{id}"]["patch"]
    status_change = paths["/api/v1/admin-users/{id}/status"]["patch"]
    for op, name in (
        (edit, "update_admin_user"),
        (status_change, "set_admin_user_status"),
        (image, "create_registration_captcha"),
        (create, "create_admin_user"),
        (change, "change_own_password"),
    ):
        if op["operationId"] != name or op.get("security") != [{"AdminSession": []}]:
            raise ValueError(f"Invalid protected operation: {name}")
        if not any(
            p["name"] == "X-CSRF-Token" and p["in"] == "header" and p.get("required")
            for p in op["parameters"]
        ):
            raise ValueError(f"Missing required CSRF header: {name}")
        responses = op["responses"]
        errors = {401, 403, 422, 429, 500, 503}
        if op is edit or op is status_change:
            errors.update({404, 409})
            ref = responses["200"]["content"]["application/json"]["schema"]["$ref"]
            if (
                schemas[ref.split("/")[-1]]["properties"]["data"]["$ref"]
                != "#/components/schemas/AdminDetail"
            ):
                raise ValueError(f"Invalid account change result: {name}")
        elif op is not image:
            errors.update({400, 409})
        for status in errors:
            schema = responses[str(status)]["content"]["application/json"]["schema"]
            if schema.get("$ref") != "#/components/schemas/ErrorResponse":
                raise ValueError(f"Unexpected error response: {name} {status}")
        if "Retry-After" not in responses["429"]["headers"]:
            raise ValueError(f"Missing retry information: {name}")
    empty = change["responses"]["204"]
    if "content" in empty or "Set-Cookie" not in empty["headers"]:
        raise ValueError("Password change must clear the Cookie without a body")
    for op, expected in (
        (image, {"captcha_id", "image_base64", "expires_in"}),
        (create, {"id", "username", "initial_password"}),
    ):
        response = op["responses"]["201"]
        ref = response["content"]["application/json"]["schema"]["$ref"]
        data = schemas[ref.split("/")[-1]]["properties"]["data"]["$ref"]
        fields = schemas[data.split("/")[-1]]["properties"]
        if set(fields) != expected or "Set-Cookie" in response.get("headers", {}):
            raise ValueError(f"Unexpected response: {op['operationId']}")


def check_admin_queries(document: dict[str, Any]) -> None:
    paths = document["paths"]
    for path, name in (
        ("admin-users", "list_admin_users"),
        ("admin-users/options", "list_admin_user_options"),
        ("admin-users/me", "get_my_admin_profile"),
        ("admin-users/me/permissions", "get_my_permissions"),
        ("admin-users/{id}", "get_admin_user"),
        ("operation-logs", "list_operation_logs"),
        ("operation-logs/definitions", "list_operation_log_definitions"),
        ("operation-logs/summary", "get_operation_log_summary"),
        ("operation-logs/{id}", "get_operation_log"),
    ):
        operation = paths["/api/v1/" + path]["get"]
        if operation["operationId"] != name or operation.get("security") != [{"AdminSession": []}]:
            raise ValueError(f"Invalid admin query: {name}")
        responses = operation["responses"]
        if not responses["200"]["content"]["application/json"]["schema"]:
            raise ValueError(f"Missing admin query response: {name}")
        errors = {401, 422, 500, 503}
        if path not in {"admin-users/me", "admin-users/me/permissions"}:
            errors.add(403)
        if name == "get_operation_log":
            schemas = document["components"]["schemas"]
            reason = schemas["FailureDetail"]
            fields = {"error_code", "error_message"}
            if (
                set(reason["properties"]) != fields
                or set(reason["required"]) != fields
                or reason.get("additionalProperties") is not False
                or any(reason["properties"][key]["type"] != "string" for key in fields)
            ):
                raise ValueError("Invalid failure details")
            variants = schemas["LogDetail"]["properties"]["details"]["anyOf"]
            for target in ("CreatedAdmin", "FailureDetail"):
                if {"$ref": f"#/components/schemas/{target}"} not in variants:
                    raise ValueError(f"Missing log detail type: {target}")
            if {"type": "null"} not in variants:
                raise ValueError("Missing nullable historical log details")
        if name == "get_my_permissions":
            schema = responses["200"]["content"]["application/json"]["schema"]
            schemas = document["components"]["schemas"]
            envelope = schemas[schema["$ref"].split("/")[-1]]
            data = schemas[envelope["properties"]["data"]["$ref"].split("/")[-1]]
            fields = data["properties"]
            if (
                set(fields) != {"is_admin", "permissions"}
                or set(data["required"]) != set(fields)
                or fields["is_admin"]["type"] != "boolean"
                or fields["permissions"]["type"] != "array"
                or fields["permissions"]["items"]["type"] != "string"
            ):
                raise ValueError("Invalid permissions response")
        if path.endswith("/{id}"):
            errors.add(404)
        for status in errors:
            schema = responses[str(status)]["content"]["application/json"]["schema"]
            if schema.get("$ref") != "#/components/schemas/ErrorResponse":
                raise ValueError(f"Unexpected error response: {name} {status}")


def check_institutions(document: dict[str, Any]) -> None:
    schemas = document["components"]["schemas"]
    snapshot = schemas["InstitutionSnapshot"]
    fields = {"id", "institution_code", "institution_name"}
    if set(snapshot["properties"]) != fields or set(snapshot["required"]) != fields:
        raise ValueError("Unexpected institution log fields")
    detail = schemas["LogDetail"]["properties"]
    if {"$ref": "#/components/schemas/InstitutionSnapshot"} not in detail["institution"]["anyOf"]:
        raise ValueError("Unexpected log detail type: institution")
    root = "/api/v1/medical-institutions"
    expected = {
        ("", "get"): ("list_medical_institutions", "InstitutionPage"),
        ("", "post"): ("create_medical_institution", "InstitutionDetail"),
        ("/next-code", "get"): ("preview_medical_institution_code", "InstitutionCode"),
        ("/summary", "get"): ("get_medical_institution_summary", "InstitutionSummary"),
        ("/{id}", "get"): ("get_medical_institution", "InstitutionDetail"),
        ("/{id}", "patch"): ("update_medical_institution", "InstitutionDetail"),
        ("/{id}/status", "patch"): ("set_medical_institution_status", "InstitutionDetail"),
    }
    actual = {
        (path.removeprefix(root), method)
        for path, item in document["paths"].items()
        if path == root or path.startswith(root + "/")
        for method in METHODS.intersection(item)
    }
    if actual != expected.keys():
        raise ValueError("Unexpected medical institution routes")
    for (suffix, method), (name, result) in expected.items():
        op = document["paths"][root + suffix][method]
        if op["operationId"] != name or op.get("security") != [{"AdminSession": []}]:
            raise ValueError(f"Invalid medical institution operation: {name}")
        errors = {401, 422, 500, 503}
        errors.add(403)
        if "{id}" in suffix:
            errors.add(404)
        if method != "get":
            if not any(
                p["in"] == "header" and p["name"] == "X-CSRF-Token" and p.get("required")
                for p in op.get("parameters", ())
            ):
                raise ValueError(f"Missing CSRF header: {name}")
        if suffix == "/next-code" or method == "post" or (method == "patch" and suffix == "/{id}"):
            errors.add(409)
        success = 201 if method == "post" else 200
        for status in errors | {success}:
            schema = op["responses"][str(status)]["content"]["application/json"]["schema"]
            model = f"Success_{result}_" if status == success else "ErrorResponse"
            if schema.get("$ref") != f"#/components/schemas/{model}":
                raise ValueError(f"Unexpected response: {name} {status}")


def check_ods(document: dict[str, Any]) -> None:
    """Reject incomplete management contracts before replacing the frontend input."""
    root = "/api/v1/ods"
    expected = {
        ("/institution-options", "get"): (
            "list_ods_institution_options",
            "OdsPage_OdsInstitutionOption_",
        ),
        ("/summary", "get"): ("get_ods_summary", "OdsSummary"),
        ("/import-batches", "get"): ("list_ods_import_batches", "OdsPage_BatchRow_"),
        ("/import-batches", "post"): ("create_ods_import_batch", "UploadReceipt"),
        ("/import-batches/{batch_id}", "get"): ("get_ods_import_batch", "BatchDetail"),
        ("/import-batches/{batch_id}/files", "get"): ("list_ods_batch_files", "OdsPage_FileRow_"),
        ("/import-batches/{batch_id}/void", "post"): ("void_ods_import_batch", "BatchDetail"),
        ("/files/{file_id}", "get"): ("get_ods_file", "FileDetail"),
        ("/files/{file_id}/sheets", "get"): ("list_ods_file_sheets", "OdsPage_SheetRow_"),
        ("/files/{file_id}/field-dictionary", "get"): (
            "get_ods_field_dictionary",
            "OdsPage_DictionaryEntry_",
        ),
        ("/files/{file_id}/tasks", "get"): ("list_ods_import_tasks", "OdsPage_ImportTask_"),
        ("/files/{file_id}/retry-failed-rows", "post"): ("retry_ods_failed_rows", "ImportTask"),
        ("/files/{file_id}/rescan", "post"): ("rescan_ods_file", "ImportTask"),
        ("/files/{file_id}/void", "post"): ("void_ods_file", "FileDetail"),
        ("/sheets/{sheet_id}", "get"): ("get_ods_sheet", "SheetDetail"),
        ("/sheets/{sheet_id}/records", "get"): ("list_ods_raw_records", "RecordPage"),
        ("/import-tasks/{task_id}", "get"): ("get_ods_import_task", "ImportTask"),
        ("/import-errors", "get"): ("list_ods_import_errors", "OdsPage_ImportIssue_"),
        ("/import-errors/{error_id}", "get"): ("get_ods_import_error", "IssueDetail"),
    }
    actual = {
        (path.removeprefix(root), method)
        for path, item in document["paths"].items()
        if path == root or path.startswith(root + "/")
        for method in METHODS.intersection(item)
    }
    if actual != expected.keys():
        raise ValueError("Unexpected ODS routes")
    for (path, method), (name, result) in expected.items():
        op = document["paths"][root + path][method]
        if op["operationId"] != name or op.get("security") != [{"AdminSession": []}]:
            raise ValueError(f"Invalid ODS operation: {name}")
        headers = {
            p["name"]
            for p in op.get("parameters", [])
            if p["in"] == "header" and p.get("required") and p["schema"].get("type") == "string"
        }
        success = 202 if method == "post" and result in ("UploadReceipt", "ImportTask") else 200
        models = dict.fromkeys((401, 403, 422, 500, 503), "ErrorResponse")
        models[success] = f"Success_{result}_"
        if "{" in path:
            models[404] = "ErrorResponse"
        if method == "post":
            if "X-CSRF-Token" not in headers:
                raise ValueError(f"Missing ODS CSRF header: {name}")
            models[409] = "ErrorResponse"
        if result == "RecordPage":
            models[409] = "ErrorResponse"
        if name in ("get_ods_file", "list_ods_raw_records"):
            parameters = op["parameters"]
            expected_headers = {"X-ODS-Patient-No"}
            if name == "list_ods_raw_records":
                expected_headers.add("X-ODS-File-Id")
            optional = {
                p["name"] for p in parameters if p["in"] == "header" and not p.get("required")
            }
            if optional != expected_headers:
                raise ValueError(f"Invalid patient trace headers: {name}")
            queries = {p["name"] for p in parameters if p["in"] == "query"}
            if queries != (
                {"cursor", "limit", "column_nos", "start_row"}
                if name == "list_ods_raw_records"
                else set()
            ):
                raise ValueError(f"Unexpected ODS query parameters: {name}")
            detail = document["components"]["schemas"]["FileDetail"]
            if "patient_trace" not in detail["properties"] or "patient_trace" in detail["required"]:
                raise ValueError("Missing optional patient trace")
        if result == "UploadReceipt":
            models.update({409: "UploadConflict", 413: "ErrorResponse", 422: "UploadInvalid"})
            body = op["requestBody"]
            form = body["content"]["multipart/form-data"]["schema"]
            files = form["properties"]["files"]
            if (
                "Idempotency-Key" not in headers
                or not body.get("required")
                or set(form["required"]) != {"institution_id", "files"}
                or files["type"] != "array"
                or files["items"].get("format") != "binary"
            ):
                raise ValueError("Invalid ODS file upload")
        for status, model in models.items():
            response = op["responses"][str(status)]["content"]["application/json"]
            if response["schema"].get("$ref") != f"#/components/schemas/{model}":
                raise ValueError(f"Unexpected ODS response: {name} {status}")


def check_directory(document: dict[str, Any]) -> None:
    expected = {
        ("permissions/tree", "get"): "get_permission_tree",
        ("roles/{id}/permissions", "put"): "set_role_permissions",
    }
    for model in ("department", "role"):
        root = model + "s"
        for method, verb in (("get", "list"), ("post", "create")):
            expected[root, method] = verb + "_" + (root if verb == "list" else model)
        for method, verb in (("get", "get"), ("patch", "update"), ("delete", "delete")):
            expected[root + "/{id}", method] = verb + "_" + model
    for (path, method), name in expected.items():
        op = document["paths"]["/api/v1/" + path][method]
        codes = {
            "401",
            "403",
            "422",
            "500",
            "503",
            {"post": "201", "delete": "204"}.get(method, "200"),
        }
        if "{id}" in path:
            codes.add("404")
        if method != "get":
            codes.add("409")
            if not any(p["name"] == "X-CSRF-Token" and p.get("required") for p in op["parameters"]):
                raise ValueError(f"Missing CSRF: {name}")
        if (
            op["operationId"] != name
            or op.get("security") != [{"AdminSession": []}]
            or not codes <= op["responses"].keys()
        ):
            raise ValueError(f"Invalid directory operation: {name}")


def render(document: dict[str, Any]) -> bytes:
    if not document["openapi"].startswith("3.1.") or not document["info"]["version"]:
        raise ValueError("Expected a versioned OpenAPI 3.1 document")
    paths = document["paths"]
    seen = set()
    for path, item in paths.items():
        for method in METHODS.intersection(item):
            operation_id = item[method].get("operationId")
            if not operation_id or operation_id in seen:
                raise ValueError(f"Missing or duplicate operationId: {method} {path}")
            seen.add(operation_id)

    check_references(document, document)
    check_sessions(document)
    check_account_writes(document)
    check_admin_queries(document)
    check_directory(document)
    check_institutions(document)
    check_ods(document)
    captcha = paths["/api/v1/login-captchas"]["post"]
    if captcha["operationId"] != "create_login_captcha":
        raise ValueError("Unexpected login captcha operationId")
    responses = captcha["responses"]
    if not {"201", "403", "422", "429", "500", "503"}.issubset(responses):
        raise ValueError("Incomplete login captcha responses")
    for code, header in (("201", "Set-Cookie"), ("429", "Retry-After")):
        if header not in responses[code]["headers"]:
            raise ValueError(f"Missing captcha response header: {header}")
    for name in ("live", "ready"):
        operation = paths[f"/api/v1/health/{name}"]["get"]
        if operation["operationId"] != f"health_{name}":
            raise ValueError(f"Unexpected operationId for {name}")
        codes = ("200", "500", "422", "503") if name == "ready" else ("200", "500", "422")
        for status in codes:
            content = operation["responses"][status]["content"]
            ref = content["application/json"]["schema"]["$ref"]
            schema = document["components"]["schemas"][ref.rsplit("/", 1)[1]]
            if not {"request_id", "code", "message", "data"}.issubset(schema["required"]):
                raise ValueError(f"Incomplete {name} response {status}")
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def export(document: dict[str, Any], target: Path, *, check: bool) -> int:
    payload = render(document)
    if check:
        if not target.is_file() or target.read_bytes() != payload:
            print(f"Missing or outdated contract: {target}", file=sys.stderr)
            return 1
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, delete_on_close=False) as tmp:
            tmp.write(payload)
            tmp.close()
            Path(tmp.name).replace(target)
    print(f"{target.name} SHA-256 {hashlib.sha256(payload).hexdigest()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare without writing")
    args = parser.parse_args()
    sys.path.insert(0, str(BACKEND))
    from app.main import app

    try:
        return export(app.openapi(), TARGET, check=args.check)
    except (KeyError, ValueError, OSError) as exc:
        print(f"Contract export failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
