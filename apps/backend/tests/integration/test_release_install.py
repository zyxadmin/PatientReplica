"""Current checkout, independent of historical first-install pins and external workbooks."""

import hashlib
import json
import os

import httpx
import pytest
from alembic.script import ScriptDirectory
from ods_launch import check_endpoint, check_model, render

from tests.integration import test_ods_launch as launch
from tests.integration import test_quickstart as quick
from tests.integration.test_local_first_admin import stack as local_stack  # noqa: F401

HEAD = "20261224_01"
IDENTITY = "20261222_02"
SCHEMA = "20261222_01"


def test_release_revision():
    scripts = ScriptDirectory(str(quick.ROOT / "apps/backend/migrations"))
    assert scripts.get_heads() == [HEAD]
    assert scripts.get_revision(HEAD).down_revision == IDENTITY
    assert scripts.get_revision(IDENTITY).down_revision == SCHEMA
    assert scripts.get_revision(SCHEMA).down_revision == launch.HEAD
    assert scripts.get_revision(launch.HEAD).down_revision == "20261218_03"


def check_current_install(stack):
    assert stack.sql(launch.VERSION) == HEAD
    assert stack.sql("SELECT is_admin,status,version FROM admin_users") == "1\t1\t1"
    assert {"departments", "roles", "user_departments", "user_roles", "role_permissions"} <= set(
        stack.sql("SHOW TABLES").splitlines()
    )
    assert {"literature_source", "literature_disease"} <= set(stack.sql("SHOW TABLES").splitlines())
    columns = stack.sql("SHOW COLUMNS FROM raw_import_task")
    assert {
        "dispatch_attempts",
        "next_dispatch_at",
        "last_confirmed_at",
        "lease_expires_at",
        "triggered_by",
    } <= {row.split()[0] for row in columns.splitlines()}
    indexes = stack.sql("SHOW INDEX FROM raw_import_task")
    assert {"ix_raw_task_dispatch", "ix_raw_task_lease"} <= {
        row.split()[2] for row in indexes.splitlines()
    }


def check_pending_install_refused(stack):
    # Only this fresh Compose test project. A populated RBAC database cannot be downgraded.
    assert launch.snapshot(stack) == (("0", "0", "0", "0"), "")
    writers = [*launch.ROLES, "api", "worker", "operation-log-worker"]
    if isinstance(stack, quick.Stack):
        writers.append("web")
    stack.dc("stop", *writers)
    stack.sql("UPDATE admin_users SET is_admin=0")
    stack.sql(f"UPDATE alembic_version SET version_num='{SCHEMA}'")
    assert stack.sql(launch.VERSION) == SCHEMA
    schema = quick.schema(stack)
    before = stack.sql(quick.ACCOUNT)
    stack.dc("down")
    if isinstance(stack, quick.Stack):
        quick.expect_refusal(stack, "QUICKSTART_OUTDATED")
    else:
        result = stack.local()
        assert result.returncode != 0 and "migrate" in result.stdout.lower()
    assert not set(stack.dc("ps", "--status", "running", "--services").split()) & set(writers)
    assert stack.sql(launch.VERSION) == SCHEMA and quick.schema(stack) == schema
    assert stack.sql("SELECT is_admin FROM admin_users") == "0"
    if stack.sql(quick.ACCOUNT) != before:
        pytest.fail("existing account changed")


