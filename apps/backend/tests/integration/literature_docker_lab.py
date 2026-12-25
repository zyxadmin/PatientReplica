"""Opt-in, local Docker Desktop only. No build, host port, external network or business volume."""

import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
EGRESS = "literature-egress"
SOCKET = "/run/literature/egress.sock"
KEY = "/run/literature-key"
BASE = "https://papers.example.org"
ONE = "literature-sources/1"
R5 = "sha256:c99db3c84821a6f2ddb33839511639e64c1db63c4e58729d7b3ac78bcad0344f"
# The synthetic public-class subnet exists only inside an internal, gateway-less
# bridge. Its only targets are this project's fixture containers. No host route.
SERVER = r"""
import datetime as dt, json, ssl, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec

key=ec.generate_private_key(ec.SECP256R1())
name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'papers.example.org')])
now=dt.datetime.now(dt.UTC)
cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name)
    .public_key(key.public_key()).serial_number(x509.random_serial_number())
    .not_valid_before(now-dt.timedelta(minutes=2)).not_valid_after(now+dt.timedelta(hours=1))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName('papers.example.org')]),False)
    .add_extension(x509.BasicConstraints(ca=True,path_length=None),True)
    .sign(key, hashes.SHA256()))
Path('/tmp/cert').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
Path('/tmp/key').write_bytes(key.private_bytes(serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain('/tmp/cert','/tmp/key')
def record(value):
    with open('/tmp/events','a') as out:print(value,file=out)
def hello(sock,host,ctx):
    record('sni' if host=='papers.example.org' else 'other')
ctx.set_servername_callback(hello)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        url=urlsplit(self.path)
        p=parse_qs(url.query,keep_blank_values=True)
        if url.path=='/control':
            self.send_response(204);self.end_headers();return
        headers={k.lower():v for k,v in self.headers.items()}
        ok=(headers=={'host':'papers.example.org','accept':'application/json',
                       'accept-encoding':'gzip'} and len(self.headers)==3
            and url.path.endswith('/search') and not url.netloc and not url.fragment
            and set(p) in (set(['format','query','resultType','pageSize']),
                set(['format','query','resultType','pageSize','cursorMark']))
            and all(len(v)==1 for v in p.values()) and p['format']==['json'])
        mark='private+cursor/=='
        if url.path=='/spaces/search':mark+='a\u00a0b\u3000c'
        if p.get('query')==['COPD']:
            kind='probe'
        else:
            ok=ok and 'COPD' in p['query'][0] and 'Retracted Publication' in p['query'][0]
            kind='count' if p['resultType']==['idlist'] else 'page'
        if kind=='page':
            ok=ok and p['resultType']==['core'] and p['pageSize']==['20']
            if 'cursorMark' in p:
                ok=ok and p['cursorMark']==[mark]
                kind='next'
        else:
            ok=ok and p.get('resultType')==['idlist'] and p.get('pageSize')==['1']
            ok=ok and 'cursorMark' not in p
        record(kind+':'+url.path if ok else 'invalid')
        data={'hitCount':2,'nextCursorMark':mark,
              'resultList':{'result':[{'id':'102' if kind=='next' else '101',
              'source':'MED','title':'fixture'}]}}
        body=json.dumps(data).encode()
        mode=url.path.split('/')[1]
        status={'redirect':302,'limited':429}.get(mode,200)
        if mode=='slow': time.sleep(5)
        if mode=='bad':body=b'private-response'
        if mode=='large':body+=b' '*(8388609-len(body))
        if mode=='limit':body+=b' '*(8388608-len(body))
        self.send_response(status if ok else 400)
        self.send_header('Content-Type','application/json')
        if status==302:self.send_header('Location','https://papers.example.org/v2/search')
        if status==429:self.send_header('Retry-After','2')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        try:self.wfile.write(body)
        except OSError:pass
for port in (443,8443):
    server=ThreadingHTTPServer(('0.0.0.0',port),Handler)
    server.socket=ctx.wrap_socket(server.socket,server_side=True)
    threading.Thread(target=server.serve_forever,daemon=True).start()
Path('/tmp/ready').touch()
threading.Event().wait()
"""
CLIENT = r"""
import httpx,json,sys
user,method,path,body,params,headers=json.load(sys.stdin)
with httpx.Client(base_url='http://127.0.0.1:8000/api/v1/',trust_env=False,
                  timeout=28,headers={'Origin':'http://localhost:8080'}) as c:
    if method=='LOGIN':
        cap=c.post('login-captchas')
        assert cap.status_code==201
        r=c.post('sessions',json=dict(username='zyx_admin',password=body,
            captcha_id=cap.json()['data']['captcha_id'],captcha_code='A2BCD'))
        assert r.status_code==200
        print(json.dumps([dict(c.cookies),r.json()['data']['csrf_token']]))
    else:
        if user:
            c.cookies.update(user[0])
            headers['X-CSRF-Token']=user[1]
        r=c.request(method,path,json=body,params=params,headers=headers)
        print(json.dumps([r.status_code,r.json()]))
"""
# A test-only trust anchor, not a change in hostname, transport or TLS validation.
TRUST = """
import certifi,os,runpy,sys
from pathlib import Path
Path('/tmp/lab-ca').write_text(os.environ['LAB_CA'])
certifi.where=lambda:'/tmp/lab-ca'
runpy.run_module('app.modules.literature.egress_server',run_name='__main__')
"""
API = """
from app.modules.auth import captcha
from app.quickstart import main
captcha.generate_code=lambda:'A2BCD'
main('api')
"""


