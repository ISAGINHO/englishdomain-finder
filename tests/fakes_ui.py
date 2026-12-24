"""Fakes for the UI tests: engines that stop, crash or leak, a recording feedback callback, a mock AI server."""
from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from englishdomain.ui.fake_engine import FakeEngine  # noqa: E402,F401


class LeakyEngine(FakeEngine):
    """Emits an error and a note that contain a secret, to prove the UI redacts it."""
    secret = ""

    def run(self):
        self.progress({"type": "error", "msg": f"upstream said: bad key {self.secret}"})
        self.progress({"type": "note", "msg": f"using key {self.secret}"})
        return super().run()


class Recorder:
    """feedback_cb stand-in: records every call."""
    def __init__(self):
        self.calls: list[tuple] = []

    def __call__(self, domain, signal, note=""):
        self.calls.append((domain, signal))


class MockAI:
    """Local HTTP server that mimics the three AI APIs and records what it received."""
    def __init__(self, status: int = 200):
        self.requests: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.requests.append({"path": self.path, "headers": dict(self.headers), "body": body.decode()})
                if status != 200:
                    self.send_response(status); self.end_headers(); return
                if "/api/generate" in self.path:
                    out = {"response": "ok"}
                elif "chat/completions" in self.path:
                    out = {"choices": [{"message": {"content": "ok"}}]}
                else:
                    out = {"content": [{"type": "text", "text": "ok"}]}
                data = json.dumps(out).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown(); self.srv.server_close()
