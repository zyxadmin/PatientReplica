"""Published query contracts and exact response field sets."""

from app.main import create_app

BASE = "/api/v1/admin-users"
CHOICE = {"id", "username", "real_name"}
ROW = CHOICE | {
    "departments",
    "is_admin",
    "version",
    "phone",
    "email",
    "status",
    "created_by",
    "created_by_name",
    "created_at",
}
DETAIL = ROW | {"updated_at", "password_updated_at", "memberships"}
PAGING = {"page", "page_size", "status"}
FILTERS = PAGING | {
    "department_id",
    "role_id",
    "is_admin",
    "username",
    "real_name",
    "phone",
    "email",
    "created_by",
    "created_at_start",
    "created_at_end",
    "sort_by",
    "sort_order",
}


def test_admin_query_contract():
    doc = create_app().openapi()
    schemas = doc["components"]["schemas"]

    def resolve(node):
        return schemas[node["$ref"].split("/")[-1]] if "$ref" in node else node

    for suffix, operation, names, fields in [
        ("", "list_admin_users", FILTERS, ROW),
        ("/options", "list_admin_user_options", PAGING | {"keyword"}, CHOICE),
        ("/{id}", "get_admin_user", {"id"}, DETAIL),
    ]:
        op = doc["paths"][BASE + suffix]["get"]
        assert op["operationId"] == operation
        assert op["security"] == [{"AdminSession": []}]
        assert "requestBody" not in op
        params = {p["name"]: p for p in op["parameters"]}
        assert set(params) == names
        responses = op["responses"]
        errors = {401, 422, 500, 503}
        if suffix == "/{id}":
            errors.add(404)
            assert params["id"]["in"] == "path" and params["id"]["required"]
            assert params["id"]["schema"]["type"] == "string"
        else:
            assert all(p["in"] == "query" and not p["required"] for p in params.values())
            assert params["page"]["schema"]["default"] == 1
            assert params["page"]["schema"]["minimum"] == 1
            size = params["page_size"]["schema"]
            assert (size["default"], size["minimum"], size["maximum"]) == (10, 1, 20)
        for status in errors:
            error = responses[str(status)]["content"]["application/json"]["schema"]
            assert resolve(error) == schemas["ErrorResponse"]
        body = resolve(responses["200"]["content"]["application/json"]["schema"])
        data = resolve(body["properties"]["data"])
        if suffix != "/{id}":
            assert set(data["properties"]) == {"items", "page", "page_size", "total"}
            data = resolve(data["properties"]["items"]["items"])
        assert set(data["properties"]) == fields
        assert data["properties"]["id"]["type"] == "string"
