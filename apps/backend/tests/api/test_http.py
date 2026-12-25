import asyncio
import json
from io import StringIO

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient

from app.api.dependencies import get_session_factory
from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.core.logging import logger
from app.main import create_app


@pytest.fixture
def application():
    app = create_app(Settings(app_env="test", db_connect_timeout=1))

    @app.get("/_test/{number}", operation_id="test_error")
    async def simulate(number: int):
        if number == 400:
            raise ApplicationError(400, "COMMON_INVALID_PARAMETER", "请求参数无效")
        if number == 401:
            raise HTTPException(401, "sensitive", headers={"WWW-Authenticate": "Bearer"})
        raise RuntimeError("sensitive")

    return app


@pytest_asyncio.fixture
async def client(application):
    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as session,
    ):
        yield session


pytestmark = pytest.mark.asyncio


async def test_liveness_and_unconfigured_database(client):
    live = await client.get("/api/v1/health/live")
    assert live.status_code == 200
    assert live.json() == {
        "code": "SUCCESS",
        "message": "服务运行正常",
        "data": {"status": "ok"},
        "request_id": live.headers["x-request-id"],
    }
    ready = await client.get("/api/v1/health/ready")
    assert ready.status_code == 503
    assert ready.json()["code"] == "DATABASE_UNAVAILABLE"
    assert ready.json()["data"] is None
    assert ready.headers["x-request-id"] != live.headers["x-request-id"]


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("GET", "/_test/400", 400, "COMMON_INVALID_PARAMETER"),
        ("GET", "/_test/401", 401, "AUTH_UNAUTHORIZED"),
        ("GET", "/missing/sensitive", 404, "COMMON_NOT_FOUND"),
        ("POST", "/api/v1/health/live", 405, "COMMON_METHOD_NOT_ALLOWED"),
        ("GET", "/_test/sensitive", 422, "COMMON_VALIDATION_ERROR"),
        ("GET", "/_test/500", 500, "COMMON_INTERNAL_ERROR"),
    ],
)
async def test_failure_contract_and_log_redaction(client, monkeypatch, method, path, status, code):
    stream = StringIO()
    monkeypatch.setattr(logger.handlers[0], "stream", stream)
    response = await client.request(
        method, path + "?q=sensitive", headers={"Authorization": "Bearer sensitive"}
    )
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"code", "message", "data", "request_id"}
    assert body["code"] == code
    assert body["data"] is None
    assert body["request_id"] == response.headers["x-request-id"]
    if status == 405:
        assert "GET" in response.headers["allow"]
    if status == 401:
        assert response.headers["www-authenticate"] == "Bearer"
    output = stream.getvalue()
    assert "sensitive" not in output + response.text
    record = json.loads(output.splitlines()[-1])
    assert record["request_id"] == body["request_id"]
    assert record["status_code"] == status
    assert record["duration_ms"] >= 0


async def test_validation_contract_and_production_routes(application, client):
    schema = (await client.get("/openapi.json")).json()
    error = schema["paths"]["/_test/{number}"]["get"]["responses"]["422"]
    assert error["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/ErrorResponse"
    )
    assert set(create_app().openapi()["paths"]) == {
        "/api/v1/departments",
        "/api/v1/departments/{id}",
        "/api/v1/roles",
        "/api/v1/roles/{id}",
        "/api/v1/permissions/tree",
        "/api/v1/roles/{id}/permissions",
        "/api/v1/health/live",
        "/api/v1/health/ready",
        "/api/v1/login-captchas",
        "/api/v1/sessions",
        "/api/v1/sessions/current",
        "/api/v1/registration-captchas",
        "/api/v1/admin-users",
        "/api/v1/admin-users/options",
        "/api/v1/admin-users/me",
        "/api/v1/admin-users/me/permissions",
        "/api/v1/admin-users/{id}",
        "/api/v1/admin-users/{id}/status",
        "/api/v1/admin-users/me/password",
        "/api/v1/operation-logs",
        "/api/v1/operation-logs/definitions",
        "/api/v1/operation-logs/summary",
        "/api/v1/operation-logs/{id}",
        "/api/v1/medical-institutions",
        "/api/v1/medical-institutions/next-code",
        "/api/v1/medical-institutions/summary",
        "/api/v1/medical-institutions/{id}",
        "/api/v1/medical-institutions/{id}/status",
        "/api/v1/ods/institution-options",
        "/api/v1/ods/summary",
        "/api/v1/ods/import-batches",
        "/api/v1/ods/import-batches/{batch_id}",
        "/api/v1/ods/import-batches/{batch_id}/files",
        "/api/v1/ods/import-batches/{batch_id}/void",
        "/api/v1/ods/files/{file_id}",
        "/api/v1/ods/files/{file_id}/sheets",
        "/api/v1/ods/files/{file_id}/field-dictionary",
        "/api/v1/ods/files/{file_id}/tasks",
        "/api/v1/ods/files/{file_id}/retry-failed-rows",
        "/api/v1/ods/files/{file_id}/rescan",
        "/api/v1/ods/files/{file_id}/void",
        "/api/v1/ods/sheets/{sheet_id}",
        "/api/v1/ods/sheets/{sheet_id}/records",
        "/api/v1/ods/import-tasks/{task_id}",
        "/api/v1/ods/import-errors",
        "/api/v1/ods/import-errors/{error_id}",
        "/api/v1/literature-diseases",
        "/api/v1/literature-diseases/{id}",
        "/api/v1/literature-options",
        "/api/v1/literature-counts",
        "/api/v1/literature-results",
        "/api/v1/literature-sources",
        "/api/v1/literature-sources/{id}",
        "/api/v1/literature-sources/{id}/test",
        "/api/v1/literature-sources/{id}/status",
    }


async def test_missing_captcha_configuration_keeps_health_available(client):
    response = await client.post("/api/v1/login-captchas", headers={"Origin": "http://test"})
    assert response.status_code == 503
    assert response.json()["code"] == "AUTH_DEPENDENCY_UNAVAILABLE"
    assert response.json()["data"] is None
    assert "set-cookie" not in response.headers
    assert (await client.get("/api/v1/health/live")).status_code == 200


async def test_database_timeout_does_not_break_liveness(client, application):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class DelayedSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            cancelled.set()

        async def scalar(self, statement):
            started.set()
            await asyncio.Event().wait()

    application.dependency_overrides[get_session_factory] = lambda: DelayedSession
    async with asyncio.timeout(4):
        probe = asyncio.create_task(client.get("/api/v1/health/ready"))
        await started.wait()
        assert (await client.get("/api/v1/health/live")).status_code == 200
        assert (await probe).status_code == 503
        assert cancelled.is_set()
