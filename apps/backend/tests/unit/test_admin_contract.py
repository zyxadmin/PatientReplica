from app.main import create_app


def test_protected_account_contract():
    doc = create_app().openapi()
    paths = doc["paths"]
    schemas = doc["components"]["schemas"]

    def resolve(node):
        if "$ref" in node:
            return schemas[node["$ref"].split("/")[-1]]
        return node

    def body(entry):
        return resolve(entry["content"]["application/json"]["schema"])

    def operation(path, method, op_id, errors):
        methods = {method, "get"} if path == "/api/v1/admin-users" else {method}
        assert path in paths and set(paths[path]) == methods
        op = paths[path][method]
        assert op["operationId"] == op_id
        assert op["security"] == [{"AdminSession": []}]
        assert any(
            p["in"] == "header" and p["name"].lower() == "x-csrf-token" for p in op["parameters"]
        )
        for status in errors | {401, 403, 422, 429, 500, 503}:
            assert body(op["responses"][str(status)]) == schemas["ErrorResponse"]
        assert "Retry-After" in op["responses"]["429"]["headers"]
        return op

    image = operation("/api/v1/registration-captchas", "post", "create_registration_captcha", set())
    create = operation("/api/v1/admin-users", "post", "create_admin_user", {400, 409})
    change = operation(
        "/api/v1/admin-users/me/password", "patch", "change_own_password", {400, 409}
    )
    assert set(paths["/api/v1/admin-users/{id}"]) == {"get", "patch"}
    assert set(paths["/api/v1/admin-users/{id}/status"]) == {"patch"}
    assert "requestBody" not in image
    for op, names, optional in [
        (
            create,
            {"username", "real_name", "phone", "captcha_id", "captcha_code"},
            {"email", "is_admin", "memberships"},
        ),
        (change, {"current_password", "new_password"}, set()),
    ]:
        assert op["requestBody"]["required"]
        model = body(op["requestBody"])
        assert model["additionalProperties"] is False
        assert set(model["required"]) == names
        assert set(model["properties"]) == names | optional
    for op, fields in [
        (image, {"captcha_id", "image_base64", "expires_in"}),
        (create, {"id", "username", "initial_password"}),
    ]:
        response = op["responses"]["201"]
        assert "Set-Cookie" not in response.get("headers", {})
        data = resolve(body(response)["properties"]["data"])
        assert set(data["required"]) == set(data["properties"]) == fields
        if op is create:
            assert data["properties"]["id"]["type"] == "string"
    empty = change["responses"]["204"]
    assert "content" not in empty and "Set-Cookie" in empty["headers"]
    log_paths = {
        "/api/v1/operation-logs" + suffix for suffix in ("", "/definitions", "/summary", "/{id}")
    }
    for path in log_paths:
        assert set(paths[path]) == {"get"}
        assert paths[path]["get"]["security"] == [{"AdminSession": []}]
    assert set(paths["/api/v1/admin-users/me/permissions"]) == {"get"}
    # test_institution_contract independently checks all methods on these exact paths.
    institution_paths = {
        "/api/v1/medical-institutions" + suffix
        for suffix in ("", "/next-code", "/summary", "/{id}", "/{id}/status")
    }
    # Only these 19 operations leave the original count. An extra method must still fail.
    ods_paths = {
        "/api/v1/ods/" + suffix
        for suffix in (
            "institution-options",
            "summary",
            "import-batches",
            "import-batches/{batch_id}",
            "import-batches/{batch_id}/files",
            "import-batches/{batch_id}/void",
            "files/{file_id}",
            "files/{file_id}/sheets",
            "files/{file_id}/field-dictionary",
            "files/{file_id}/tasks",
            "files/{file_id}/retry-failed-rows",
            "files/{file_id}/rescan",
            "files/{file_id}/void",
            "sheets/{sheet_id}",
            "sheets/{sheet_id}/records",
            "import-tasks/{task_id}",
            "import-errors",
            "import-errors/{error_id}",
        )
    }
    for path in ods_paths:
        if path == "/api/v1/ods/import-batches":
            assert set(paths[path]) == {"get", "post"}
        elif path.endswith(("/void", "/retry-failed-rows", "/rescan")):
            assert set(paths[path]) == {"post"}
        else:
            assert set(paths[path]) == {"get"}
    assert (
        sum(
            len(set(item) & {"get", "post", "patch", "put", "delete", "head", "options", "trace"})
            for path, item in paths.items()
            if path not in log_paths
            and path not in institution_paths
            and path not in ods_paths
            and path
            not in {
                "/api/v1/literature-options",
                "/api/v1/literature-counts",
                "/api/v1/literature-results",
                "/api/v1/literature-sources",
                "/api/v1/literature-sources/{id}",
                "/api/v1/literature-sources/{id}/test",
                "/api/v1/literature-sources/{id}/status",
                "/api/v1/literature-diseases",
                "/api/v1/literature-diseases/{id}",
            }
        )
        == 28
    )