def docker(*args, data="", timeout=180):
    proc = subprocess.run(
        ["docker", "--context", "desktop-linux", *args],
        capture_output=True,
        input=data,
        encoding="utf-8",
        timeout=timeout,
        env={k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "DOCKER_"))},
    )
    if proc.returncode:
        # Do not propagate program bodies, raw Docker logs, input or captured output.
        if "up" in args:
            print(
                "compose status",
                re.findall(r"prlit[a-f0-9]{16}-[a-z0-9-]+ [A-Za-z]+", proc.stderr)[-8:],
            )
            print(
                "hints",
                [
                    v
                    for v in [
                        "unhealthy",
                        "exited",
                        "invalid",
                        "No such",
                        "not found",
                        "denied",
                        "failed",
                    ]
                    if v in proc.stderr
                ],
            )
        pytest.fail(f"Docker {args[0]} exited {proc.returncode} (output suppressed)")
    return proc.stdout.strip()


def original(project, empty):
    assert docker(
        "context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}"
    ) == ("npipe:////./pipe/dockerDesktopLinuxEngine")
    empty.touch()
    return json.loads(
        docker(
            "compose",
            "--env-file",
            str(empty),
            "-p",
            project,
            "-f",
            str(ROOT / "compose.yaml"),
            "--profile",
            "*",
            "config",
            "--format",
            "json",
        )
    )


def validate(model):
    project = model["name"]
    assert re.fullmatch("prlit[a-f0-9]{16}", project)
    for kind in ("networks", "volumes"):
        for spec in model[kind].values():
            assert spec["name"].startswith(project + "_")
            assert not spec.get("external") and not spec.get("driver_opts")
            assert spec.get("driver") in (None, "local" if kind == "volumes" else "bridge")
    for name, service in model["services"].items():
        assert not any(
            service.get(k)
            for k in (
                "privileged",
                "devices",
                "container_name",
                "pid",
                "ipc",
                "volumes_from",
                "configs",
                "secrets",
                "extra_hosts",
                "dns",
                "env_file",
                "runtime",
            )
        )
        assert service.get("network_mode") in (None, "none", "service:mysql")
        if name != "web":
            assert not service.get("ports")
        for mount in service.get("volumes", []):
            assert mount["type"] in ("tmpfs", "volume")
            if mount["type"] == "volume":
                assert mount["source"] in model["volumes"]
                assert not mount.get("volume", {}).get("driver_opts")
        if name != EGRESS:
            assert not service.get("cap_add")
    if EGRESS in model["services"]:
        check_topology(model)


