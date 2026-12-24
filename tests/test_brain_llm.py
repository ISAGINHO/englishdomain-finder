import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fakes_brain import FakeLexicon  # noqa: E402
from englishdomain.brain import AnthropicLLM, NullLLM, OllamaLLM, OpenAICompatLLM, get_llm, test_connection  # noqa: E402
from englishdomain.brain.director import Director, parse_json  # noqa: E402
from englishdomain.brain.settings import BrainSettings  # noqa: E402
from englishdomain.brain.state import BrainDB  # noqa: E402
from englishdomain.contracts import LLMError  # noqa: E402
from englishdomain.db import Database  # noqa: E402


class _H(BaseHTTPRequestHandler):
    log: list = []
    fail_first = 0

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _H.log.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        if self.path.startswith("/boom"):
            self.send_response(400)
            self.end_headers()
            return
        if _H.fail_first > 0:
            _H.fail_first -= 1
            self.send_response(503)
            self.end_headers()
            return
        if self.path.endswith("/api/chat"):
            out = {"message": {"content": "ollama-ok"}}
        elif self.path.endswith("/chat/completions"):
            out = {"choices": [{"message": {"content": "compat-ok"}}]}
        else:
            out = {"content": [{"type": "text", "text": "anthropic-ok"}]}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _H)
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        _H.log.clear()
        _H.fail_first = 0

    def test_ollama(self):
        llm = OllamaLLM(self.url, "m1")
        self.assertEqual(llm.complete("hi", system="s", json_mode=True), "ollama-ok")
        path, _, body = _H.log[0]
        self.assertEqual((path, body["model"], body["format"], body["stream"]), ("/api/chat", "m1", "json", False))
        self.assertEqual(body["messages"][0]["role"], "system")

    def test_openai_compat_and_key(self):
        llm = OpenAICompatLLM(self.url, "sekret", "mm")
        self.assertEqual(llm.complete("hi", json_mode=True), "compat-ok")
        _, hdr, body = _H.log[0]
        self.assertEqual(hdr["authorization"], "Bearer sekret")
        self.assertEqual(body["response_format"], {"type": "json_object"})

    def test_anthropic_and_one_retry(self):
        llm = AnthropicLLM("k", "claude-x", self.url + "/v1/messages")
        _H.fail_first = 1
        self.assertEqual(llm.complete("hi", system="sys"), "anthropic-ok")
        self.assertEqual(len(_H.log), 2)                       # one retry after the 503
        _, hdr, body = _H.log[-1]
        self.assertEqual((hdr["x-api-key"], body["system"], body["max_tokens"]), ("k", "sys", 800))

    def test_errors_become_llmerror_and_no_retry_on_4xx(self):
        with self.assertRaises(LLMError):
            OllamaLLM(self.url + "/boom", "m").complete("x")
        self.assertEqual(len(_H.log), 1)
        with self.assertRaises(LLMError):
            OllamaLLM("http://127.0.0.1:1", "m", timeout=1).complete("x")
        with self.assertRaises(LLMError):
            NullLLM().complete("x")

    def test_get_llm_selection_and_test_connection(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(get_llm(None, None).available)
            self.assertFalse(get_llm("anthropic", None).available)       # no key -> null, never raises
            self.assertFalse(get_llm("???", None).available)
            self.assertFalse(get_llm("auto", None).available)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}, clear=True):
            self.assertEqual(get_llm("auto", None).name.split(":")[0], "anthropic")
        ok, msg = test_connection(OllamaLLM(self.url, "m1"))
        self.assertTrue(ok, msg)
        ok, msg = test_connection(OllamaLLM("http://127.0.0.1:1", "m1", timeout=1))
        self.assertFalse(ok)
        self.assertFalse(test_connection(NullLLM())[0])


class FakeLLM:
    name, available = "fake", True

    def __init__(self, replies):
        self.replies, self.calls = list(replies), 0

    def complete(self, prompt, system="", max_tokens=800, json_mode=False):
        self.calls += 1
        r = self.replies.pop(0) if self.replies else "{}"
        if isinstance(r, Exception):
            raise r
        return r


def director(llm, lex=None, **kw):
    db = Database(os.path.join(tempfile.mkdtemp(), "d.db"))
    notes: list = []
    return Director(llm, BrainDB(db), lex or FakeLexicon(), BrainSettings(**kw), notes.append), notes


