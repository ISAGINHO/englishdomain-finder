"""Offline numeric-search regressions, including real HTTP checks against the mock registry."""
import csv
import io
import os
import random
import sys
import tempfile
import unittest
from itertools import islice
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import mockserver
from englishdomain import numbered, scoring
from englishdomain.config import Config
from englishdomain.db import Database
from englishdomain.pipeline import Finder


class DigitGeneratorTests(unittest.TestCase):
    def test_width_exhaustion_and_leading_zeros(self):
        for count, zeros, expected in ((1, False, 10), (2, False, 90), (2, True, 100)):
            labels = list(numbered.digit_strings(random.Random(7), count, zeros))
            self.assertEqual(len(set(labels)), expected)
            self.assertTrue(all(len(label) == count and label.isascii() and label.isdigit() for label in labels))
            if not zeros and count > 1:
                self.assertTrue(all(not label.startswith('0') for label in labels))
        self.assertIn('00', list(numbered.digit_strings(random.Random(1), 2, True)))

    def test_large_width_is_lazy_and_placements_exact(self):
        self.assertEqual(len(list(islice(numbered.digit_strings(random.Random(1), 63), 10))), 10)
        for position in numbered.POSITIONS:
            labels = list(numbered.variants('logic', random.Random(3), 1, position))
            self.assertEqual(len(set(labels)), 20 if position == 'either' else 10)
            self.assertTrue(all(sum(c.isdigit() for c in label) == 1 for label in labels))
            if position == 'suffix':
                self.assertTrue(all(label.startswith('logic') for label in labels))
            if position == 'prefix':
                self.assertTrue(all(label.endswith('logic') for label in labels))

    def test_validation_and_scoring(self):
        for cfg in (Config(digit_count=0), Config(digit_count=64), Config(number_mode='bad'),
                    Config(number_mode='mixed', digit_count=60, max_len=9)):
            with self.assertRaises(ValueError):
                numbered.validate(cfg)
        for name in ('1234', '0000', 'logic24', '24logic'):
            score = scoring.score_numbered(name)
            self.assertEqual(score.linguistic, 0)
            row = {'name_kind': 'numeric' if name.isdigit() else 'alphanumeric',
                   **{'s_' + key: getattr(score, key) for key in scoring.WEIGHTS}}
            self.assertAlmostEqual(sum(part['points'] for part in scoring.breakdown(row)), score.total, delta=0.2)


class NumberPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.world = mockserver.World(registered=['2.com'], always_503=['3.com'])
        self.srv = mockserver.start(self.world)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.cfg = Config(db_path=str(Path(self.tmp.name) / 'test.sqlite3'), tld='com', seed=7,
                          number_mode='numeric', digit_count=1, research_enabled=True,
                          min_score=0, target=20, **mockserver.mock_config_overrides(self.world))
        self.db = Database(self.cfg.db_path)

    def run_search(self):
        return Finder(self.cfg, self.db).run()

    def seed_word(self):
        self.db.save_word('logic', 'verified', pos='noun', definition='Study of reasoning',
                          labels='', source_name='Wiktionary', source_url='https://en.wiktionary.org/wiki/logic',
                          score=80)
        self.db.save_candidate('logic.com', 'logic', 'registered', 200, 'Registered bare word')

    def test_numeric_exhaustion_real_rdap_and_no_dictionary_research(self):
        result = self.run_search()
        self.assertEqual(result.stop_reason, 'search_space_exhausted')
        self.assertEqual({r['domain'] for r in result.rows}, {str(i) + '.com' for i in range(10)} - {'2.com', '3.com'})
        self.assertTrue(all(r['name_kind'] == 'numeric' and r['rdap_http_status'] == 404 for r in result.rows))
        self.assertTrue(all(r['domain'] in self.world.rdap_requests for r in result.rows))
        self.assertEqual(self.world.api_requests, [])
        self.assertEqual(self.world.research_requests, [])
        self.assertEqual(self.db.known_words([str(i) for i in range(10)]), set())
        self.assertEqual(self.run_search().rows, [])

    def test_exact_width_restart_and_tld(self):
        self.cfg.digit_count, self.cfg.target = 4, 3
        first, second = self.run_search(), self.run_search()
        self.assertEqual((len(first.rows), len(second.rows)), (3, 3))
        self.assertTrue({r['domain'] for r in first.rows}.isdisjoint(r['domain'] for r in second.rows))
        self.assertTrue(all(len(r['word']) == 4 and r['word'][0] != '0' for r in first.rows + second.rows))
        self.cfg.tld = 'si'
        third = self.run_search()
        self.assertEqual({r['word'] for r in first.rows}, {r['word'] for r in third.rows})

    def test_small_target_does_not_skip_unchecked_numeric_candidates(self):
        last = list(numbered.digit_strings(random.Random(self.cfg.seed), 1))[-1]
        self.world.registered = {f'{i}.com' for i in range(10) if str(i) != last}
        self.world.always_503 = set()
        self.cfg.target = 1
        result = self.run_search()
        self.assertEqual([r['domain'] for r in result.rows], [last + '.com'])

    def test_mixed_discovers_dictionary_bases_on_fresh_database(self):
        self.cfg.number_mode, self.cfg.digit_count, self.cfg.target = 'mixed', 2, 2
        self.cfg.research_enabled = False
        result = self.run_search()
        self.assertEqual(len(result.rows), 2)
        self.assertTrue(self.world.api_requests)
        self.assertTrue(all(sum(c.isdigit() for c in r['word']) == 2 and r['source_url'] for r in result.rows))

    def test_mixed_uses_registered_base_word_and_exact_placement(self):
        self.seed_word()
        self.cfg.number_mode, self.cfg.digit_count, self.cfg.target = 'mixed', 2, 3
        self.cfg.research_enabled = False
        for position in ('suffix', 'prefix', 'either'):
            self.cfg.number_position = position
            result = self.run_search()
            self.assertEqual(len(result.rows), 3)
            for row in result.rows:
                self.assertEqual(row['name_kind'], 'alphanumeric')
                self.assertEqual(sum(c.isdigit() for c in row['word']), 2)
                self.assertIn('logic', row['word'])
                self.assertEqual(row['s_linguistic'], 0)
                if position == 'suffix':
                    self.assertTrue(row['word'].startswith('logic'))
                if position == 'prefix':
                    self.assertTrue(row['word'].endswith('logic'))
        self.assertEqual(self.world.api_requests, [])

    def test_numeric_leading_zero_persists_in_history_watchlist_csv(self):
        self.cfg.digit_count, self.cfg.allow_leading_zeros, self.cfg.target = 2, True, 100
        result = self.run_search()
        self.assertEqual(len(result.rows), 100)
        row = next(r for r in result.rows if r['word'] == '00')
        self.db.favorite_save(row['domain'])
        self.assertIn('00.com', self.db.favorite_domains())
        from app import to_csv
        exported = list(csv.DictReader(io.StringIO(to_csv(result.rows))))
        self.assertTrue(any(r['word'] == '00' and r['domain'] == '00.com' for r in exported))

    def test_numeric_preflight_budget_and_min_score(self):
        self.cfg.tld = 'org'
        result = self.run_search()
        self.assertEqual((result.rows, result.stop_reason), ([], 'rdap_unavailable'))
        self.cfg.tld, self.cfg.max_http_requests = 'com', 2
        result = self.run_search()
        self.assertEqual((result.rows, result.stop_reason), ([], 'request_budget'))
        self.cfg.max_http_requests, self.cfg.min_score = 800, 90
        self.assertEqual(self.run_search().rows, [])

    def test_generated_mixed_names(self):
        self.cfg.number_mode, self.cfg.target, self.cfg.digit_count = 'mixed', 2, 3
        self.cfg.research_enabled = False
        for kind in ('invented', 'roots'):
            self.cfg.kinds = kind
            result = self.run_search()
            self.assertEqual(len(result.rows), 2)
            self.assertTrue(all(r['name_kind'] == 'alphanumeric' and sum(c.isdigit() for c in r['word']) == 3
                                for r in result.rows))


class NumberUITests(unittest.TestCase):
    def test_controls_run_and_default_reset(self):
        from streamlit.testing.v1 import AppTest
        with tempfile.TemporaryDirectory() as tmp:
            world = mockserver.World()
            srv = mockserver.start(world)
            try:
                env = {'EDF_' + key.upper(): str(value) for key, value in mockserver.mock_config_overrides(world).items()}
                env['EDF_DB_PATH'] = str(Path(tmp) / 'ui.sqlite3')
                env['EDF_UI_DEFAULT_MODE'] = 'classic'
                with patch.dict(os.environ, env):
                    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=30).run()
                    def control(group, label):
                        return next(item for item in getattr(app, group) if item.label == label)
                    control('checkbox', 'Use advanced search').check().run()
                    control('selectbox', 'Numbers in domains').select('numeric').run()
                    control('number_input', 'Number of digits').set_value(4).run()
                    control('number_input', 'Domains to find').set_value(2).run()
                    self.assertTrue(control('number_input', 'Minimum letters in name').disabled)
                    self.assertTrue(control('multiselect', 'Kinds of names').disabled)
                    app.button[0].click().run()
                    self.assertFalse(app.exception, [e.value for e in app.exception])
                    rows = Database(env['EDF_DB_PATH']).displayed()
                    self.assertEqual(len(rows), 2)
                    self.assertTrue(all(r['word'].isdigit() and len(r['word']) == 4 for r in rows))
                    control('selectbox', 'Numbers in domains').select('mixed').run()
                    control('selectbox', 'Number placement').select('prefix').run()
                    control('number_input', 'Number of digits').set_value(63).run()
                    self.assertTrue(app.button[0].disabled)
                    control('checkbox', 'Use advanced search').uncheck().run()
                    self.assertFalse(app.button[0].disabled)
                    self.assertFalse(any(item.label == 'Numbers in domains' for item in app.selectbox))
                    self.assertFalse(app.exception)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == '__main__':
    unittest.main()
