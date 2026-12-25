"""Run with PR_TEST_LITERATURE_DOCKER=1 and immutable local image IDs. Never use 8080."""

import json
import os
import secrets
import time

import pytest

from tests.integration.literature_docker_lab import (
    BASE,
    EGRESS,
    KEY,
    ONE,
    SOCKET,
    Lab,
    check_topology,
    original,
    validate,
)

pytestmark = pytest.mark.skipif(
    os.getenv("PR_TEST_LITERATURE_DOCKER") != "1", reason="disposable Docker Desktop only"
)
DISABLED = (503, "SOURCE_EGRESS_DISABLED")
MISSING = (503, "PAGINATION_UNAVAILABLE")
INVALID = (422, "SOURCE_ADDRESS_INVALID")
BAD = (502, "SOURCE_BAD_RESPONSE")
FILTERS = {"source_id": "1", "source_version": 3, "disease_id": "1", "disease_version": 1}


def test_compose_boundary(tmp_path):
    model = original("prlit" + secrets.token_hex(8), tmp_path / "empty")
    validate(model)
    assert EGRESS in model["services"], "missing independent literature egress"
    check_topology(model)


CONTROL = r"""
import socket,ssl,sys
host,ip,port=sys.argv[1:]
with socket.create_connection((host,int(port)),timeout=2) as sock:
    assert sock.getpeername()[0]==ip
    if int(port)==443 and host=='papers.example.org':
        ctx=ssl.create_default_context(cadata=sys.stdin.read())
        with ctx.wrap_socket(sock,server_hostname=host) as tls:
            tls.sendall(b'GET /control HTTP/1.0\r\nHost: papers.example.org\r\n\r\n')
            assert b' 204 ' in tls.recv(100)
"""


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    stack = Lab(tmp_path_factory.mktemp("lit"))
    try:
        stack.start()
        yield stack
    finally:
        stack.clean()


def check_access_controls(lab):
    for service, host, ip, port in (
        ("protected", "papers.example.org", lab.ip + ".2", 443),
        ("protected", "papers.example.org", lab.ip + ".2", 8443),
        ("fixture", "protected.example.org", lab.ip + ".3", 443),
        ("observer", "inside.example.org", lab.private_ip(), 443),
    ):
        lab.dc("exec", "-T", service, "python", "-c", CONTROL, host, ip, str(port), data=lab.ca)
    assert lab.events() == ["sni"]


def test_controls(lab):
    check_access_controls(lab)
    lab.call(
        "POST", ONE + "/test", {"version": 1}, anonymous=True, expect=(401, "AUTH_UNAUTHORIZED")
    )
    assert lab.events() == ["sni"]


def test_api_mount(lab):
    paths = lab.exec(
        "api",
        r"""
import os
for p in ('/run/keys','/run/literature-key','/run/literature'):
    if os.path.ismount(p):print(p)
""",
    ).splitlines()
    assert KEY in paths and "/run/keys" in paths and "/run/literature" in paths


# This probes the Linux API boot section with its REAL lock, real named volumes
# and a fake listener. Only the new lab can be used. There is no database write.

LINK_CASE = r"""
import os,stat,tempfile
from pathlib import Path
def linked(path,valid,check):
    # Private tmpfs target. Never rename across Docker mounts.
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        target=Path(tmp)/'copy'
        target.write_bytes(valid)
        target.chmod(0o600)
        assert target.stat().st_uid==os.getuid()==10001
        assert target.stat().st_nlink==1 and target.stat().st_dev!=path.stat().st_dev
        assert stat.S_IMODE(target.stat().st_mode)==0o600
        path.unlink()
        try:
            path.symlink_to(target)
            assert path.is_symlink() and path.read_bytes()==valid
            check()
        finally:
            path.unlink(missing_ok=True)
            with path.open('xb') as out:out.write(valid)
            path.chmod(0o600)
        assert not path.is_symlink() and path.read_bytes()==valid
"""
LINK_CONTROL = r"""
for mount in ('/run/keys','/var/lib/patient-replica/ods'):
    assert os.path.ismount(mount)
    with tempfile.TemporaryDirectory(dir=mount) as folder:
        p=Path(folder)/'synthetic'
        p.write_bytes(b'dummy')
        seen=[]
        linked(p,b'dummy',lambda:seen.append(p.is_symlink()))
        assert seen==[True] and p.read_bytes()==b'dummy'
print('both restored')
"""

