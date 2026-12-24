import json
import os
import random
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import mockserver
from online_fixtures import item
from englishdomain.config import Config
from englishdomain.db import Database
from englishdomain.http import Http
from englishdomain.online_roots import OnlineRoots, parse_word, parse_roots, compatible
from englishdomain.pipeline import Finder
from englishdomain.wiktionary import SourceError


class ParsingTests(unittest.TestCase):
    def test_ordinary_sense_not_obscure_secondary_part_of_speech(self):
        smart = parse_word({'word':'smart', 'tags':['adj','n'],
                            'defs':['n\tPain.', 'adj\tIntelligent.']})
        self.assertEqual(next(iter(smart['senses'])), 'adj')
        self.assertTrue(compatible(smart, parse_word(item('data')), 'jja'))
        self.assertFalse(compatible(parse_word(item('clear')), smart, 'jjb'))

    def test_roots_validation(self):
        self.assertEqual(parse_roots('Deep, SMART, deep'), ['deep', 'smart'])
        for text in ['smart-data', '123', '<script>', 'bio-']:
            with self.assertRaises(ValueError):
                parse_roots(text)

    def test_requires_dictionary_lemma_and_usable_sense(self):
        self.assertIsNotNone(parse_word(item('data')))
        for value in [dict(word='madeup', tags=['n']), dict(word='madeup', defs=['n\t(rare) A thing']),
                      dict(word='cuts', defs=['n\t(dated) A punishment.']),
                      dict(word='two', defs=['n\tThe digit 2.']),
                      dict(word='signals', defs=['n\tInformation.'], defHeadword='signal'),
                      dict(word='new york', defs=['n\tA city']), dict(word='Zora', defs=['n\tA name']),
                      dict(word='the', defs=['n\tA letter']), dict(word='zora', defs=['n\tA surname.'])]:
            self.assertIsNone(parse_word(value), value)
        # A standard sense survives even if the same word has another rare sense.
        self.assertIsNotNone(parse_word(dict(word='data', defs=['n\t(rare) A thing', 'n\tInformation.'])))


class OnlineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.world = mockserver.World(registered=['smartdata.si'])
        self.server = mockserver.start(self.world)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.cfg = Config(db_path=str(Path(self.tmp.name)/'test.sqlite3'), kinds='roots', root_words='smart',
                          target=3, min_score=0, min_len=4, max_len=14, seed=7, research_enabled=False,
                          **mockserver.mock_config_overrides(self.world))
        self.db = Database(self.cfg.db_path)

    def source(self):
        return OnlineRoots(self.cfg, self.db, Http(self.cfg, self.db), random.Random(7))

    def test_dynamic_pairs_not_local_inventory(self):
        source = self.source()
        self.assertTrue(source.step())
        self.assertTrue(source.step())
        pairs = source.pairs()
        # These are supplied by the mock provider, not the old editorial table.
        self.assertIn('smartbridge', {p['word'] for p in pairs})
        self.assertTrue(all(p['word'] == p['first']+p['second'] for p in pairs))
        self.assertTrue(all('rel_jja=smart' in p['source_url'] and p['evidence'] for p in pairs))
        self.assertTrue(all('smart' in (p['first'], p['second']) for p in pairs))

    def test_pipeline_sources_rdap_history_and_restart(self):
        first = Finder(self.cfg, self.db).run()
        self.assertEqual(len(first.rows), 3, first.errors)
        calls = len(self.world.datamuse_requests)
        second = Finder(self.cfg, Database(self.cfg.db_path)).run()
        self.assertEqual(len(second.rows), 3)
        self.assertEqual(len(self.world.datamuse_requests), calls)  # unused cached pairs survive
        self.assertTrue({r['domain'] for r in first.rows}.isdisjoint(r['domain'] for r in second.rows))
        for row in first.rows + second.rows:
            self.assertIn(row['domain'], self.world.rdap_requests)
            self.assertNotIn(row['domain'], self.world.registered)
            self.assertEqual(row['name_kind'], 'compound')
            self.assertIn('Datamuse', row['name_evidence'])
            self.assertTrue(row['source_url'])
            self.assertEqual(row['name_evidence_url'], row['source_url'])

    def test_blank_input_discovers_roots_online(self):
        self.cfg.root_words = ''
        result = Finder(self.cfg, self.db).run()
        self.assertEqual(len(result.rows), 3, result.errors)
        self.assertTrue(any('ml' in q for q in self.world.datamuse_requests))
        self.assertTrue(any(any(k.startswith('rel_') for k in q) for q in self.world.datamuse_requests))

    def test_registered_base_does_not_block_numbered_compound(self):
        self.cfg.number_mode, self.cfg.digit_count, self.cfg.number_position = 'mixed', 2, 'prefix'
        result = Finder(self.cfg, self.db).run()
        self.assertEqual(len(result.rows), 3, result.errors)
        for row in result.rows:
            self.assertTrue(row['word'][:2].isdigit())
            self.assertEqual(sum(c.isdigit() for c in row['word']), 2)
            self.assertTrue(row['name_evidence'])

    def test_source_failure_has_no_static_fallback(self):
        self.world.datamuse_status = 403
        result = Finder(self.cfg, self.db).run()
        self.assertEqual(result.rows, [])
        self.assertEqual(result.stop_reason, 'source_failure')
        self.assertTrue(any('Online root/word source' in e for e in result.errors))
        with self.db.conn() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM online_root_queries').fetchone()[0], 0)

    def test_source_rate_limit_is_not_exhaustion(self):
        self.world.datamuse_status = 429
        result = Finder(self.cfg, self.db).run()
        self.assertEqual(result.rows, [])
        self.assertEqual(result.stop_reason, 'online_source_rate_limited')

    def test_bad_response_does_not_complete_query(self):
        source = self.source()
        with patch.object(source, '_get', side_effect=SourceError('bad JSON')):
            with self.assertRaises(SourceError):
                source.step()
        self.assertEqual(source._jobs(), {})

    def test_malformed_provider_payload_is_a_source_error(self):
        from englishdomain.http import Response
        source = self.source()
        for body in ['not json', '{}', '[1]']:
            with patch.object(source.http, 'get', return_value=Response(200,body)):
                with self.assertRaises(SourceError):
                    source.step()
        self.assertEqual(source._jobs(), {})

    def test_saturated_vocabulary_queries_expand_by_prefix(self):
        self.cfg.root_words = ''
        source = self.source()
        source.seed_queries = []
        with self.db.conn() as c:
            for letter in source.letters:
                c.execute('INSERT INTO online_root_queries VALUES (?,?,?,?)',
                          (source.scope,'prefix:'+letter, int(letter=='a'), time.time()))
        with patch.object(source,'_get',return_value=([], 'https://example.test/words')) as request:
            self.assertTrue(source.step())
            pattern=request.call_args.args[0]['sp']
            self.assertTrue(pattern.startswith('a') and pattern.endswith('*') and len(pattern)==3, pattern)

    def test_missing_root_never_substitutes_other_words(self):
        self.cfg.root_words = 'zzzyx'
        result = Finder(self.cfg, self.db).run()
        self.assertEqual(result.rows, [])
        self.assertEqual(result.stop_reason, 'search_space_exhausted')
        self.assertTrue(all(q.get('sp') == 'zzzyx' for q in self.world.datamuse_requests))

    def test_cache_not_filtered_permanently_by_length_or_frequency(self):
        source = self.source()
        source.step(); source.step()
        self.cfg.max_len = 4
        self.assertEqual(source.pairs(), [])
        self.cfg.max_len = 14
        self.assertTrue(source.pairs())
        self.cfg.root_min_frequency = 9
        self.assertEqual(source.pairs(), [])
        self.cfg.root_min_frequency = 0
        self.assertTrue(source.pairs())

    def test_minimum_score_still_applies(self):
        source = self.source()
        source.step(); source.step()
        self.cfg.min_score = 100
        self.assertEqual(Finder(self.cfg,self.db)._online_pool(), [])

    def test_request_budget_applies_to_online_source(self):
        self.cfg.max_http_requests = 3
        result = Finder(self.cfg, self.db).run()
        self.assertEqual(result.stop_reason, 'request_budget')
        self.assertEqual(result.rows, [])

    def test_v4_migration_backs_up_and_preserves_history(self):
        self.db.insert_displayed(dict(domain='logic.si',word='logic',score=80,checked_at='x',displayed_at='x'))
        with self.db.conn() as c:
            for table in ['online_roots','online_word_pairs','online_root_queries']:
                c.execute('DROP TABLE '+table)
        newer = Database(self.cfg.db_path)
        self.assertEqual([r['domain'] for r in newer.displayed()], ['logic.si'])
        self.assertTrue(list(Path(self.tmp.name).glob('test.sqlite3.pre-v4-*.bak')))

    def test_ui_online_controls_and_results(self):
        from streamlit.testing.v1 import AppTest
        env={'EDF_'+k.upper():str(v) for k,v in mockserver.mock_config_overrides(self.world).items()}
        env.update(EDF_DB_PATH=self.cfg.db_path, EDF_RESEARCH_ENABLED='false', EDF_UI_DEFAULT_MODE='classic')
        with patch.dict(os.environ,env):
            app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'app.py'),default_timeout=30).run()
            def control(group,label):
                return next(i for i in getattr(app,group) if i.label==label)
            control('checkbox','Use advanced search').check().run()
            control('multiselect','Kinds of names').set_value(['roots']).run()
            control('text_input','Root / base words (optional)').set_value('smart').run()
            control('number_input','Domains to find').set_value(2).run()
            app.button[0].click().run()
            self.assertFalse(app.exception,[e.value for e in app.exception])
            self.assertEqual(len(self.db.displayed()),2)
            self.assertTrue(all('smart' in r['word'] for r in self.db.displayed()))
            control('text_input','Root / base words (optional)').set_value('smart-data').run()
            self.assertTrue(app.button[0].disabled)


if __name__ == '__main__':
    unittest.main()
