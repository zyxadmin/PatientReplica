"""5B: validate the actual merged Compose model before allowing a disposable launch."""

import json
import os
import secrets
import subprocess
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parents[4]
LIMIT = 256 * 1024**2
WORKER = "ods-worker"
RECOVERY = "ods-recovery"
ROLES = (WORKER, RECOVERY)
PIPE = "npipe:////./pipe/dockerDesktopLinuxEngine"


def render(tmp_path, mode):
    """Use only synthetic values. Do not load the operator's .env or print config."""
    project = "pr-ods-" + secrets.token_hex(8)
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "USERPROFILE",
            "TEMP",
            "TMP",
            "WINDIR",
            "PROGRAMFILES",
            "PROGRAMDATA",
            "LOCALAPPDATA",
            "APPDATA",
            "PATHEXT",
        }
    }
    empty = tmp_path / "empty.env"
    empty.write_bytes(b"")
    env.update(
        DOCKER_CONTEXT="desktop-linux",
        BACKEND_IMAGE=f"patient-replica-backend:{project}",
        PR_LOCAL_KEYS=str(tmp_path),
        PR_API_ENV=str(empty),
        PR_KEY_DIR=str(tmp_path),
        PR_TRUSTED_PROXY_IP="127.0.0.1",
        PR_LOG_MYSQL_HOST="invalid.test",
        PR_LOG_MYSQL_DATABASE="probe",
        PR_LOG_MYSQL_USER="probe",
    )
    for key in (
        "MYSQL_PASSWORD",
        "PR_DEV_ROOT_PASSWORD",
        "PR_REDIS_PASSWORD",
        "PR_BROKER_PASSWORD",
        "CAPTCHA_SECRET",
        "RATE_LIMIT_SECRET",
        "CSRF_SECRET",
        "PR_LOG_MYSQL_PASSWORD",
    ):
        env[key] = secrets.token_hex(32)
    files = (
        ["compose.yaml"]
        if mode == "quick"
        else ["deploy/compose.backend.yaml", f"deploy/compose.{mode}.yaml"]
    )
    args = ["docker", "compose", "--env-file", str(empty), "-p", project]
    for file in files:
        args.extend(["-f", file])
    result = subprocess.run(
        [*args, "config", "--format", "json"], env=env, cwd=ROOT, capture_output=True, timeout=45
    )
    if result.returncode:
        pytest.fail(f"cannot render {mode} Compose model (exit {result.returncode})")
    model = json.loads(result.stdout)
    assert model["name"] == project
    return model


def storage_mount(service):
    root = service["environment"]["ODS_STORAGE_ROOT"]
    assert PurePosixPath(root).is_absolute() and root != "/"
    (mount,) = [v for v in service["volumes"] if v["target"] == root]
    assert mount["type"] == "volume"
    return mount


def isolation(model, mode, key_dir):
    for section in ("networks", "volumes"):
        for spec in model[section].values():
            assert spec["name"].startswith(model["name"] + "_")
            assert not spec.get("external") and not spec.get("driver_opts")
    for name, service in model["services"].items():
        assert "container_name" not in service and not service.get("privileged")
        assert service.get("network_mode") in (None, "none", "service:mysql")
        assert not service.get("extra_hosts") and not service.get("external_links")
        for mount in service.get("volumes", []):
            if mount["type"] == "bind":
                assert mode == "local" and mount.get("read_only")
                target = mount["target"]
                if target == "/run/keys":
                    assert name == "api" and Path(mount["source"]) == key_dir
                else:
                    assert (
                        target == "/srv/app" and Path(mount["source"]) == ROOT / "apps/backend/app"
                    )
            else:
                assert mount["type"] in ("volume", "tmpfs")
        if name in ("api", "worker", "operation-log-worker", *ROLES):
            values = service["environment"]
            assert values.get("PR_BROKER_HOST", "rabbitmq") == "rabbitmq"
            assert values.get("PR_BROKER_PORT", "5672") == "5672"
            assert values.get("MYSQL_HOST", "127.0.0.1") == "127.0.0.1"
            assert values.get("MYSQL_PORT", "3306") == "3306"
            if mode == "local":
                assert model["name"] in service["image"]
                if (
                    values["PR_BROKER_PASSWORD"]
                    != model["services"]["rabbitmq"]["environment"]["RABBITMQ_DEFAULT_PASS"]
                ):
                    pytest.fail("different broker credential")


def check_model(model, mode, key_dir):
    isolation(model, mode, key_dir)
    services = model["services"]
    assert set(ROLES) <= services.keys(), "missing independent ODS worker or recovery process"
    api, worker, recovery = (services[k] for k in ("api", *ROLES))
    assert api["environment"]["ODS_DISPATCH_ENABLED"] == "true"
    assert int(api["environment"]["ODS_MAX_UPLOAD_BYTES"]) == LIMIT
    assert recovery["environment"]["ODS_DISPATCH_ENABLED"] == "true"
    assert "ODS_STORAGE_ROOT" not in recovery["environment"]
    first, second = storage_mount(api), storage_mount(worker)
    assert first["source"] == second["source"] and first["target"] == second["target"]
    assert not first.get("read_only") and second.get("read_only")
    volume = model["volumes"][first["source"]]
    assert volume["name"].startswith(model["name"] + "_")
    assert not volume.get("external") and not volume.get("driver_opts")
    protected = {
        v["source"] for v in api["volumes"] if v["target"] in {"/run/keys", "/run/cache-auth"}
    }
    assert protected
    for role in ROLES:
        service = services[role]
        assert service["image"] == api["image"]
        assert not service.get("privileged") and not service.get("ports")
        assert service.get("healthcheck", {}).get("test")
        assert service.get("network_mode") == "service:mysql"
        assert not any(
            k.startswith(("JWT_", "REDIS_", "CSRF_", "CAPTCHA_", "RATE_LIMIT_"))
            for k in service["environment"]
        )
        for mount in service.get("volumes", []):
            assert mount.get("source") not in protected
            if mode == "quick":
                allowed = {"db-client", "broker-auth"}
                if role == WORKER:
                    allowed.add(first["source"])
                assert mount["source"] in allowed and mount.get("read_only")
            if role == RECOVERY:
                assert mount.get("source") != first["source"]
        if mode == "quick":
            assert {"db-client", "broker-auth"} <= {v["source"] for v in service["volumes"]}
            assert service["depends_on"]["prepare"]["condition"] == "service_completed_successfully"
            assert service["command"] == [role]
        else:
            for key in (
                "MYSQL_HOST",
                "MYSQL_USER",
                "MYSQL_DATABASE",
                "MYSQL_PASSWORD",
                "MYSQL_SERVER_PUBLIC_KEY",
                "PR_BROKER_PASSWORD",
            ):
                if service["environment"][key] != api["environment"][key]:
                    pytest.fail(f"{role}: {key} differs from API")
    assert all(
        item.get("source") != first["source"]
        for name in ("worker", "operation-log-worker")
        for item in services[name].get("volumes", [])
    )
    published = [
        (name, port["host_ip"], str(port["published"]))
        for name, svc in services.items()
        for port in svc.get("ports", [])
    ]
    expected = ("web", "127.0.0.1", "8080") if mode == "quick" else ("mysql", "127.0.0.1", "8000")
    assert published == [expected]


def check_endpoint():
    if os.getenv("DOCKER_HOST"):
        pytest.fail("explicit Docker host is not allowed")
    result = subprocess.check_output(
        ["docker", "context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}"],
        text=True,
        timeout=15,
    )
    assert result.strip() == PIPE