VOLUME_CASES = r"""
import contextlib,os,stat,uvicorn,hashlib
from pathlib import Path
from unittest.mock import patch
from app import quickstart as q
from app.core.config import Settings
from app.core.exceptions import ApplicationError
from app.modules.literature.pagination import Pagination
from cryptography.fernet import Fernet
base=Path('/run/literature-key')
keys=Path('/run/keys')
assert base.is_mount() and keys.is_mount() and os.getuid()==10001
assert stat.S_IMODE(base.stat().st_mode)==0o700 and base.stat().st_uid==10001
key,=base.iterdir()
marker=keys/'literature.sha256'
def private(p):
    assert p.is_file() and not p.is_symlink() and p.stat().st_nlink==1
    assert p.stat().st_uid==10001 and not p.stat().st_mode & 0o077
private(key);private(marker)
raw=key.read_bytes()
bound=marker.read_bytes()
assert raw.strip() not in bound and hashlib.sha256(raw.strip()).hexdigest().encode()==bound.strip()
other={p.name:p.read_bytes() for p in keys.iterdir() if p!=marker}
assert 'installed' in other and not any(raw.strip() in b for b in other.values())
def boot(expect):
    seen=[]
    def capture(*args,**kw):
        settings=Settings()
        assert settings.jwt_active_kid=='local'
        try:page=Pagination.configured(settings)
        except ApplicationError as exc:
            assert exc.code=='PAGINATION_UNAVAILABLE'
            page=None
        seen.append(page)
    with patch.dict(os.environ),patch.object(q,'state',return_value='existing'),\
            patch.object(uvicorn,'run',capture):
        q.api()
    assert len(seen)==1 and (seen[0] is not None)==expect
    return seen[0]
token=boot(True).issue('continuity',b'account',None)[0]
def snapshot():
    return {p:(p.lstat().st_mode,p.lstat().st_ino,p.read_bytes() if not p.is_symlink()
        else os.readlink(p)) for p in [*base.iterdir(),*keys.iterdir()]}
def reject():
    before=snapshot()
    boot(False)
    assert before==snapshot()
def restore(path,value):
    path.unlink(missing_ok=True)
    with path.open('xb') as f:f.write(value)
    path.chmod(0o600)
old=os.umask(0o077)
try:
    for path,valid in ((key,raw),(marker,bound)):
        path.unlink()
        reject()
        restore(path,b'broken')
        reject()
        restore(path,valid)
        path.chmod(0o644)
        reject()
        path.chmod(0o600)
        linked(path,valid,reject)
    restore(key,Fernet.generate_key())
    reject()
    restore(key,raw)
    assert boot(True).open(token,b'account')=='continuity'
    # The two existing volumes now represent an old installation, with no pagination yet.
    key.unlink();marker.unlink()
    (base/'.partial').write_bytes(b'partial')
    reject()
    (base/'.partial').unlink()
    with q.locked(keys):
        try:boot(False)
        except BlockingIOError:pass
        assert not marker.exists() and not list(base.iterdir())
    page=boot(True)
    private(marker)
    fresh,=base.iterdir()
    private(fresh)
    assert fresh.read_bytes()!=raw
    issued=page.issue('fresh',b'account',None)[0]
    assert boot(True).open(issued,b'account')=='fresh'
    assert {p.name:p.read_bytes() for p in keys.iterdir() if p!=marker}==other
finally:
    if key.is_symlink() or key.is_file():key.unlink()
    if marker.is_symlink() or marker.is_file():marker.unlink()
    restore(key,raw);restore(marker,bound)
    os.umask(old)
assert boot(True).open(token,b'account')=='continuity'
print('restored')
"""


def test_count_has_pagination_even_when_disabled(lab):
    lab.call(
        "GET",
        "literature-counts",
        params=FILTERS | {"source_version": 1},
        expect=(409, "SOURCE_DISABLED"),
    )


def test_boot_keeps_independent_keys(lab):
    assert lab.exec("api", "import os;print(os.path.ismount('/run/literature-key'))") == "True"
    assert lab.exec("api", LINK_CASE + VOLUME_CASES) == "restored"


