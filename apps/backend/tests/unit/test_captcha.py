import re
from io import BytesIO

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.auth import captcha


def test_code_always_has_both_classes_and_excludes_ambiguous_characters():
    codes = {captcha.generate_code() for _ in range(128)}
    assert len(codes) > 1
    for code in codes:
        assert re.fullmatch("[A-Za-z0-9]{5}", code)
        assert not set(code.upper()).intersection("01IOL")
        assert any(c.isdigit() for c in code)
        assert any(c.isalpha() for c in code)


def test_png_is_decodable_and_has_visible_marks():
    payload = captcha.render_png("Q7Z3A")
    from PIL import Image

    assert payload.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(BytesIO(payload)) as image:
        image.load()
        assert image.format == "PNG"
        assert image.width > image.height > 0
        low, high = image.convert("L").getextrema()
        assert high - low >= 64
        assert "Q7Z3A" not in repr(image.info)


def test_partial_configuration_rejected_without_exposing_secrets(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://:dummy-private@127.0.0.1:6379/0")
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "dummy-private" not in str(error.value)
    assert "CAPTCHA" in str(error.value).upper()


def test_openapi_login_captcha():
    from app.main import create_app

    schema = create_app().openapi()
    route = schema["paths"]["/api/v1/login-captchas"]
    assert set(route) == {"post"}
    op = route["post"]
    assert op["operationId"] == "create_login_captcha"
    assert not op.get("security") and "requestBody" not in op
    responses = op["responses"]
    assert {"201", "403", "422", "429", "500", "503"} <= responses.keys()
    assert "Set-Cookie" in responses["201"]["headers"]
    assert "Retry-After" in responses["429"]["headers"]

    def resolve(node):
        if "$ref" not in node:
            return node
        return schema["components"]["schemas"][node["$ref"].split("/")[-1]]

    def body(status):
        return resolve(responses[status]["content"]["application/json"]["schema"])

    data = resolve(body("201")["properties"]["data"])
    fields = {"captcha_id", "image_base64", "expires_in"}
    assert set(data["required"]) == set(data["properties"]) == fields
    assert data["properties"]["captcha_id"]["format"] == "uuid"
    assert data["properties"]["expires_in"]["type"] == "integer"
    for status in ("403", "422", "429", "500", "503"):
        assert body(status) == schema["components"]["schemas"]["ErrorResponse"]
