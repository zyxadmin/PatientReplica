"""Run only inside the isolated client/upstream container. No real API or credentials."""
import hashlib
import http.client
import queue
import shutil
import socket
import threading
import time
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

LIMIT = 268435456
AUTHORITY = "localhost:8080"
URL = "/api/v1/ods/import-batches"
SAMPLE = Path("/tmp/sample.xlsx")
HEAD = (b'--ods5b\r\nContent-Disposition: form-data; name="institution_id"\r\n\r\n1\r\n'
        b'--ods5b\r\nContent-Disposition: form-data; name="files"; filename="fiction.xlsx"\r\n'
        b'Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n')
END = b"\r\n--ods5b--\r\n"
HEADERS = {"Host": AUTHORITY, "Origin": "http://" + AUTHORITY, "Cookie": "session=fiction",
           "Idempotency-Key": "fiction", "X-CSRF-Token": "fiction", "Forwarded": "for=example",
           "X-Forwarded-For": "example", "X-Forwarded-Proto": "https",
           "Content-Type": "multipart/form-data; boundary=ods5b"}
arrivals = queue.Queue()
received = queue.Queue()


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        arrivals.put((self.command, self.path))
        count = int(self.headers.get("Content-Length", "0"))
        digest = hashlib.sha256()
        remaining = count
        while remaining:
            part = self.rfile.read(min(remaining, 2**20))
            if not part:
                break
            remaining -= len(part)
            digest.update(part)
        received.put((count - remaining, digest.hexdigest(), self.headers))
        mode = self.headers.get("X-Test-Response")
        if mode == "drop":
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if mode == "stall":
            time.sleep(140)
            return
        self.send_response(202 if self.command == "POST" else 200)
        self.end_headers()
        self.wfile.write(b"fiction")

    do_GET = do_POST


def connect():
    return http.client.HTTPConnection("web", 8080, timeout=135)


def padded(length):
    # Same virtual workbook as T24, without importing or modifying backend tests.
    target = Path("/tmp/fiction.xlsx")
    def build(n):
        shutil.copyfile(SAMPLE, target)
        with ZipFile(target, "a", compression=ZIP_STORED) as archive:
            with archive.open("probe.bin", "w") as member:
                block = bytes(2**20)
                while n:
                    n -= member.write(block[:n])
    build(0)
    build(length - len(HEAD) - len(END) - target.stat().st_size)
    return target


class Proxy(unittest.TestCase):
    def setUp(self):
        self.assertTrue(arrivals.empty() and received.empty(), "unexpected extra upstream write")

    def request(self, method, path, body=b"", **headers):
        with closing(connect()) as conn:
            try:
                conn.request(method, path, body, HEADERS | headers)
            except (BrokenPipeError, ConnectionResetError):
                pass
            response = conn.getresponse()
            return response.status, response.getheader("Content-Type", ""), response.read()

    def check_upstream(self, method, path, length, digest):
        self.assertEqual(arrivals.get(timeout=2), (method, path))
        n, actual, headers = received.get(timeout=2)
        self.assertEqual((n, actual), (length, digest))
        for field in ("Host", "Origin", "Cookie", "Idempotency-Key", "X-CSRF-Token"):
            self.assertEqual(headers.get_all(field), [HEADERS[field]], field)
        for field in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Proto"):
            self.assertIsNone(headers.get_all(field), field)
        if length:
            self.assertEqual(headers["Content-Type"], HEADERS["Content-Type"])
        print("upstream", method, path, n, actual, flush=True)

    def no_upstream(self):
        with self.assertRaises(queue.Empty):
            self.fail(arrivals.get(timeout=0.4))

    def test_routes(self):
        for route in (URL + "?page=2&page_size=10", "/api/v1/health/ready"):
            self.assertEqual(self.request("GET", route)[0], 200)
            self.check_upstream("GET", route, 0, hashlib.sha256().hexdigest())
        self.assertEqual(self.request("GET", "/ods")[0], 200)
        self.assertEqual(self.request("GET", "/assets/nonexistent.js")[0], 404)
        for path in (URL, "/api/v1/health/ready"):
            for host in ("invalid.example", "localhost:8081", "localhost"):
                with self.subTest(path=path, host=host):
                    self.assertEqual(self.request("POST", path, Host=host)[0], 403)
                    self.no_upstream()
                    print("rejected", path, host, 403, flush=True)
        for path in (URL + "/1/void", "/api/v1/sessions"):
            self.assertEqual(self.request("POST", path, b"x" * (2**20 + 1))[0], 413)
        self.no_upstream()

    def test_incomplete(self):
        with closing(connect()) as conn:
            conn.request("POST", URL, HEAD + bytes(65536), HEADERS | {"Content-Length": "900000"})
            self.no_upstream()
        self.no_upstream()

    def test_gateway(self):
        for mode, status in (("drop", 502), ("stall", 504)):
            with self.subTest(mode=mode):
                start = time.monotonic()
                code, mime, _ = self.request("POST", URL, **{"X-Test-Response": mode})
                elapsed = time.monotonic() - start
                print("gateway", mode, code, round(elapsed, 2), flush=True)
                self.check_upstream("POST", URL, 0, hashlib.sha256().hexdigest())
                self.no_upstream()
                self.assertEqual(code, status)
                self.assertNotIn("json", mime)
                if mode == "stall":
                    self.assertTrue(118 <= elapsed < 135)

    def upload(self, length, chunked):
        path = padded(length)
        self.assertEqual(path.stat().st_size + len(HEAD) + len(END), length)
        self.assertLess(path.stat().st_size, LIMIT)
        digest = hashlib.sha256()
        with closing(connect()) as conn, path.open("rb") as xlsx:
            conn.putrequest("POST", URL, skip_host=True)
            for k, v in HEADERS.items():
                conn.putheader(k, v)
            if chunked:
                conn.putheader("Transfer-Encoding", "chunked")
            else:
                conn.putheader("Content-Length", str(length))
            conn.endheaders()

            def send(part):
                digest.update(part)
                if chunked:
                    conn.send(b"%x\r\n" % len(part))
                conn.send(part)
                if chunked:
                    conn.send(b"\r\n")

            try:
                send(HEAD)
                send(xlsx.read(65536))
                self.no_upstream()
                while block := xlsx.read(2**20):
                    send(block)
                send(END)
                if chunked:
                    conn.send(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                # Known oversize can return 413 immediately, still require an HTTP response.
                pass
            response = conn.getresponse()
            response.read()
            print("multipart", length, "chunked", chunked, "status", response.status, flush=True)
            if length > LIMIT:
                self.assertEqual(response.status, 413)
                self.assertNotIn("json", response.getheader("Content-Type", ""))
                self.no_upstream()
            else:
                self.assertEqual(response.status, 202)
                self.check_upstream("POST", URL, length, digest.hexdigest())
                self.no_upstream()
        path.unlink()

    def test_multipart(self):
        for length, chunked in [(2**21, False), (LIMIT, False), (LIMIT + 1, False),
                                (LIMIT, True), (LIMIT + 1, True)]:
            with self.subTest(length=length, chunked=chunked):
                self.upload(length, chunked)


if __name__ == "__main__":
    if hashlib.sha256(SAMPLE.read_bytes()).hexdigest() != "2c8500120d6ce735560434c492e1bb3ba211f32adc7f008b5cc3b29e9c758b0d":
        raise ValueError("wrong virtual workbook")
    server = ThreadingHTTPServer(("0.0.0.0", 8000), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    unittest.main(verbosity=2)