def test_connection_test_entry(lab):
    # The lab replaces both seed URLs with aliases before the first call.
    if not lab.new:
        assert (
            lab.exec("api", "import os; print(os.getenv('LITERATURE_EGRESS_VERIFIED'))") == "None"
        )
        lab.call("POST", ONE + "/test", {"version": 1})
        pytest.fail("unverified R5 unexpectedly sent a request")
    # No network operation on either host until the fixture is selected.
    for field in ["website", "api_base_url"]:
        for host in ["protected.example.org", "inside.example.org"]:
            config = {"api_base_url": BASE + "/v2", "website": BASE, field: "https://" + host}
            lab.call("PATCH", ONE, {"version": 1, "config": config}, expect=INVALID)
            assert lab.source()["version"] == 1


# One genuine request first, then exercise only the local test socket. No
# synthetic command may reach the local HTTPS server, even on a live channel.
RPC = r"""
import asyncio,json,struct,socket,time
from unittest.mock import patch
from app.core.config import Settings
from app.modules.literature.gateway import LiteratureGateway
from app.modules.literature.destination import parse
from app.core.exceptions import ApplicationError

path='/run/literature/egress.sock'
frames=[]
async def check(mismatch):
    conf=Settings()
    if mismatch:conf=conf.model_copy(update={'literature_protected_networks':()})
    gw=LiteratureGateway(conf)
    original=asyncio.open_unix_connection
    async def observe(*args,**kwargs):
        reader,writer=await original(*args,**kwargs)
        capture=bytearray()
        frames.append(capture)
        send=writer.write
        def write(data):
            capture.extend(data)
            send(data)
        writer.write=write
        return reader,writer
    try:
        with patch.object(asyncio,'open_unix_connection',observe):
            await gw.check(parse('https://papers.example.org/v2'),20)
        assert not mismatch
    except ApplicationError as error:
        assert mismatch and error.code=='SOURCE_EGRESS_DISABLED'
    finally:
        await gw.close()
asyncio.run(check(True))
frames.clear()
asyncio.run(check(False))
sample,=[f for f in frames if b'COPD' in f]
assert len(sample)<=32772 and struct.unpack('!I',sample[:4])[0]==len(sample)-4
command=json.loads(sample[4:])
assert isinstance(command,dict)
def submit(data):
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(2)
        peer.connect(path)
        try:
            peer.sendall(data)
            reply=peer.recv(2048)
        except (ConnectionResetError,BrokenPipeError):
            return
        assert b'hitCount' not in reply and b'private-' not in reply
for key,value in [('method','POST'),('headers',{'Origin':'private-marker'}),
                  ('url','https://papers.example.org/v2'),('unknown',True)]:
    assert key not in command
    body=json.dumps(command|{key:value}).encode()
    submit(struct.pack('!I',len(body))+body)
submit(struct.pack('!I',32769))
submit(struct.pack('!I',0))
print(sample.hex())
"""


# Mutate one field only. Keep the original absolute deadline. An exact replay
# *after* both negatives must still reach the fixture, ruling out expiry.
PEER = r"""
import json,os,socket,struct,sys
path,data,case,uid=json.load(sys.stdin)
assert os.getuid()==uid
frame=bytes.fromhex(data)
command=json.loads(frame[4:])
assert type(command['version']) is int
if case=='version':
    command['version']+=1
    body=json.dumps(command,separators=(',',':')).encode()
    frame=struct.pack('!I',len(body))+body
with socket.socket(socket.AF_UNIX) as peer:
    peer.settimeout(3)
    peer.connect(path)
    answer=b''
    try:
        peer.sendall(frame)
        while part:=peer.recv(4096):
            answer+=part
            assert len(answer)<16384
    except (ConnectionResetError,BrokenPipeError):
        assert case!='same'
    assert (b'hitCount' in answer)==(case=='same')
"""
# Verify the two identities at an actual receiver on R5, with no business
# command parser. The receiver only records the uid and the fixture version.
RECORDER = r"""
import os,socket,struct,tempfile,json
with tempfile.TemporaryDirectory(dir='/tmp') as folder:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(folder+'/observe')
        sock.listen()
        sock.settimeout(25)
        print(folder+'/observe',flush=True)
        for index in range(3):
            client,_=sock.accept()
            with client:
                client.settimeout(3)
                _,uid,_=struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                with client.makefile('rb') as reader:
                    n=struct.unpack('!I',reader.read(4))[0]
                    item=json.loads(reader.read(n))
                    print(uid,item['version'],flush=True)
                if index==2:client.sendall(b'hitCount')
"""