def check_topology(model):
    services = model["services"]
    api = services["api"]
    e = services[EGRESS]
    assert e["read_only"] and e["cap_drop"] == ["ALL"]
    assert set(e["cap_add"]) == {"NET_ADMIN", "SETUID", "SETGID"}
    assert any(opt.startswith("no-new-privileges") for opt in e["security_opt"])
    assert e["user"] in ("0:0", "0") and "healthcheck" in e
    assert e.get("entrypoint", []) + e.get("command", []) == [
        "python",
        "-m",
        "app.modules.literature.egress_server",
    ]
    assert api["network_mode"] == "service:mysql"
    networks = set(e["networks"])
    assert len(networks) == 1
    assert all(
        not networks.intersection(s.get("networks", {})) for s in services.values() if s is not e
    )
    assert api["environment"]["LITERATURE_EGRESS_SOCKET"] == SOCKET
    assert "LITERATURE_CURSOR_KEY" not in api["environment"]
    assert not any(
        k.startswith(("MYSQL", "REDIS", "JWT", "PR_BROKER", "LITERATURE_CURSOR"))
        for k in e.get("environment", {})
    )

    def mounts(service):
        return {v["target"]: v for v in service.get("volumes", []) if v["type"] == "volume"}

    key = mounts(api)[KEY]
    ipc = mounts(api)["/run/literature"]
    assert not key.get("read_only") and ipc["read_only"]
    assert set(mounts(e)) == {"/run/literature"}
    server = mounts(e)["/run/literature"]
    assert server["source"] == ipc["source"] and not server.get("read_only")
    assert key["source"] != ipc["source"]
    for service in services.values():
        for m in mounts(service).values():
            if m["source"] == key["source"]:
                assert service is api and m["target"] == KEY
            if m["source"] == ipc["source"]:
                assert service is api or service is e


