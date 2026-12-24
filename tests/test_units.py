import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fixtures  # noqa: E402
from englishdomain.db import Database, now_iso  # noqa: E402
from englishdomain.scoring import WEIGHTS, brevity, score_word, spelling  # noqa: E402
from englishdomain.rdap import parse_bootstrap, normalize_tld, RdapUnavailable  # noqa: E402
from englishdomain.wiktionary import clean_gloss, normalize_title, parse_english_entry  # noqa: E402


class TitleTests(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_title("logic"), "logic")
        self.assertIsNone(normalize_title("Paris"))         # proper noun
        self.assertIsNone(normalize_title("ice cream"))     # multiword
        self.assertIsNone(normalize_title("caf\u00e9"))      # not plain a-z; never folded to "cafe"
        self.assertIsNone(normalize_title("co-op"))


class ParserTests(unittest.TestCase):
    def test_clean_gloss_templates_and_links(self):
        text, labels = clean_gloss("{{lb|en|dated|rare}} [[knowledge]], {{l|en|skill}} ''(of [[art|arts]])''")
        self.assertEqual(text, "knowledge, skill (of arts)")
        self.assertEqual(labels, ["dated", "rare"])

    def test_good_entry(self):
        e, why = parse_english_entry("logic", fixtures.all_pages()["logic"])
        self.assertIsNone(why)
        self.assertEqual(e.pos, "Noun")
        self.assertIn("reasoning", e.definition)

    def test_rejections(self):
        pages = fixtures.all_pages()
        for title, reason in (("minds", "inflected_form_only"), ("signals", "inflected_form_only"),
                              ("computed", "inflected_form_only"), ("slurword", "unsuitable_labels_only"),
                              ("cpu", "unsuitable_labels_only"), ("teh", "unsuitable_labels_only"),
                              ("thee", "unsuitable_labels_only"), ("mina", "no_english_section"),
                              ("latinism", "no_english_section"), ("Paris", "not_a_common_word_lemma")):
            self.assertEqual(parse_english_entry(title, pages[title])[1], reason, title)
        self.assertEqual(parse_english_entry("zzz", None)[1], "page_missing")

    def test_english_section_isolated_from_other_languages(self):
        e, _ = parse_english_entry("mind", fixtures.all_pages()["mind"])
        self.assertNotIn("unrelated", e.definition)
        self.assertNotIn("other", e.definition)

    def test_a_form_of_phrase_is_not_mistaken_for_inflection(self):
        wt = "==English==\n===Noun===\n# a [[form]] of [[knowledge]]\n"
        self.assertIsNone(parse_english_entry("x", wt)[1])


class BootstrapTests(unittest.TestCase):
    BODY = ('{"services": [[["com","net"],["http://a.example/rdap","https://a.example/rdap/"]],'
            '[["si"],["https://si.example/"]], [["nourl"],[]], [["xn--p1ai"],["https://x/"]], [["org"],["ftp://x/"]]]}')

    def test_usable_tlds_only(self):
        m = parse_bootstrap(self.BODY)
        self.assertEqual(sorted(m), ["com", "net", "si"])          # no URL / IDN / non-http => not offered
        self.assertEqual(m["com"], "https://a.example/rdap/")      # https preferred, trailing slash added

    def test_malformed_bootstrap_is_unavailable(self):
        with self.assertRaises(RdapUnavailable):
            parse_bootstrap("not json")
        with self.assertRaises(RdapUnavailable):
            parse_bootstrap('{"nope": 1}')

    def test_tld_validation(self):
        self.assertEqual(normalize_tld(".COM"), "com")
        for bad in ("", "c", "co.uk", "xn--p1ai", "com/x", "a b"):
            with self.assertRaises(RdapUnavailable):
                normalize_tld(bad)


class ScoringTests(unittest.TestCase):
    def test_weights_sum_to_100(self):
        self.assertEqual(sum(WEIGHTS.values()), 100)
        self.assertEqual(WEIGHTS, {"linguistic": 30, "brevity": 20, "memorability": 20,
                                   "brandability": 20, "spelling": 10})

    def test_range_and_ordering(self):
        for w in ("lux", "nodus", "scientia", "intellectus"):
            s = score_word(w, "knowledge, mind", [])
            self.assertTrue(0 <= s.total <= 100, (w, s))
        self.assertGreater(brevity("lux"), brevity("scientia"))
        self.assertGreater(spelling("nodus"), spelling("physica"))
        self.assertGreater(score_word("nodus", "knot, node, network", []).total,
                           score_word("intellectus", "knot, node, network", []).total)

    def test_authenticity_and_relevance_matter(self):
        base = score_word("nodus", "knowledge", []).linguistic
        self.assertGreater(base, score_word("nodus", "knowledge", ["dated"]).linguistic)
        self.assertGreater(base, score_word("nodus", "knowledge", ["slang"]).linguistic)
        self.assertEqual(score_word("nodus", "a farmer", []).relevance, 0.0)
        self.assertGreater(base, score_word("nodus", "a farmer", []).linguistic)


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = Database(os.path.join(self.tmp, "t.sqlite3"))

    def row(self, domain="nodus.si", word="nodus"):
        return {"domain": domain, "word": word, "score": 50.0, "checked_at": now_iso(),
                "displayed_at": now_iso()}

    def test_displayed_unique_by_constraint(self):
        self.assertTrue(self.db.insert_displayed(self.row()))
        self.assertFalse(self.db.insert_displayed(self.row()))
        self.assertTrue(self.db.insert_displayed(self.row(domain="nodus.com")))   # same word, other TLD
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.conn() as c:
                c.execute("INSERT INTO displayed(domain,word,score,checked_at,displayed_at) VALUES "
                          "('nodus.si','x',1,'a','b')")

    def test_displayed_is_permanent(self):
        self.db.insert_displayed(self.row())
        with self.assertRaises(sqlite3.DatabaseError):
            with self.db.conn() as c:
                c.execute("DELETE FROM displayed")
        with self.assertRaises(sqlite3.DatabaseError):
            with self.db.conn() as c:
                c.execute("UPDATE displayed SET domain='x.si'")
        self.assertEqual(len(self.db.displayed()), 1)

    def test_persists_across_connections(self):
        self.db.insert_displayed(self.row())
        again = Database(self.db.path)
        self.assertEqual(again.displayed_domains(), {"nodus.si"})

    def test_pending_excludes_checked_and_displayed(self):
        for w, s in (("aaa", 60), ("bbb", 50), ("ccc", 40)):
            self.db.save_word(w, "verified", definition="x", score=s)
        self.db.save_candidate("bbb.si", "bbb", "registered", 200, "x")
        self.db.insert_displayed(self.row("ccc.si", "ccc"))
        self.assertEqual([w["word"] for w in self.db.pending_words(0, "si")], ["aaa"])
        # the same words are still pending for another TLD: state is per domain, not per word
        self.assertEqual([w["word"] for w in self.db.pending_words(0, "com")], ["aaa", "bbb", "ccc"])

    def test_query_log_is_unique(self):
        self.db.mark_query("wiktionary", "concept", "q", 0, 5)
        self.db.mark_query("wiktionary", "concept", "q", 0, 5)
        self.assertTrue(self.db.query_done("wiktionary", "q", 0))
        self.assertFalse(self.db.query_done("wiktionary", "q", 50))


if __name__ == "__main__":
    unittest.main()