class DirectorTests(unittest.TestCase):
    def test_parse_json_is_defensive(self):
        self.assertEqual(parse_json('Sure!\n```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(parse_json('noise [1,2] noise'), [1, 2])
        self.assertIsNone(parse_json("not json"))
        self.assertIsNone(parse_json(None))

    def test_parse_brief_heuristic_without_llm(self):
        d, _ = director(NullLLM())
        b = d.parse_brief("short AI names that sound classical, avoid cyber, between 5 and 7 letters")
        self.assertEqual((b.min_len, b.max_len), (5, 7))
        self.assertIn("ai_tech", b.themes)
        self.assertIn("classical", b.style)
        self.assertIn("cyber", b.avoid)
        self.assertEqual(d.parse_brief("").themes, ())

    def test_parse_brief_with_llm_is_validated(self):
        reply = json.dumps({"themes": ["Ocean Waves", "ai_tech"], "style": ["soft", "bogus"], "min_len": 9, "max_len": 3,
                            "avoid": ["Foo"], "keywords": ["tide"]})
        d, _ = director(FakeLLM([reply]))
        b = d.parse_brief("calm sea names")
        self.assertEqual((b.min_len, b.max_len), (3, 9))               # swapped, bounded
        self.assertEqual(b.style, ("soft",))
        self.assertIn("ocean_waves", b.themes)
        self.assertEqual(b.avoid, ("foo",))

    def test_parse_brief_with_failing_llm_falls_back(self):
        d, notes = director(FakeLLM([LLMError("down")]))
        b = d.parse_brief("business names under 6 letters")
        self.assertEqual(b.max_len, 6)
        self.assertIn("business_finance", b.themes)
        self.assertTrue(notes)

    def test_propose_roots_validation_and_learn(self):
        lex = FakeLexicon(vocab=("mind", "new", "neuro"))
        items = [{"text": "neuro", "kind": "combining", "meaning": "nerve", "origin": "greek"},      # known word list
                 {"text": "cogni", "kind": "root", "meaning": "mind", "origin": "latin"},           # soft path: gloss is a word
                 {"text": "fuckr", "kind": "root", "meaning": "mind", "origin": "latin"},           # vulgar
                 {"text": "x1", "kind": "root", "meaning": "mind", "origin": "latin"},              # not a-z
                 {"text": "zzzzzzzzz", "kind": "root", "meaning": "mind", "origin": "latin"},       # too long
                 {"text": "blorp", "kind": "word", "meaning": "nonsense", "origin": "english"},     # unknown word
                 {"text": "mind", "kind": "word", "meaning": "mind", "origin": "english"},          # already have
                 "junk"]
        d, _ = director(FakeLLM([json.dumps({"roots": items})]), lex)
        got = d.propose_roots("mind_knowledge", have=["mind"])
        self.assertEqual([m.text for m in got], ["neuro", "cogni"])
        self.assertTrue(all(m.source == "llm" for m in got))
        self.assertEqual([m.text for m in lex.learned], ["neuro", "cogni"])

    def test_budget_and_cache(self):
        llm = FakeLLM(['{"roots": []}', '{"roots": []}'])
        d, _ = director(llm, llm_calls=1)
        d.propose_roots("a")
        self.assertEqual(llm.calls, 1)
        d.propose_roots("b")                                    # budget used up: no call, empty, no crash
        self.assertEqual(llm.calls, 1)
        d.propose_roots("a")                                    # cache hit is free
        self.assertEqual(llm.calls, 1)
        self.assertFalse(d.usable)

    def test_critique_only_uses_known_recipes_and_has_a_heuristic(self):
        arms = [{"recipe": "r1", "theme": "t1", "checks": 120, "successes": 0, "yield": 0.0},
                {"recipe": "r2", "theme": "t1", "checks": 60, "successes": 6, "yield": 0.1}]
        d, _ = director(NullLLM())
        h = d.critique({"arms": arms})
        self.assertEqual((h["push"], h["drop"]), (["r2"], ["r1"]))
        d, _ = director(FakeLLM([json.dumps({"push": ["r1", "evil"], "drop": ["r2", "zzz"], "push_themes": ["t1", "q"]})]))
        c = d.critique({"arms": arms})
        self.assertEqual((c["push"], c["drop"], c["push_themes"]), (["r1"], ["r2"], ["t1"]))


if __name__ == "__main__":
    unittest.main()