class Lab:
    def __init__(self, tmp):
        self.name = "prlit" + secrets.token_hex(8)
        self.empty = tmp / "empty"
        self.file = tmp / "stack.json"
        m = original(self.name, self.empty)
        validate(m)
        self.model = m
        self.user = None
        self.new = EGRESS in m["services"]
        self.image = os.getenv("PR_LIT_IMAGE") if self.new else R5
        self.edge = os.getenv("PR_LIT_EGRESS_IMAGE") if self.new else None
        for image in [self.image] + ([self.edge] if self.new else []):
            assert image and re.fullmatch("sha256:[0-9a-f]{64}", image)
            assert docker("image", "inspect", "--format", "{{.Id}}", image) == image
        self.project_filter = "label=com.docker.compose.project=" + self.name
        self.no_resources()
        s = m["services"]
        for item in list(s):
            if item not in {
                "api",
                "seed",
                "mysql",
                "prepare",
                "redis",
                "rabbitmq",
                "first-password",
                "operation-log-worker",
                EGRESS,
            }:
                del s[item]
                continue
            service = s[item]
            service.pop("build", None)
            if item not in {"mysql", "redis", "rabbitmq"}:
                service["image"] = self.edge if item == EGRESS else self.image
            else:
                assert service["image"].startswith(item + ":") and "@sha256:" in service["image"]
            service["pull_policy"] = "never"
        assert s["api"]["entrypoint"] == ["python", "-m", "app.quickstart"]
        assert s["api"]["command"] == ["api"]
        s["api"].update(entrypoint=["python", "-c", API], command=[])
        for net in m["networks"].values():
            net["internal"] = True
        self.net = next(iter(s[EGRESS]["networks"])) if self.new else "specimen"
        # Docker gateway mode isolated prevents an address on the bridge itself.
        self.ip = f"11.{secrets.randbelow(240) + 1}.{secrets.randbelow(240) + 1}"
        m["networks"][self.net] = {
            "internal": True,
            "name": self.name + "_target",
            "driver_opts": {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
            "ipam": {"config": [{"subnet": self.ip + ".0/28"}]},
        }
        m["networks"]["private"] = {"internal": True, "name": self.name + "_private"}
        for name, net, aliases in [
            ("fixture", self.net, ["papers.example.org", "badcert.example.org"]),
            ("protected", self.net, ["protected.example.org"]),
            ("private", "private", ["inside.example.org"]),
            ("observer", "private", ["observer.example.org"]),
        ]:
            spec = {"aliases": aliases}
            if net == self.net:
                spec["ipv4_address"] = self.ip + (".3" if name == "protected" else ".2")
            s[name] = {
                "image": self.image,
                "pull_policy": "never",
                "networks": {net: spec},
                "entrypoint": ["python", "-c", SERVER],
                "read_only": True,
                "tmpfs": ["/tmp"],
                "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"],
                "healthcheck": {"test": ["CMD", "test", "-f", "/tmp/ready"], "interval": "1s"},
            }
        self.save()

    def save(self):
        assert all(n["internal"] for n in self.model["networks"].values())
        self.file.write_text(json.dumps(self.model), encoding="utf8")

    def no_resources(self):
        for args in [("ps", "-aq"), ("volume", "ls", "-q"), ("network", "ls", "-q")]:
            assert not docker(*args, "--filter", self.project_filter)
            assert not docker(*args, "--filter", "name=" + self.name)

    def dc(self, *args, **opts):
        return docker(
            "compose",
            "-p",
            self.name,
            "--env-file",
            str(self.empty),
            "-f",
            str(self.file),
            *args,
            **opts,
        )

    def exec(self, service, script, data="", uid=None):
        opts = ["-u", uid] if uid else []
        return self.dc("exec", "-T", *opts, service, "python", "-c", script, data=data)

    def up(self, *services):
        self.dc(
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            "150",
            *services,
            timeout=210,
        )

    def start(self):
        print("isolated project", self.name, flush=True)
        self.up("fixture", "protected", "private", "observer")
        for net in (self.name + "_target", self.name + "_private", self.name + "_default"):
            if net.endswith("_default") and not docker(
                "network", "ls", "-q", "--filter", "name=" + net
            ):
                continue
            obj = json.loads(docker("network", "inspect", net))[0]
            assert obj["Internal"] and obj["Labels"]["com.docker.compose.project"] == self.name
            if net.endswith("_target"):
                assert obj["Options"]["com.docker.network.bridge.gateway_mode_ipv4"] == "isolated"
        self.ca = self.exec("fixture", "print(open('/tmp/cert').read())") + "\n"
        self.protected = self.ip + ".3/32"
        if self.new:
            e = self.model["services"][EGRESS]
            e["networks"]["private"] = {}
            e.update(entrypoint=["python", "-c", TRUST], command=[], tmpfs=["/tmp"])
            e.setdefault("environment", {})["LAB_CA"] = self.ca
            for svc in [e, self.model["services"]["api"]]:
                svc.setdefault("environment", {})["LITERATURE_PROTECTED_NETWORKS"] = json.dumps(
                    [self.protected]
                )
            self.save()
        self.up("api", "operation-log-worker", *([EGRESS] if self.new else []))
        # Only the two URLs in the empty, project-scoped disposable store. Even a
        # regression in the old admission checks cannot target the real source.
        self.dc(
            "exec",
            "-T",
            "mysql",
            "sh",
            "-ec",
            "MYSQL_PWD=$(cat /run/db-root/password) mysql -uroot --protocol=socket "
            "-N patient_replica_dev",
            data="""UPDATE literature_source SET config=JSON_SET(
                  config,'$.api_base_url','https://papers.example.org/initial',
                  '$.website','https://papers.example.org') WHERE id=1 AND version=1;\n""",
        )
        self.login()
        assert self.source()["config"]["api_base_url"] == BASE + "/initial"
        assert self.call("GET", "literature-sources")["items"][0]["version"] == 1

    def login(self):
        if not self.user:
            self._password = self.dc(
                "--profile", "credentials", "run", "-T", "--no-deps", "--rm", "first-password"
            )
        self.user = json.loads(
            self.exec("api", CLIENT, json.dumps([None, "LOGIN", "", self._password, None, {}]))
        )

    def call(self, method, path, body=None, params=None, headers=None, expect=200, anonymous=False):
        raw = self.exec(
            "api",
            CLIENT,
            json.dumps(
                [None if anonymous else self.user, method, path, body, params, headers or {}]
            ),
        )
        status, value = json.loads(raw)
        if expect == 200:
            assert status == 200, (path, status, value.get("code"))
            return value["data"]
        assert (status, value["code"]) == expect, (path, status, value["code"], expect)
        assert not any(w in raw for w in ("private-response", "private+cursor", "/tmp/", "lab-ca"))

    def private_ip(self):
        return self.exec(
            "private", "import socket;print(socket.gethostbyname('inside.example.org'))"
        )

    def events(self):
        return self.exec(
            "fixture",
            "from pathlib import Path;p=Path('/tmp/events');"
            "print(p.read_text() if p.exists() else '')",
        ).splitlines()

    def recreate(self, name):
        self.dc(
            "up",
            "-d",
            "--no-deps",
            "--force-recreate",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            name,
        )

    def clean(self):
        self.dc("--profile", "*", "down", "--volumes", "--timeout", "5", timeout=100)
        self.no_resources()
        print("removed", self.name, flush=True)

    def source(self):
        return self.call("GET", "literature-sources")["items"][0]

    def check_audit(self):
        query = (
            "SELECT DISTINCT action FROM operation_logs WHERE success=1 "
            "AND action LIKE 'literature_sources.%'"
        )
        for _ in range(12):
            rows = self.dc(
                "exec",
                "-T",
                "mysql",
                "sh",
                "-ec",
                "MYSQL_PWD=$(cat /run/db-root/password) mysql -uroot --protocol=socket "
                "-N patient_replica_dev",
                data=query + ";\n",
            ).splitlines()
            if {"literature_sources." + k for k in ("update", "test", "enable", "disable")} <= set(
                rows
            ):
                return
            time.sleep(0.5)
        pytest.fail("missing committed operation logs")

    def dropped_packets(self):
        nft = json.loads(self.dc("exec", "-T", "-u", "0", EGRESS, "nft", "-j", "list", "ruleset"))[
            "nftables"
        ]
        assert any(
            c["chain"].get("policy") == "drop"
            and c["chain"].get("family") == "inet"
            and c["chain"].get("hook") == "output"
            for c in nft
            if "chain" in c
        )
        return sum(
            e["counter"]["packets"]
            for r in nft
            if "rule" in r
            for e in r["rule"]["expr"]
            if "counter" in e and any("drop" in x for x in r["rule"]["expr"])
        )

    def safety(self):
        self.exec(
            EGRESS,
            r"""
from pathlib import Path
s=dict(l.split(':',1) for l in Path('/proc/1/status').read_text().splitlines() if ':' in l)
for who in ('Uid','Gid'):assert set(s[who].split())=={'10001'}
assert not s['Groups'].strip() and int(s['NoNewPrivs'])==1
for k in ('CapEff','CapPrm','CapInh','CapAmb'):assert int(s[k],16)==0
""",
            uid="10001",
        )
        for host, ip, port in [
            ("inside.example.org", self.private_ip(), 443),
            ("protected.example.org", self.ip + ".3", 443),
            ("papers.example.org", self.ip + ".2", 8443),
        ]:
            before = self.dropped_packets()
            self.exec(
                EGRESS,
                r"""
import socket,sys,json
name,ip,port=json.load(sys.stdin)
assert socket.gethostbyname(name)==ip
try:socket.create_connection((ip,port),timeout=0.7)
except TimeoutError:pass
else:raise AssertionError("forbidden lab connection")
""",
                json.dumps([host, ip, port]),
                uid="10001",
            )
            assert self.dropped_packets() > before

    def no_leak(self):
        logs = self.dc("logs", "--no-color", "api", EGRESS, "operation-log-worker")
        sensitive = [
            "private+cursor",
            "private%2Bcursor",
            "private-response",
            "/v2/search",
            "TITLE_ABS",
            "private-search-marker",
            "private-path",
            self._password,
            *self.user[0].values(),
            self.user[1],
        ]
        self.exec(
            "api",
            r"""
import sys
from pathlib import Path
key,=Path('/run/literature-key').iterdir()
assert key.read_text().strip() not in sys.stdin.read()
""",
            logs,
        )
        if any(marker in logs for marker in sensitive):
            pytest.fail("sensitive value present in captured service logs")

    def renew_target_network(self):
        def current():
            net = json.loads(docker("network", "inspect", self.name + "_target"))[0]
            assert net["Internal"] and net["Labels"]["com.docker.compose.project"] == self.name
            assert net["Options"]["com.docker.network.bridge.gateway_mode_ipv4"] == "isolated"
            return net

        previous = current()
        participants = {self.dc("ps", "-q", s) for s in ("fixture", "protected", EGRESS)}
        assert len(participants) == 3 and set(previous["Containers"]) == participants
        assert all(
            cid
            and docker(
                "inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}', cid
            )
            == self.name
            for cid in participants
        )
        self.dc("rm", "--stop", "--force", EGRESS, "fixture", "protected")
        detached = current()
        assert detached["Id"] == previous["Id"] and not detached["Containers"]
        docker("network", "rm", previous["Id"])
        self.up("fixture", "protected")
        assert current()["Id"] != previous["Id"]
        self.ca = self.exec("fixture", "print(open('/tmp/cert').read())") + "\n"
        self.model["services"][EGRESS]["environment"]["LAB_CA"] = self.ca
        self.save()
        self.up(EGRESS)
        assert self.dc("ps", "-q", EGRESS) in current()["Containers"]
        print("renewed isolated network", previous["Id"][:12], current()["Id"][:12], flush=True)
