"""Regressions for meaningful whole-word names and cached vocabulary filtering."""
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mockserver
from englishdomain import names, quality
from englishdomain.config import Config
from englishdomain.db import Database
from englishdomain.pipeline import Finder


class QualityDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(str(Path(self.tmp.name) / 'test.sqlite3'))
        for word, score in [('ateknia', 99), ('apoherm', 98), ('cathetus', 97), ('oscnode', 96), ('submoron', 95), ('logic', 70)]:
            self.db.save_word(word, 'verified', pos='Noun', definition='fixture', labels='', score=score)

    def finder(self, **kwargs):
        return Finder(Config(db_path=self.db.path, min_len=3, max_len=12, research_enabled=False, **kwargs), self.db)

    def test_familiarity_uses_frequency_not_shape_or_score(self):
        self.assertTrue(quality.familiar('logic', '', 3.5))
        self.assertFalse(quality.familiar('logic', 'archaic', 3.5))
        for word in ['ateknia', 'apoherm', 'oscnode', 'cathetus', 'submoron', 'nelfie']:
            self.assertFalse(quality.familiar(word, '', 3.5), word)
            self.assertTrue(quality.familiar(word, '', 0), word)

    def test_filters_cached_words_before_limit_without_deleting_them(self):
        self.assertEqual([r['word'] for r in self.db.pending_words(0, 'si', limit=1, min_word_frequency=3.5)], ['logic'])
        self.assertEqual([r['word'] for r in self.finder()._pool()], ['logic'])
        self.assertEqual(len(self.finder(min_word_frequency=0)._pool()), 6)
        self.assertEqual(len(self.db.known_words(['logic', 'ateknia', 'apoherm', 'cathetus', 'oscnode', 'submoron'])), 6)

    def test_rechecks_and_numbered_bases_also_filtered(self):
        with self.db.conn() as c:
            for word in ('ateknia', 'logic'):
                c.execute("INSERT INTO candidates VALUES (?,?,?,NULL,NULL,'old',0)", (word + '.si', word, 'unverified'))
        self.assertEqual([r['word'] for r in self.db.recheckable_words(0, 'si', 0, 0, limit=1, min_word_frequency=3.5)], ['logic'])
        self.assertEqual([r['word'] for r in self.db.number_base_words(3, 12, min_word_frequency=3.5)], ['logic'])
        self.assertTrue(all(r['word'].startswith('logic') for r in self.finder(number_mode='mixed')._pool()))

    def test_explicit_emerging_search_can_include_unfamiliar_new_words(self):
        self.db.save_trait('ateknia', {'kind': 'label', 'year': None, 'evidence': 'test fixture'})
        self.assertEqual([r['word'] for r in self.finder(kinds='emerging')._pool('emerging')], ['ateknia'])

if __name__ == '__main__':
    unittest.main()
