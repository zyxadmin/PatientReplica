"""5B. PR_TEST_ODS_LAUNCH=model only renders Compose. stack starts private projects."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest
from ods_launch import RECOVERY, ROLES, WORKER, check_endpoint, check_model, render
from ods_launch_http import (
    INSTITUTION,
    accepted,
    boundary,
    client_for,
    health,
    padded,
    readback,
    sample,
    sign_in,
    upload,
    wait_for,
)

from tests.integration import test_quickstart as quick
from tests.integration.test_local_first_admin import docker
from tests.integration.test_local_first_admin import stack as local_stack  # noqa: F401
from tests.integration.test_quickstart import stack as quick_stack  # noqa: F401

MODE = os.getenv("PR_TEST_ODS_LAUNCH")
pytestmark = pytest.mark.skipif(MODE not in ("model", "stack"), reason="opt in to ODS launch")
RUNTIME = pytest.mark.skipif(MODE != "stack", reason="requires new disposable Docker projects")
HEAD = "20261221_01"
VERSION = "SELECT version_num FROM alembic_version"


@pytest.mark.parametrize("mode", ["local", "quick"])
def test_ods_roles(tmp_path, mode):
    check_model(render(tmp_path, mode), mode, tmp_path)


def test_production_unchanged(tmp_path):
    model = render(tmp_path, "prod")
    assert set(model["services"]) == {"api", "worker", "operation-log-worker", "rabbitmq"}
    assert set(model["volumes"]) == {"broker-data"}
    for service in model["services"].values():
        assert not any(k.startswith("ODS_") for k in service.get("environment", {}))


def test_wire_fixture(tmp_path):
    with ZipFile(sample()) as source, ZipFile(padded(tmp_path / "sample.xlsx", 2**21)) as target:
        assert target.testzip() is None
        assert set(target.namelist()) == {*source.namelist(), "probe.bin"}
        assert all(source.read(name) == target.read(name) for name in source.namelist())


def check_head(stack):
    assert stack.sql(VERSION) == HEAD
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


def healthy(stack):
    rows = [json.loads(line) for line in stack.dc("ps", "--format", "json").splitlines()]
    alive = {
        row["Service"] for row in rows if row["State"] == "running" and row["Health"] == "healthy"
    }
    expected = {*quick.SERVICES, *ROLES}
    if not isinstance(stack, quick.Stack):
        expected.remove("web")
    return expected <= alive


def check_running(stack):
    wait_for(lambda: healthy(stack), True, 180)


def queues(stack):
    output = stack.dc(
        "exec",
        "-T",
        "rabbitmq",
        "rabbitmqctl",
        "-q",
        "list_queues",
        "name",
        "consumers",
        "--no-table-headers",
    )
    return {
        k: int(n)
        for line in output.splitlines()
        if "\t" in line
        for k, n in [line.split("\t")]
        if n.isdigit()
    }


def check_access(stack):
    for role in ("api", *ROLES):
        assert int(stack.dc("exec", "-T", role, "id", "-u")) > 0
    for role in ROLES:
        stack.dc("exec", "-T", role, "sh", "-ec", "test ! -e /run/keys")
    stack.dc("exec", "-T", RECOVERY, "sh", "-ec", 'test -z "$ODS_STORAGE_ROOT"')
    stack.dc(
        "exec",
        "-T",
        "api",
        "python",
        "-c",
        """import os, tempfile, pathlib
root = pathlib.Path(os.environ['ODS_STORAGE_ROOT'])
with tempfile.TemporaryDirectory(dir=root) as folder:
    original = pathlib.Path(folder) / 'original'
    original.write_bytes(b'test')
    link = original.with_suffix('.link')
    link.hardlink_to(original)
    assert link.samefile(original) and link.read_bytes() == b'test'
