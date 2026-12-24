"""Tiny fakes for the lexicon tests: an Http that serves canned JSON and a WordNet stand-in."""
import json
from types import SimpleNamespace


class FakeHttp:
    def __init__(self, routes=None, fail=False):
        self.routes, self.fail, self.calls = routes or {}, fail, []

    def get(self, url, params=None, use_cache=False, accept="*/*", extra_headers=None):
        self.calls.append((url, dict(params or {})))
        if self.fail:
            raise RuntimeError("network down")
        for pred, body in self.routes.items():
            if pred(url, params or {}):
                return SimpleNamespace(status=200, body=json.dumps(body), headers={}, from_cache=False, url=url)
        return SimpleNamespace(status=404, body="{}", headers={}, from_cache=False, url=url)


def datamuse_route(word_map):
    """{ 'robot': ['automaton','droid'] } -> routes answering ml/rel_trg queries."""
    def pred(url, p):
        return "datamuse" in url and (p.get("ml") or p.get("rel_trg")) in word_map
    return pred


class _Lemma:
    def __init__(self, n): self._n = n
    def name(self): return self._n


class _Syn:
    def __init__(self, d, lemmas, hyper=()):
        self._d, self._l, self._h = d, lemmas, hyper
    def definition(self): return self._d
    def lemmas(self): return [_Lemma(x) for x in self._l]
    def hypernyms(self): return list(self._h)


class FakeWordNet:
    def synsets(self, word):
        if word == "robot":
            return [_Syn("a mechanism that moves; used in factories", ["robot", "automaton"],
                         [_Syn("machine", ["machine", "device"])])]
        return []
