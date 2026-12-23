import asyncio
import base64
import socket
from contextlib import asynccontextmanager
from io import BytesIO
from uuid import UUID

import httpx
import pytest
import uvicorn

from app.integrations.redis_guard import RedisGuard
from app.main import create_app
from app.modules.auth import captcha

ORIGIN = "https://admin.example.test"
PATH = "/api/v1/login-captchas"
pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def client_for(config):
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
    ):
        yield client


def check_error(response, status, code):
    assert response.status_code == status
    data = response.json()
    assert data["code"] == code and data["data"] is None
    assert data["request_id"] == response.headers["x-request-id"]
    assert "set-cookie" not in response.headers
    assert "no-store" in response.headers["cache-control"]


async def test_login_cookie_image_and_binding(redis_db, config, monkeypatch, capsys):
    from PIL import Image

    # Capture the actual text sent to the real renderer, never expose answers via HTTP.
    drawn = []
    render = captcha.render_png
    codes = iter(("Q7Z3A", "M9F2V", "R3J8T", "B5K6D"))

    def pixels(data):
        payload = base64.b64decode(data["image_base64"], validate=True)
        assert payload == drawn[-1][1]
        with Image.open(BytesIO(payload)) as image:
            assert image.format == "PNG"
            return image.convert("RGB").tobytes()

    def capture(code):
        payload = render(code)
        drawn.append((code, payload))
        return payload

    monkeypatch.setattr(captcha, "render_png", capture)
    monkeypatch.setattr(captcha, "generate_code", lambda: next(codes))
    async with client_for(config) as client:
        first = await client.post(PATH, headers={"Origin": ORIGIN})
        assert first.status_code == 201
        assert "no-store" in first.headers["cache-control"]
        assert first.json()["request_id"] == first.headers["x-request-id"]
        assert first.json()["code"] == "SUCCESS"
        data = first.json()["data"]
        assert set(data) == {"captcha_id", "expires_in", "image_base64"}
        UUID(data["captcha_id"])
        assert data["expires_in"] == 120
        [(code, _)] = drawn
        assert code == "Q7Z3A"
        first_pixels = pixels(data)
        [cookie] = first.cookies.jar
        assert cookie.name != "__Host-pr_session" and cookie.secure and not cookie.domain_specified
        assert len(cookie.value) >= 32 and cookie.path == "/"
        header = first.headers["set-cookie"].lower()
        assert "httponly" in header and "samesite=strict" in header and "max-age=120" in header
        assert cookie.value not in first.text
        assert code not in first.text.replace(data["image_base64"], "")
        guard = RedisGuard(redis_db, config)
        assert await guard.consume("login", cookie.value, data["captcha_id"], "Q7Z3A")
        second = await client.post(PATH, headers={"Referer": ORIGIN + "/login"})
        assert second.status_code == 201
        assert second.cookies.get(cookie.name) == cookie.value
        new_id = second.json()["data"]["captcha_id"]
        assert new_id != data["captcha_id"]
        assert drawn[1][0] == "M9F2V"
        assert pixels(second.json()["data"]) != first_pixels
        assert not await guard.consume("login", cookie.value, data["captcha_id"], code)
        assert await guard.consume("login", cookie.value, new_id, "M9F2V")
        # Refresh an unused challenge as well, without changing this browser's binding.
        third = await client.post(PATH, headers={"Origin": ORIGIN})
        assert third.status_code == 201
        assert third.cookies.get(cookie.name) == cookie.value
        assert drawn[2][0] == "R3J8T"
        fourth = await client.post(PATH, headers={"Origin": ORIGIN})
        assert fourth.status_code == 201
        assert fourth.cookies.get(cookie.name) == cookie.value
        assert not await guard.consume(
            "login", cookie.value, third.json()["data"]["captcha_id"], "R3J8T"
        )
        assert await guard.consume(
            "login", cookie.value, fourth.json()["data"]["captcha_id"], "B5K6D"
        )
        assert len(await redis_db.keys("*:rate:*")) == 2
        logs = capsys.readouterr()
        assert code not in logs.out + logs.err and cookie.value not in logs.out + logs.err


async def test_bad_origin_and_forged_host_do_not_issue(redis_db, config):
    async with client_for(config) as client:
        for headers in (
            {},
            {"Origin": "null"},
            {"Origin": ORIGIN + ".invalid", "Referer": ORIGIN},
            {"Origin": "https://bad.example", "Host": "bad.example"},
            {"Referer": ORIGIN + ".invalid/login"},
        ):
            response = await client.post(PATH, headers=headers)
            check_error(response, 403, "AUTH_ORIGIN_FORBIDDEN")
        assert not await redis_db.keys("*:captcha:login:*")


async def test_binding_limit_and_new_browser(redis_db, config):
    async with client_for(config) as client:
        for _ in range(10):
            assert (await client.post(PATH, headers={"Origin": ORIGIN})).status_code == 201
        blocked = await client.post(PATH, headers={"Origin": ORIGIN})
        check_error(blocked, 429, "COMMON_RATE_LIMITED")
        assert 1 <= int(blocked.headers["retry-after"]) <= 60
        client.cookies.clear()
        assert (await client.post(PATH, headers={"Origin": ORIGIN})).status_code == 201


async def test_source_limit_even_with_cookie_churn_and_forwarded_headers(redis_db, config):
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.10", 1010)),
            base_url=ORIGIN,
        ) as client,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("198.51.100.11", 1010)),
            base_url=ORIGIN,
        ) as other,
    ):
        for index in range(61):
            client.cookies.clear()
            response = await client.post(
                PATH, headers={"Origin": ORIGIN, "X-Forwarded-For": f"192.0.2.{index + 1}"}
            )
            if index < 60:
                assert response.status_code == 201
            else:
                check_error(response, 429, "COMMON_RATE_LIMITED")
                assert 1 <= int(response.headers["retry-after"]) <= 60
        assert (await other.post(PATH, headers={"Origin": ORIGIN})).status_code == 201


async def test_redis_outage_and_recovery(redis_db, instance, config):
    async with client_for(config) as client:
        assert (await client.post(PATH, headers={"Origin": ORIGIN})).status_code == 201
        try:
            await asyncio.to_thread(instance.stop)
            response = await asyncio.wait_for(client.post(PATH, headers={"Origin": ORIGIN}), 6)
            check_error(response, 503, "AUTH_DEPENDENCY_UNAVAILABLE")
            assert instance.url not in response.text
            assert (await client.get("/api/v1/health/live")).status_code == 200
        finally:
            await asyncio.to_thread(instance.restart)
        assert (await client.post(PATH, headers={"Origin": ORIGIN})).status_code == 201


async def test_live_uvicorn_login_captcha(redis_db, config):
    # The real factory must load these isolated settings, not a developer's .env.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(
            uvicorn.Config("app.main:app", log_config=None, proxy_headers=False)
        )
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    assert not task.done()
                    await asyncio.sleep(0.05)
            async with httpx.AsyncClient(base_url=address, trust_env=False) as client:
                response = await client.post(PATH, headers={"Origin": ORIGIN})
                assert response.status_code == 201
                assert response.json()["data"]["expires_in"] == 120
                assert "secure" in response.headers["set-cookie"].lower()
                assert len(await redis_db.keys("pr:test:admin:captcha:login:*")) == 1
                assert (await client.get("/api/v1/health/live")).status_code == 200
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 10)