@pytest.fixture
def quick_stack(tmp_path, monkeypatch):
    quick.clean_copy(tmp_path)
    stack = quick.Stack(tmp_path)
    stack.assert_removed()

    def config():
        return json.loads(stack.dc("--profile", "*", "config", "--format", "json"))

    model = config()
    assert model["name"] == stack.project
    check_model(model, "quick", tmp_path)
    for spec in model["volumes"].values():
        assert spec["name"] not in stack.docker("volume", "ls", "-q").splitlines()
    services = model["services"]
    claim = services["first-password"]
    assert claim.get("profiles") and claim["logging"]["driver"] == "none"
    web = services["web"]
    defaults = {
        f"VITE_ODS_{flag}": "true"
        for flag in ("RETRY_FAILED_ROWS", "RESCAN", "VOID_FILE", "VOID_BATCH")
    }
    assert web["build"]["args"] == defaults
    for flag in defaults:
        with monkeypatch.context() as patch:
            patch.setitem(stack.env, flag, "false")
            assert config()["services"]["web"]["build"]["args"] == defaults | {flag: "false"}
    for name, service in services.items():
        if service.get("build"):
            image = service.get("image", f"{stack.project}-{name}")
            assert stack.project in image and not stack.docker("image", "ls", "-q", image)
            stack.images.add(image)

    # Keep the application origin intact. Only the temporary host port may differ.
    compose = tmp_path / "compose.yaml"
    original = compose.read_bytes()
    binding = b"127.0.0.1:8080:8080"
    assert original.count(binding) == 1
    compose.write_bytes(original.replace(binding, b"127.0.0.1::8080"))
    assert str(web["ports"][0].pop("published")) == "8080"
    assert config() == model
    try:
        yield stack
    finally:
        stack.cleanup()


def check_web(stack):
    endpoint = stack.dc("port", "web", "8080")
    assert endpoint.startswith("127.0.0.1:") and not endpoint.endswith(":8080")
    headers = {"Host": "localhost:8080", "Origin": stack.origin}
    with httpx.Client(
        base_url=f"http://{endpoint}", headers=headers, trust_env=False, timeout=15
    ) as client:
        for path in ("/login", "/ods"):
            page = client.get(path)
            assert page.status_code == 200 and '<div id="app">' in page.text
        assert client.get("/api/v1/health/ready").json()["data"]["database"] == "ok"
        assert client.get("/api/v1/sessions/current").status_code == 401
        captcha = "/api/v1/login-captchas"
        assert client.post(captcha, headers={"Origin": "https://example.org"}).status_code == 403
        response = client.post(captcha)
        assert response.status_code == 201 and response.json()["data"]["image_base64"]

        assets = stack.dc("exec", "-T", "web", "find", "/site/assets", "-name", "*.js")
        markers = {"X-ODS-Patient-No", "X-ODS-File-Id", "patient_trace"}
        for asset in assets.splitlines():
            script = client.get(asset.removeprefix("/site"))
            assert script.status_code == 200
            markers = {marker for marker in markers if marker not in script.text}
        assert not markers

    contract = json.loads((stack.path / "packages/contracts/admin-api/openapi.json").read_bytes())
    expected = hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()
    probe = (
        "import hashlib,json,urllib.request; "
        "doc=json.load(urllib.request.urlopen('http://127.0.0.1:8000/openapi.json', timeout=10)); "
        "print(hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest())"
    )
    assert stack.dc("exec", "-T", "api", "python", "-c", probe) == expected


@pytest.mark.skipif(os.getenv("PR_TEST_RELEASE_INSTALL") != "1", reason="isolated Docker opt-in")
@pytest.mark.parametrize("mode", ["quick", "local"])
def test_install_restart_and_refusal(mode, request, tmp_path):
    check_endpoint()
    if mode == "local":
        check_model(render(tmp_path, mode), mode, tmp_path)
    stack = request.getfixturevalue(mode + "_stack")
    if mode == "quick":
        stack.up()
        password = stack.claim()
        quick.deny_claim(stack)
    else:
        stack.local().check_returncode()
        stack.secret.unlink()
        password = stack.password
    launch.check_running(stack)
    check_current_install(stack)
    quick.check_password(password, quick.receipt(stack)[1])
    before = stack.sql(quick.ACCOUNT)
    if mode == "quick":
        check_web(stack)
        stack.dc("down")
        stack.up()
        quick.deny_claim(stack)
        stack.check_secret(password)
    else:
        stack.local("verify").check_returncode()
        stack.local("down").check_returncode()
        stack.local().check_returncode()
        stack.local("verify").check_returncode()
    launch.check_running(stack)
    check_current_install(stack)
    if stack.sql(quick.ACCOUNT) != before:
        pytest.fail("administrator changed after recreation")
    check_pending_install_refused(stack)