PAIR = r"""
import subprocess,sys,struct,json,os
recorder,probe,path,frame=json.load(sys.stdin)
unprivileged=dict(user=10001,group=10001,extra_groups=[])
if recorder:
    rx=subprocess.Popen([sys.executable,'-c',recorder],stdout=subprocess.PIPE,**unprivileged)
    path=rx.stdout.readline().decode().strip()
    assert path.startswith('/tmp/')
    body=b'{"version":7}'
    frame=(struct.pack('!I',len(body))+body).hex()
for case,uid in [('identity',0),('version',10001),('same',10001)]:
    subprocess.run([sys.executable,'-c',probe],check=True,timeout=6,
        input=json.dumps([path,frame,case,uid]).encode(),**(unprivileged if uid else {}))
if recorder:
    assert rx.wait(timeout=5)==0
    assert rx.stdout.read().splitlines()==[b'0 7',b'10001 8',b'10001 7']
print('observed')
"""


def test_fixture_controls(lab):
    assert lab.exec("api", LINK_CASE + LINK_CONTROL) == "both restored"
    assert lab.exec("api", PAIR, json.dumps([RECORDER, PEER, None, None]), uid="0") == "observed"
    baseline = lab.events()
    lab.exec(
        "protected",
        r"""
import http.client,ssl,sys
ctx=ssl.create_default_context(cadata=sys.stdin.read())
for route in ['/v2/search','/initial/search','/v2/extra/search','/v2/search/search','/search']:
    c=http.client.HTTPSConnection('papers.example.org',context=ctx,timeout=3)
    c.request('GET',route+'?query=COPD&format=json&resultType=idlist&pageSize=1',
        headers={'Accept':'application/json','Accept-Encoding':'gzip'})
    c.getresponse().read()
    c.close()
""",
        lab.ca,
    )
    assert lab.events() == [
        *baseline,
        "sni",
        "probe:/v2/search",
        "sni",
        "probe:/initial/search",
        "sni",
        "probe:/v2/extra/search",
        "sni",
        "probe:/v2/search/search",
        "sni",
        "probe:/search",
    ]


def test_controlled_upgrade_and_search(lab):
    before = lab.events()
    saved = lab.call(
        "PATCH",
        ONE,
        {
            "version": 1,
            "config": {"api_base_url": BASE + "/v2", "website": BASE, "timeout_seconds": 3},
        },
    )
    assert not saved["enabled"] and saved["version"] == 2
    assert lab.events() == before
    lab.safety()
    assert lab.events() == before
    frame = lab.exec("api", RPC)
    assert lab.exec("api", PAIR, json.dumps([None, PEER, SOCKET, frame]), uid="0") == "observed"
    assert lab.events() == [*before, "sni", "probe:/v2/search", "sni", "probe:/v2/search"]
    before = lab.events()
    result = lab.call("POST", ONE + "/test", {"version": 2})
    assert result["success"] and lab.events() == [*before, "sni", "probe:/v2/search"]
    assert lab.source()["test_state"] == "success"
    lab.no_leak()
    lab.dc("stop", EGRESS)
    enable = {"version": 2, "enabled": True}
    lab.call("PATCH", ONE + "/status", enable, expect=DISABLED)
    assert not lab.source()["enabled"]
    lab.recreate(EGRESS)
    assert lab.call("PATCH", ONE + "/status", enable)["enabled"]
    time.sleep(1.1)
    assert lab.call("GET", "literature-counts", params=FILTERS)["hit_count"] == 2
    page = FILTERS | {"page_size": 20}
    time.sleep(1.1)
    first = lab.call("GET", "literature-results", params=page)
    token = first["next_cursor"]
    assert token and "private" not in token and first["items"][0]["id"] == "101"
    lab.no_leak()
    lab.recreate("api")
    second = lab.call(
        "GET", "literature-results", params=page, headers={"X-Literature-Cursor": token}
    )
    assert second["items"][0]["id"] == "102"
    events = [
        *before,
        "sni",
        "probe:/v2/search",
        "sni",
        "count:/v2/search",
        "sni",
        "page:/v2/search",
        "sni",
        "next:/v2/search",
    ]
    assert lab.events() == events
    time.sleep(1.1)
    lab.dc("stop", EGRESS)
    lab.call("GET", "literature-counts", params=FILTERS, expect=DISABLED)
    off = lab.call("PATCH", ONE + "/status", {"version": 3, "enabled": False})
    assert not off["enabled"] and off["version"] == 4
    lab.check_audit()
    lab.no_leak()
    lab.recreate(EGRESS)
    assert lab.events() == events
    before = lab.events()
    lab.call("POST", ONE + "/test", {"version": 4})
    assert lab.events() == [*before, "sni", "probe:/v2/search"]
    assert lab.call("PATCH", ONE + "/status", {"version": 4, "enabled": True})["enabled"]
    version = 5
    for route, expect in [
        ("redirect", BAD),
        ("bad", BAD),
        ("large", BAD),
        ("limit", 200),
        ("slow", (504, "SOURCE_TIMEOUT")),
        ("limited", (429, "SOURCE_RATE_LIMITED")),
    ]:
        time.sleep(1.1)
        changed = lab.call(
            "PATCH", ONE, {"version": version, "config": {"api_base_url": BASE + "/" + route}}
        )
        version += 1
        assert changed["version"] == version and not changed["enabled"]
        assert changed["test_state"] == "untested"
        before = lab.events()
        response = lab.call("POST", ONE + "/test", {"version": version}, expect=expect)
        if expect == 200:
            assert response["success"]
        assert lab.events() == [*before, "sni", f"probe:/{route}/search"]
    time.sleep(2.1)
    lab.call(
        "PATCH",
        ONE,
        {
            "version": version,
            "config": {"api_base_url": "https://badcert.example.org/private-path"},
        },
    )
    before = lab.events()
    lab.call("POST", ONE + "/test", {"version": version + 1}, expect=BAD)
    assert lab.events() == [*before, "other"]
    lab.no_leak()
    network_recovery(lab, version + 1)


