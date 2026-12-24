"""Local mock servers for the availability tests: a UDP DNS server and an RDAP+IANA-bootstrap HTTP server."""
from __future__ import annotations

import json
import socketserver
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONTROLS = {"arnes.si", "gov.si", "google.si"}


class MockDns:
    """UDP DNS on 127.0.0.1:<port>. `registered` names answer NS; others NXDOMAIN unless `lie_nxdomain`
    (everything NXDOMAIN) or `hijack` (everything delegated). `servfail` names answer SERVFAIL."""

    def __init__(self, registered=(), lie_nxdomain=False, hijack=False, servfail=()):
        self.registered = set(registered) | CONTROLS
        self.lie_nxdomain, self.hijack, self.servfail = lie_nxdomain, hijack, set(servfail)
        self.queries: list = []
        outer = self

        class H(socketserver.BaseRequestHandler):
            def handle(self):
                data, sock = self.request
                outer.queries.append(1)
                sock.sendto(outer._answer(data), self.client_address)

        self.srv = socketserver.ThreadingUDPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def _answer(self, q: bytes) -> bytes:
        qid = q[:2]
        i, labels = 12, []
        while q[i]:
            labels.append(q[i + 1:i + 1 + q[i]].decode())
            i += 1 + q[i]
        name, question = ".".join(labels).lower(), q[12:i + 5]
        if name in self.servfail:
            return qid + struct.pack("!HHHHH", 0x8182, 1, 0, 0, 0) + question
        if self.hijack or (name in self.registered and not self.lie_nxdomain):
            rdata = b"\x02ns\xc0\x0c"                              # ns.<name> via compression pointer
            rr = b"\xc0\x0c" + struct.pack("!HHIH", 2, 1, 300, len(rdata)) + rdata
            return qid + struct.pack("!HHHHH", 0x8180, 1, 1, 0, 0) + question + rr
        return qid + struct.pack("!HHHHH", 0x8183, 1, 0, 0, 0) + question   # NXDOMAIN

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()

    @property
    def server(self) -> str:
        return f"127.0.0.1:{self.port}"


class MockRdap:
    """IANA bootstrap (/dns.json) + RDAP (/rdap/domain/<name>) for .si. 200 for registered, 404 otherwise,
    429 (Retry-After: 0) for `rate_limited` names. `calls` records every RDAP domain request."""

    def __init__(self, registered=(), rate_limited=(), always_429=False):
        self.registered = set(registered) | CONTROLS
        self.rate_limited, self.always_429 = set(rate_limited), always_429
        self.calls: list = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, extra=None):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == "/dns.json":
                    return self._send(200, {"services": [[["si"], [f"http://127.0.0.1:{outer.port}/rdap/"]]]})
                name = self.path.rsplit("/", 1)[-1]
                outer.calls.append(name)
                if outer.always_429 or name in outer.rate_limited:
                    return self._send(429, {"errorCode": 429}, {"Retry-After": "0"})
                if name in outer.registered:
                    return self._send(200, {"ldhName": name})
                return self._send(404, {"errorCode": 404})

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()

    @property
    def bootstrap(self) -> str:
        return f"http://127.0.0.1:{self.port}/dns.json"
