from app.main import create_app


def test_institution_contract():
    root = "/api/v1/medical-institutions"
    paths = create_app().openapi()["paths"]
    operations = {
        "": {"get": "list_medical_institutions", "post": "create_medical_institution"},
        "/next-code": {"get": "preview_medical_institution_code"},
        "/summary": {"get": "get_medical_institution_summary"},
        "/{id}": {"get": "get_medical_institution", "patch": "update_medical_institution"},
        "/{id}/status": {"patch": "set_medical_institution_status"},
    }
    for suffix, methods in operations.items():
        assert root + suffix in paths
        assert set(paths[root + suffix]) == set(methods)
        for method, name in methods.items():
            operation = paths[root + suffix][method]
            assert operation["operationId"] == name
            assert operation["security"] == [{"AdminSession": []}]
            codes = set(operation["responses"])
            assert {"401", "503", "201" if method == "post" else "200"} <= codes
            if "{id}" in suffix:
                assert "404" in codes
            if method != "get":
                assert {"403", "422"} <= codes
                assert any(
                    p["name"].lower() == "x-csrf-token" and p["in"] == "header" and p["required"]
                    for p in operation["parameters"]
                )
                assert "application/json" in operation["requestBody"]["content"]
            if (
                method == "post"
                or suffix == "/next-code"
                or (suffix == "/{id}" and method == "patch")
            ):
                assert "409" in codes


def test_institution_summary_contract():
    doc = create_app().openapi()
    op = doc["paths"]["/api/v1/medical-institutions/summary"]["get"]
    assert not op.get("parameters") and "requestBody" not in op
    schemas = doc["components"]["schemas"]
    responses = op["responses"]
    for status in ("401", "422", "500", "503"):
        assert responses[status]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ErrorResponse"
        }
    success = responses["200"]["content"]["application/json"]["schema"]
    envelope = schemas[success["$ref"].split("/")[-1]]
    assert "data" in envelope["required"]
    summary = schemas[envelope["properties"]["data"]["$ref"].split("/")[-1]]
    fields = {"total", "enabled_count", "disabled_count"}
    assert set(summary["required"]) == set(summary["properties"]) == fields
    for field in summary["properties"].values():
        assert field["type"] == "integer" and field["minimum"] == 0