def network_recovery(lab, version):
    saved = lab.call(
        "PATCH", ONE, {"version": version, "config": {"api_base_url": BASE + "/spaces"}}
    )
    assert saved["version"] == version + 1 and not saved["enabled"]
    time.sleep(1.1)
    prior = lab.events()
    assert lab.call("POST", ONE + "/test", {"version": version + 1})["success"]
    state = lab.call("PATCH", ONE + "/status", {"version": version + 1, "enabled": True})
    assert state["enabled"] and state["version"] == version + 2
    page = FILTERS | {"source_version": version + 2, "page_size": 20}
    time.sleep(1.1)
    first = lab.call("GET", "literature-results", params=page)
    assert first["items"][0]["id"] == "101" and first["next_cursor"]
    assert lab.events() == [*prior, "sni", "probe:/spaces/search", "sni", "page:/spaces/search"]
    before = lab.source()
    stable = {name: lab.dc("ps", "-q", name) for name in ("api", "mysql", "redis")}
    lab.no_leak()
    lab.renew_target_network()
    assert all(cid and lab.dc("ps", "-q", name) == cid for name, cid in stable.items())
    assert lab.source() == before and not lab.events()
    check_access_controls(lab)
    lab.safety()
    assert lab.events() == ["sni"]
    result = lab.call(
        "GET",
        "literature-results",
        params=page,
        headers={"X-Literature-Cursor": first["next_cursor"]},
    )
    assert result["items"][0]["id"] == "102"
    assert lab.events() == ["sni", "sni", "next:/spaces/search"]
    lab.no_leak()
    # Invalid local operator input must not break authentication or allow a request.
    env = lab.model["services"]["api"]["environment"]
    valid = env["LITERATURE_PROTECTED_NETWORKS"]
    env["LITERATURE_PROTECTED_NETWORKS"] = "[true]"
    lab.save()
    lab.recreate("api")
    lab.login()
    assert lab.source() == before
    lab.call("POST", ONE + "/test", {"version": version + 2}, expect=DISABLED)
    off = lab.call("PATCH", ONE + "/status", {"version": version + 2, "enabled": False})
    assert not off["enabled"] and not lab.source()["enabled"]
    assert lab.events() == ["sni", "sni", "next:/spaces/search"]
    lab.no_leak()
    env["LITERATURE_PROTECTED_NETWORKS"] = valid
    lab.save()
    lab.recreate("api")
    assert not lab.source()["enabled"] and lab.events() == ["sni", "sni", "next:/spaces/search"]