""",
    )
    stack.dc(
        "exec",
        "-T",
        WORKER,
        "sh",
        "-ec",
        'cd "$ODS_STORAGE_ROOT"; test -r .; test -x .; test ! -w .',
    )
    wait_for(lambda: consumers(stack), (1, 1, 1))


def consumers(stack):
    active = queues(stack)
    return tuple(active.get(q) for q in ("backend", "operation_logs", "ods_imports"))


def snapshot(stack):
    counts = tuple(
        stack.sql(f"SELECT COUNT(*) FROM {table}")
        for table in ("raw_import_batch", "raw_file", "raw_import_task", "raw_data_record")
    )
    files = stack.dc("exec", "-T", "api", "sh", "-ec", 'cd "$ODS_STORAGE_ROOT"; ls -A')
    return counts, files


def verify_file(stack, source):
    name, size, digest = stack.sql("SELECT file_path,file_size,file_hash FROM raw_file").split()
    assert re.fullmatch(r"[a-zA-Z0-9_.-]+", name) and name not in (".", "..")
    with source.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == digest
    assert int(size) == source.stat().st_size
    for role in ("api", WORKER):
        result = stack.dc(
            "exec",
            "-T",
            role,
            "sh",
            "-ec",
            'cd "$ODS_STORAGE_ROOT"; wc -c < "$1"; sha256sum -- "$1"',
            "sh",
            name,
        )
        assert result.split()[:2] == [size, digest]
    assert snapshot(stack) == (("1", "1", "1", "71"), name)


@pytest.fixture(params=["local", "quick"])
def deployment(request, tmp_path):
    mode = request.param
    check_endpoint()
    check_model(render(tmp_path, mode), mode, tmp_path)
    stack = request.getfixturevalue(mode + "_stack")
    quickstart = mode == "quick"
    backend = stack.path / "apps/backend" if quickstart else stack.backend
    # Same controlled challenge as the login suites. Only in this temporary checkout.
    with (backend / "app/modules/auth/captcha.py").open("a", encoding="utf8") as f:
        f.write("\ndef generate_code():\n    return 'A2BCD'\n")
    if quickstart:
        stack.up()
        password = stack.claim()
        quick.check_password(password, quick.receipt(stack)[1])
        quick.deny_claim(stack)
        url = origin = stack.origin
    else:
        stack.local().check_returncode()
        stack.secret.unlink()
        stack.local("verify").check_returncode()
        password = stack.password
        url, origin = f"http://127.0.0.1:{stack.port}", "http://127.0.0.1:5173"
    check_head(stack)
    check_running(stack)
    try:
        with TemporaryDirectory() as payloads:
            yield stack, password, url, origin, Path(payloads)
    finally:
        if quickstart:
            stack.check_secret(password)


def check_controls(stack):
    for action in ("status", "logs"):
        report = stack.local(action)
        report.check_returncode()
        for role in ROLES:
            if role not in report.stdout:
                pytest.fail(f"{action} missing {role}")
    for role in ROLES:
        stack.dc("stop", role)
        assert stack.local("verify").returncode != 0
        stack.dc("start", role)
        check_running(stack)
    roles = ("worker", "operation-log-worker", *ROLES)

    def started(role):
        return stack.dc(
            "exec",
            "-T",
            role,
            "python",
            "-c",
            "print(open('/proc/1/stat').read().rsplit(')',1)[1].split()[19])",
        )

    before = {role: started(role) for role in roles}
    stack.local("restart-worker").check_returncode()
    check_running(stack)
    assert all(started(role) != before[role] for role in roles)
    stack.local("verify").check_returncode()


@RUNTIME
def test_ingest_recreate(deployment):
    stack, password, url, origin, payloads = deployment
    check_access(stack)
    stack.sql(INSTITUTION)
    with client_for(url, origin) as client:
        sign_in(client, password)
        wait_for(
            lambda: stack.sql(
                "SELECT COUNT(*) FROM operation_logs WHERE action='auth.login' AND success=1"
            ),
            "1",
        )
        source, entry = boundary(client, payloads, lambda: snapshot(stack))
        readback(client, entry)
        verify_file(stack, source)
        wait_for(
            lambda: stack.sql(
                "SELECT COUNT(*) FROM operation_logs "
                "WHERE action='ods.create_import_batch' AND success=1"
            ),
            "1",
        )
    account = stack.sql(quick.ACCOUNT)
    if isinstance(stack, quick.Stack):
        stack.dc("down")
        stack.up()
        quick.deny_claim(stack)
    else:
        check_controls(stack)
        stack.local("down").check_returncode()
        stack.local().check_returncode()
    check_head(stack)
    check_running(stack)
    check_access(stack)
    if stack.sql(quick.ACCOUNT) != account:
        pytest.fail("account changed during recreation")
    with client_for(url, origin) as client:
        sign_in(client, password)
        readback(client, entry)
        verify_file(stack, source)


@RUNTIME
def test_broker_outage(deployment):
    stack, password, url, origin, _ = deployment
    stack.sql(INSTITUTION)
    with client_for(url, origin) as client:
        sign_in(client, password)
        stack.dc("stop", WORKER)
        wait_for(lambda: consumers(stack), (1, 1, 0))
        cid = stack.dc("ps", "-q", RECOVERY)
        engine = stack.docker if isinstance(stack, quick.Stack) else docker
        label = '{{index .Config.Labels "com.docker.compose.project"}}'
        assert cid and engine("inspect", "-f", label, cid) == stack.project
        stack.dc("stop", RECOVERY, "rabbitmq")
        health(client)
        entry = accepted(upload(client, sample()))
        tid = int(entry["task_id"])
        where = f" FROM raw_import_task WHERE id={tid} AND status=0"
        assert (
            stack.sql(
                "SELECT COUNT(*)"
                + where
                + " AND next_dispatch_at IS NOT NULL AND last_confirmed_at IS NULL"
            )
            == "1"
        )
        assert stack.sql("SELECT dispatch_attempts" + where) == "1"
        # Start only this project's scanner without Compose bringing up the broker.
        engine("start", cid)
        wait_for(lambda: int(stack.sql("SELECT dispatch_attempts" + where)) >= 2, True, 90)
        assert not stack.dc("ps", "--status", "running", "-q", "rabbitmq")
        stack.dc("start", "rabbitmq")
        wait_for(lambda: stack.sql("SELECT last_confirmed_at IS NOT NULL" + where), "1", 180)
        assert stack.sql("SELECT COUNT(*) FROM raw_data_record") == "0"
        wait_for(lambda: consumers(stack), (1, 1, 0))
        stack.dc("start", WORKER)
        readback(client, entry)
        verify_file(stack, sample())


@RUNTIME
@pytest.mark.parametrize("deployment", ["quick"], indirect=True)
def test_pending_across_recreate(deployment):
    stack, password, url, origin, _ = deployment
    assert isinstance(stack, quick.Stack)
    stack.sql(INSTITUTION)
    with client_for(url, origin) as client:
        sign_in(client, password)
        stack.dc("stop", WORKER, RECOVERY, "rabbitmq")
        assert not set(stack.dc("ps", "--status", "running", "--services").split()) & {
            WORKER,
            RECOVERY,
            "rabbitmq",
        }
        entry = accepted(upload(client, sample()))
    tid, fid = int(entry["task_id"]), int(entry["file_id"])
    task = f" FROM raw_import_task WHERE id={tid} AND file_id={fid}"
    assert (
        stack.sql(
            "SELECT COUNT(*)" + task + " AND status=0 AND dispatch_attempts=1"
            " AND next_dispatch_at IS NOT NULL AND last_confirmed_at IS NULL"
        )
        == "1"
    )
    metadata = f"SELECT batch_id,file_path,file_size,file_hash FROM raw_file WHERE id={fid}"
    before = stack.sql(metadata)
    assert snapshot(stack) == (("1", "1", "1", "0"), before.split()[1])
    old = stack.dc("ps", "-q", "mysql")
    assert old
    stack.dc("down")
    assert not stack.dc("ps", "-a", "-q")
    # No resubmission, manual scan or database edits after the original POST.
    stack.up()
    assert stack.dc("ps", "-q", "mysql") != old
    check_running(stack)
    quick.deny_claim(stack)
    with client_for(url, origin) as client:
        sign_in(client, password)
        readback(client, entry)
    assert stack.sql(metadata) == before
    assert stack.sql("SELECT COUNT(*)" + task + " AND status=2 AND dispatch_attempts>=2") == "1"
    verify_file(stack, sample())
    assert (
        stack.sql(
            f"SELECT COUNT(DISTINCT sheet_id,row_no) FROM raw_data_record WHERE file_id={fid}"
        )
        == "71"
    )


@RUNTIME
def test_outdated_refused(deployment):
    stack, _, _, _, _ = deployment
    # Only a new, empty ODS database in this test's random Compose project.
    assert snapshot(stack) == (("0", "0", "0", "0"), "")
    before = stack.sql(quick.ACCOUNT)
    writers = [*ROLES, "api", "worker", "operation-log-worker"]
    if isinstance(stack, quick.Stack):
        writers.append("web")
    stack.dc("stop", *writers)
    if isinstance(stack, quick.Stack):
        stack.dc(
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--entrypoint",
            "python",
            "api",
            "-c",
            "from app.quickstart import database; from app.modules.admin_users.bootstrap "
            "import require_local; import os; require_local(database()); "
            "os.execlp('alembic','alembic','downgrade','20261218_03')",
        )
    else:
        stack.dc("run", "--rm", "--no-deps", "-T", "api", "alembic", "downgrade", "20261218_03")
    assert stack.sql(VERSION) == "20261218_03"
    assert "dispatch_attempts" not in stack.sql("SHOW COLUMNS FROM raw_import_task")
    schema = quick.schema(stack)
    stack.dc("down")
    if isinstance(stack, quick.Stack):
        quick.expect_refusal(stack, "QUICKSTART_OUTDATED")
    else:
        refusal = stack.local()
        assert refusal.returncode != 0 and "migrate" in refusal.stdout.lower()
    assert not set(stack.dc("ps", "--status", "running", "--services").split()) & {
        "api",
        "web",
        *ROLES,
        "operation-log-worker",
        "worker",
    }
    assert stack.sql(VERSION) == "20261218_03" and quick.schema(stack) == schema
    if stack.sql(quick.ACCOUNT) != before:
        pytest.fail("existing account changed")
