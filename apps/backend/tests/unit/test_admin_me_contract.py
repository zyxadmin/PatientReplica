from app.main import create_app


def test_admin_me_contract():
    doc = create_app().openapi()
    path = doc["paths"]["/api/v1/admin-users/me"]
    assert set(path) == {"get"}
    op = path["get"]
    assert op["operationId"] == "get_my_admin_profile"
    assert op["security"] == [{"AdminSession": []}]
    assert not op.get("parameters") and "requestBody" not in op

    def resolve(node):
        return doc["components"]["schemas"][node["$ref"].split("/")[-1]]

    responses = op["responses"]
    for status in ("401", "422", "500", "503"):
        schema = responses[status]["content"]["application/json"]["schema"]
        assert schema["$ref"] == "#/components/schemas/ErrorResponse"
    assert "Set-Cookie" not in responses["200"].get("headers", {})
    body = resolve(responses["200"]["content"]["application/json"]["schema"])
    profile = resolve(body["properties"]["data"])
    fields = profile["properties"]
    assert (
        set(fields)
        == set(profile["required"])
        == {
            "id",
            "username",
            "real_name",
            "phone",
            "email",
            "status",
            "created_at",
            "password_updated_at",
        }
    )
    for field in ("id", "username", "real_name", "phone"):
        assert fields[field]["type"] == "string"
    assert fields["status"]["type"] == "integer"
    assert {x["type"] for x in fields["email"]["anyOf"]} == {"string", "null"}
    for field in ("created_at", "password_updated_at"):
        assert fields[field]["format"] == "date-time"
