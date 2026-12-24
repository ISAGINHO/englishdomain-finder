"""A local HTTP server imitating English Wiktionary's API, the IANA bootstrap file and RDAP services for
.si, .com and .org (the .org service is broken on purpose: it 404s everything). It lets the real HTTP client, retries, caching and pipeline run without internet.

Run standalone (used by the restart test):  python tests/mockserver.py PORT [STATE_JSON]
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, __file__.rsplit("/", 1)[0])
import fixtures  # noqa: E402

CONTROL_REGISTERED = {"arnes.si", "gov.si", "google.si", "google.com", "example.com"}


class World:
    def __init__(self, registered=(), always_503=(), rate_limit_once=(), wiktionary_down=False,
                 rdap_always_404=False, wikipedia=None, github=None, research_down=False,
                 github_rate_limited=False):
        self.pages = fixtures.all_pages()
        self.datamuse_requests = []
        self.datamuse_status = 200
        self.registered = set(registered)
        self.always_503 = set(always_503)
        self.rate_limit_once = set(rate_limit_once)
        self.wiktionary_down = wiktionary_down
        self.rdap_always_404 = rdap_always_404            # a broken service: must fail the preflight
        # market-signal mocks: word -> list of Wikipedia titles / word -> stars of the exact-named repo
        self.wikipedia = wikipedia if wikipedia is not None else {
            "vector": ["Vector (software)", "Vector graphics software", "Vector database technology"],
            "kernel": ["Kernel (operating system) computing"]}
        self.github = github if github is not None else {"vector": 12000, "kernel": 60}
        self.research_down, self.github_rate_limited = research_down, github_rate_limited
        self.research_requests: list[str] = []
        self.rdap_requests: list[str] = []
        self.rdap_services: dict[str, str] = {}           # domain -> which RDAP path served it
        self.api_requests: list[str] = []
        self.search_log: list[tuple[str, str]] = []
        self._rl_seen: set[str] = set()
        self.lock = threading.Lock()
        self.port = None

    # --- fake Wiktionary ---------------------------------------------------
    def search(self, q, offset, limit):
        m = re.search(r"intitle:([a-z]+)\*", q)
        if m:
            hits = sorted(t for t in self.pages if t.startswith(m.group(1)))
        else:
            term = q.replace('incategory:"English lemmas"', "").strip().lower()
            hits = sorted(t for t, w in self.pages.items()
                          if term and (term in w.lower() or term in t))
        return hits[offset:offset + limit]

    def category(self, cat):
        words = {"Category:en:Mathematics": ["vector", "matrix", "tensor", "lemma", "theorem"],
                 "Category:en:Logic": ["logic", "axiom", "deduce"],
                 "Category:en:Computing": ["kernel", "cipher", "socket", "packet"]}
        return words.get(cat, [])


def make_handler(world: World):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, status, body, ctype="application/json", extra=None):
            raw = body.encode() if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            u = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/datamuse/words":
                from online_fixtures import answer
                world.datamuse_requests.append(qs)
                return self._send(world.datamuse_status, json.dumps(answer(qs)), extra={"Retry-After": "0"})
            if u.path == "/w/api.php":
                return self.wiktionary(qs)
            if u.path in ("/wikipedia/w/api.php", "/github/search/repositories"):
                return self.research(u.path, qs)
            if u.path == "/bootstrap.json":
                svc = {"version": "1.0", "services": [
                    [["net"], ["https://rdap.example/"]],
                    [["si"], [f"http://127.0.0.1:{world.port}/rdap/"]],
                    [["com"], [f"http://127.0.0.1:{world.port}/rdap-com/"]],
                    [["org"], [f"http://127.0.0.1:{world.port}/rdap-org/"]],   # service that 404s everything
                    [["nourl"], []],                                          # advertised without any URL
                    [["xn--p1ai"], [f"http://127.0.0.1:{world.port}/rdap/"]]]}   # IDN: not offered
                return self._send(200, json.dumps(svc))
            if u.path.startswith("/rdap-org/domain/"):
                with world.lock:
                    world.rdap_requests.append(u.path.rsplit("/", 1)[1])
                return self._send(404, json.dumps({"errorCode": 404}), "application/rdap+json")
            if u.path.startswith(("/rdap/domain/", "/rdap-com/domain/")):
                return self.rdap(u.path.rsplit("/", 1)[1], u.path.split("/")[1])
            self._send(404, "not found", "text/plain")

        def research(self, path, qs):
            with world.lock:
                world.research_requests.append(path)
            if world.research_down:
                return self._send(503, "down", "text/plain", {"Retry-After": "0"})
            if path.startswith("/wikipedia"):
                word = re.search(r'"([a-z]+)"', qs.get("srsearch", "")).group(1)
                hits = [{"title": t, "snippet": f"a <span>{t}</span> used in software and computing"}
                        for t in world.wikipedia.get(word, [])]
                hits.append({"title": word.capitalize(), "snippet": "plain dictionary article about software"})
                return self._send(200, json.dumps({"query": {"search": hits}}))
            if world.github_rate_limited:
                return self._send(403, json.dumps({"message": "rate limit"}), extra={"X-RateLimit-Remaining": "0"})
            word = qs.get("q", "").split(" ")[0]
            items = [{"name": word, "full_name": f"acme/{word}", "html_url": f"https://github.com/acme/{word}",
                      "stargazers_count": world.github[word]}] if word in world.github else []
            items.append({"name": word + "-utils", "full_name": f"x/{word}-utils",
                          "html_url": "https://github.com/x/utils", "stargazers_count": 99999})
            return self._send(200, json.dumps({"items": items}))

        def wiktionary(self, qs):
            with world.lock:
                world.api_requests.append(self.path)
            if world.wiktionary_down:
                return self._send(503, "down", "text/plain", {"Retry-After": "0"})
            if qs.get("list") == "search":
                with world.lock:
                    world.search_log.append((qs["srsearch"], qs.get("sroffset", "0")))
                hits = world.search(qs["srsearch"], int(qs.get("sroffset", 0)), int(qs.get("srlimit", 50)))
                return self._send(200, json.dumps({"query": {"search": [{"title": t} for t in hits]}}))
            if qs.get("list") == "categorymembers":
                mem = world.category(qs["cmtitle"])
                return self._send(200, json.dumps({"query": {"categorymembers": [{"title": t} for t in mem]}}))
            if qs.get("prop") == "revisions":
                pages = []
                for t in qs["titles"].split("|"):
                    if t in world.pages:
                        pages.append({"title": t, "revisions": [{"slots": {"main": {"content": world.pages[t]}}}]})
                    else:
                        pages.append({"title": t, "missing": True})
                return self._send(200, json.dumps({"query": {"pages": pages}}))
            self._send(200, json.dumps({"error": {"info": "unsupported mock request"}}))

        def rdap(self, name, service="rdap"):
            with world.lock:
                world.rdap_requests.append(name)
                world.rdap_services[name] = service
                first_rl = name in world.rate_limit_once and name not in world._rl_seen
                if first_rl:
                    world._rl_seen.add(name)
            if first_rl:
                return self._send(429, "{}", extra={"Retry-After": "0"})
            if name in world.always_503:
                return self._send(503, "{}", extra={"Retry-After": "0"})
            if world.rdap_always_404:
                return self._send(404, json.dumps({"errorCode": 404}), "application/rdap+json")
            if name in CONTROL_REGISTERED or name in world.registered:
                return self._send(200, json.dumps({"objectClassName": "domain", "ldhName": name}),
                                  "application/rdap+json")
            self._send(404, json.dumps({"errorCode": 404, "title": "Not Found"}), "application/rdap+json")

    return H


def start(world: World, port: int = 0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(world))
    world.port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def mock_config_overrides(world: World) -> dict:
    base = f"http://127.0.0.1:{world.port}"
    return {"datamuse_api": base + "/datamuse/words", "min_word_frequency": 0.0, "wiktionary_api": base + "/w/api.php", "wiktionary_wiki": base + "/wiki/",
            "rdap_bootstrap": base + "/bootstrap.json",
            "min_interval": 0.0, "wiktionary_interval": 0.0, "wiktionary_429_default_wait": 0.0, "backoff_base": 0.01, "timeout": 5.0, "max_rounds": 400,
            "max_http_requests": 4000, "max_seconds": 120.0, "cache_ttl_hours": 1.0,
            "research_wikipedia_api": base + "/wikipedia/w/api.php",
            "research_wikipedia_wiki": base + "/wikipedia/wiki/",
            "research_github_api": base + "/github", "research_github_interval": 0.0}


if __name__ == "__main__":
    port = int(sys.argv[1])
    state = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else {}
    w = World(registered=state.get("registered", []), always_503=state.get("always_503", []))
    srv = start(w, port)
    print("mock server on", w.port, flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
