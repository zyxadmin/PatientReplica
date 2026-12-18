import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app

LOGIN = "/api/v1/sessions"
CURRENT = LOGIN + "/current"


def test_signing_config_is_all_or_none(monkeypatch):
    monkeypatch.setenv("JWT_ACTIVE_KID", "active")
    monkeypatch.setenv("CSRF_SECRET", "not-for-logs" * 4)
    with pytest.raises(ValidationError) as failure:
        Settings()
    assert "JWT" in str(failure.value).upper()
    assert "not-for-logs" not in str(failure.value)


def test_session_contract():
    schema = create_app().openapi()
    paths = schema["paths"]
    components = schema["components"]

    def resolve(node):
        if "$ref" not in node:
            return node
        return components["schemas"][node["$ref"].split("/")[-1]]

    def body(response):
        return resolve(response["content"]["application/json"]["schema"])

    assert LOGIN in paths and CURRENT in paths
    assert set(paths[LOGIN]) == {"post"}
    assert set(paths[CURRENT]) == {"get", "delete"}
    login, current, logout = paths[LOGIN]["post"], paths[CURRENT]["get"], paths[CURRENT]["delete"]
    assert [op["operationId"] for op in (login, current, logout)] == [
        "create_session",
        "get_current_session",
        "delete_current_session",
    ]
    assert not login.get("security")
    assert "requestBody" not in current and "requestBody" not in logout
    assert login["requestBody"]["required"]
    fields = body(login["requestBody"])
    assert (
        set(fields["properties"])
        == set(fields["required"])
        == {"username", "password", "captcha_id", "captcha_code"}
    )
    assert fields["additionalProperties"] is False
    assert fields["properties"]["captcha_id"]["format"] == "uuid"
    [required] = current["security"]
    [name] = required
    scheme = components["securitySchemes"][name]
    assert (scheme["type"], scheme["in"], scheme["name"]) == (
        "apiKey",
        "cookie",
        "__Host-pr_session",
    )
    assert any(
        p["in"] == "header" and p["name"].lower() == "x-csrf-token" for p in logout["parameters"]
    )
    for op, failures in (
        (login, {400, 401, 403, 429, 503}),
        (current, {401, 503}),
        (logout, {403}),
    ):
        for status in failures | {422, 500}:
            assert body(op["responses"][str(status)]) == components["schemas"]["ErrorResponse"]
    for op in (login, current):
        data = resolve(body(op["responses"]["200"])["properties"]["data"])
        assert (
            set(data["required"])
            == set(data["properties"])
            == {"id", "username", "real_name", "csrf_token", "expires_at"}
        )
        assert data["properties"]["id"]["type"] == "string"
        assert data["properties"]["expires_at"]["format"] == "date-time"
    assert "Set-Cookie" in login["responses"]["200"]["headers"]
    assert "Retry-After" in login["responses"]["429"]["headers"]
    assert "Set-Cookie" in logout["responses"]["204"]["headers"]
    assert "content" not in logout["responses"]["204"]


@pytest.mark.asyncio
async def test_unconfigured_login_keeps_health_available():
    from httpx import ASGITransport, AsyncClient

    app = create_app(Settings(app_env="test"))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="https://api.test") as client,
    ):
        result = await client.post(
            LOGIN,
            headers={"Origin": "https://api.test"},
            json={
                "username": "example",
                "password": "test",
                "captcha_code": "Q2M9A",
                "captcha_id": "2baa02e5-9e9d-4aa5-8255-9be1c97ed2fc",
            },
        )
        assert result.status_code == 503
        assert result.json()["code"] == "AUTH_DEPENDENCY_UNAVAILABLE"
        assert "set-cookie" not in result.headers
        assert (await client.get("/api/v1/health/live")).status_code == 200
