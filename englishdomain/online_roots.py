"""On-demand English base words and evidenced word pairs from the Datamuse API.

No hand-written inventory of roots or allowed pairs. Dictionary metadata comes
from the provider's WordNet/Wiktionary data; relationships come from its corpus.
Successful queries and unused pairs persist, so later runs expand the vocabulary.
"""
from __future__ import annotations

import json
import re
import string
import time
import urllib.parse
from collections import deque

from . import lexicon, quality
from .wiktionary import SourceError

SCHEMA = """
CREATE TABLE IF NOT EXISTS online_roots (
    scope TEXT NOT NULL, word TEXT NOT NULL, senses TEXT NOT NULL,
    source_url TEXT NOT NULL, checked_epoch REAL NOT NULL,
    PRIMARY KEY (scope, word)
);
CREATE TABLE IF NOT EXISTS online_word_pairs (
    scope TEXT NOT NULL, first TEXT NOT NULL, second TEXT NOT NULL,
    relation TEXT NOT NULL, source_url TEXT NOT NULL, checked_epoch REAL NOT NULL,
    PRIMARY KEY (scope, first, second, relation)
);
CREATE TABLE IF NOT EXISTS online_root_queries (
    scope TEXT NOT NULL, job TEXT NOT NULL, saturated INTEGER NOT NULL DEFAULT 0,
    checked_epoch REAL NOT NULL, PRIMARY KEY (scope, job)
);
"""
RELATIONS = ('jja', 'jjb', 'bga', 'bgb')
RELATION_LABELS = {
    'jja': 'adjective + noun usage', 'jjb': 'adjective + noun usage',
    'bga': 'frequent word sequence', 'bgb': 'frequent word sequence',
}
STOPWORDS = set('a an the and or but if then than as at by for from in into of on onto to with without '
                'i me my mine we us our ours you your yours he him his she her hers it its they them their '
                'this that these those who whom whose which what when where why how is are was were be '
                'been being am do does did have has had not no yes can could may might shall should will '
                'would must such some any each every all both either neither other another very more most '
                'less least much many also only just too so yet even ever never always here there upon '
                'above below aforesaid aforementioned latter former preceding subsequent '
                'one two three four five six seven eight nine ten'.split())
UNSUITABLE = re.compile(r'\b(?:obsolete|archaic|dated|historical|dialectal|rare|uncommon|offensive|derogatory|vulgar|slur|nonstandard)\b', re.I)
FORM_ONLY = re.compile(r'^(?:(?:plural|singular|past|present|simple|third.person|participle|comparative|superlative|'
                       r'alternative|obsolete|archaic|spelling|form|inflection)\s+)+(?:of|form of)\b|'
                       r'^(?:initialism|acronym|abbreviation|misspelling|surname|a surname|a male given name|'
                       r'a female given name|a given name)\b', re.I)


def parse_roots(raw: str) -> list[str]:
    roots = list(dict.fromkeys(s.lower() for s in re.split(r'[,\s]+', raw.strip()) if s))
    if len(roots) > 20 or any(not re.fullmatch(r'[a-z]{2,28}', w) for w in roots):
        raise ValueError('Enter up to 20 complete English root/base words, using letters only, separated by commas.')
    return roots


def parse_word(item: dict) -> dict | None:
    """Require an intact English lemma with a usable dictionary sense, not a spelling guess."""
    word = item.get('word')
    if not isinstance(word, str) or not re.fullmatch(r'[a-z]{2,28}', word) or word in STOPWORDS:
        return None
    if item.get('defHeadword') and (not isinstance(item['defHeadword'], str) or item['defHeadword'].lower() != word):
        return None
    senses = {}
    for definition in item.get('defs', []) if isinstance(item.get('defs'), list) else []:
        if not isinstance(definition, str) or '\t' not in definition:
            continue
        pos, gloss = definition.split('\t', 1)
        gloss = re.sub(r'\s+', ' ', gloss).strip()
        if pos not in ('n', 'v', 'adj', 'adv') or not gloss:
            continue
        labels = re.match(r'^\([^)]*\)', gloss)
        if labels and UNSUITABLE.search(labels.group()):
            continue
        plain = re.sub(r'^(?:\([^)]*\)\s*)+', '', gloss)
        if FORM_ONLY.search(plain):
            continue
        senses.setdefault(pos, []).append(gloss[:240])
    if not senses:
        return None
    # The provider orders POS tags by popularity in context. Preserve that order
    # so e.g. the everyday adjective "smart" is not used as the obscure noun "pain".
    tags = item.get('tags') if isinstance(item.get('tags'), list) else []
    primary = next((p for p in tags if isinstance(p, str) and p in senses), next(iter(senses)))
    ordered = [primary] + [p for p in senses if p != primary]
    return {'word': word, 'senses': {p: senses[p][:4] for p in ordered}}


def compatible(first: dict, second: dict, relation: str) -> bool:
    if first['word'] == second['word']:
        return False
    a, b = next(iter(first['senses'])), next(iter(second['senses']))
    if relation in ('jja', 'jjb'):
        return a == 'adj' and b == 'n'
    return (a, b) in [('adj', 'n'), ('n', 'n'), ('v', 'n'), ('adv', 'v'), ('adv', 'adj')]


class OnlineRoots:
    def __init__(self, cfg, db, http, rng):
        self.cfg, self.db, self.http, self.rng = cfg, db, http, rng
        self.explicit = parse_roots(cfg.root_words)
        self.scope = json.dumps({'topic': cfg.topic, 'roots': sorted(self.explicit)}, sort_keys=True)
        host = urllib.parse.urlparse(cfg.datamuse_api).netloc
        http.serialize_host(host)
        http.host_interval[host] = max(0.5, cfg.min_interval) if host == 'api.datamuse.com' else cfg.min_interval
        http.host_rate_policy[host] = (5.0, 120.0)
        seeds = lexicon.TOPICS.get(cfg.topic, lexicon.TOPICS['any'])['seeds']
        if not seeds:
            seeds = list(dict.fromkeys(w for words in lexicon.CATEGORIES.values() for w in words))
        self.seed_queries = list(seeds)
        rng.shuffle(self.seed_queries)
        self.letters = list(string.ascii_lowercase)
        rng.shuffle(self.letters)
        self.last_job = ''

    def _get(self, params):
        params = {**params, 'md': 'dp', 'max': 1000}
        response = self.http.get(self.cfg.datamuse_api, params, use_cache=True, accept='application/json')
        if response.status != 200:
            raise SourceError(f'Online word source (Datamuse) returned HTTP {response.status}.')
        try:
            data = json.loads(response.body)
        except (ValueError, TypeError) as error:
            raise SourceError('Online word source returned invalid JSON.') from error
        if not isinstance(data, list) or any(not isinstance(i, dict) for i in data):
            raise SourceError('Online word source returned an invalid word list.')
        url = self.cfg.datamuse_api + '?' + urllib.parse.urlencode(params)
        return data, url

    def _jobs(self):
        # Successful jobs are refreshed with the normal dictionary cache lifetime.
        cutoff = time.time() - self.cfg.cache_ttl_hours * 3600
        with self.db.conn() as c:
            return {r['job']: r['saturated'] for r in c.execute(
                'SELECT job,saturated FROM online_root_queries WHERE scope=? AND checked_epoch>=?',
                (self.scope, cutoff))}

    def _words(self):
        with self.db.conn() as c:
            return {r['word']: {'word': r['word'], 'senses': json.loads(r['senses'])}
                    for r in c.execute('SELECT word,senses FROM online_roots WHERE scope=?', (self.scope,))}

    def _save(self, job, raw, url, pairs=()):
        stamp = time.time()
        with self.db.conn() as c:
            for item in raw:
                word = parse_word(item)
                if word:
                    existing = c.execute('SELECT senses FROM online_roots WHERE scope=? AND word=?',
                                         (self.scope, word['word'])).fetchone()
                    if existing and not job.startswith('exact:'):
                        # Keep the anchor's initial sense order across relationship
                        # queries. A contextual metadata response must not silently
                        # reinterpret an explicitly supplied root in another sense.
                        previous = json.loads(existing['senses'])
                        word['senses'] = {**previous, **{p: ds for p, ds in word['senses'].items() if p not in previous}}
                    c.execute('INSERT OR REPLACE INTO online_roots VALUES (?,?,?,?,?)',
                              (self.scope, word['word'], json.dumps(word['senses']), url, stamp))
            for first, second, relation in pairs:
                c.execute('INSERT OR REPLACE INTO online_word_pairs VALUES (?,?,?,?,?,?)',
                          (self.scope, first, second, relation, url, stamp))
            c.execute('INSERT OR REPLACE INTO online_root_queries VALUES (?,?,?,?)',
                      (self.scope, job, int(len(raw) >= 1000), stamp))

    def _eligible(self, word):
        return len(word) <= self.cfg.max_len - 2 and quality.frequency(word) >= self.cfg.root_min_frequency

    def step(self) -> bool:
        """Perform one bounded online query. False means this search frontier is exhausted."""
        jobs, words = self._jobs(), self._words()
        if self.explicit:
            for root in self.explicit:
                job = 'exact:' + root
                if job not in jobs:
                    self.last_job = f'Looking up root/base word: {root}'
                    raw, url = self._get({'sp': root, 'qe': 'sp'})
                    self._save(job, [i for i in raw if i.get('word') == root], url)
                    return True
        anchors = [w for w in words if self._eligible(w) and (not self.explicit or w in self.explicit)]
        self.rng.shuffle(anchors)
        for word in anchors:
            for relation in RELATIONS:
                if relation == 'jja' and next(iter(words[word]['senses'])) != 'adj':
                    continue
                if relation == 'jjb' and next(iter(words[word]['senses'])) != 'n':
                    continue
                job = relation + ':' + word
                if job in jobs:
                    continue
                self.last_job = f'Finding dictionary words that go with {word} ({RELATION_LABELS[relation]})'
                params = {'rel_' + relation: word}
                hints = lexicon.TOPICS.get(self.cfg.topic, lexicon.TOPICS['any'])['seeds'][:5]
                if hints:
                    params['topics'] = ','.join(hints)
                raw, url = self._get(params)
                pairs = []
                for item in raw:
                    partner = parse_word(item)
                    if not partner:
                        continue
                    first, second = (partner, words[word]) if relation in ('jjb', 'bgb') else (words[word], partner)
                    if compatible(first, second, relation):
                        pairs.append((first['word'], second['word'], relation))
                self._save(job, raw, url, pairs)
                return True
        if self.explicit:
            return False
        for seed in self.seed_queries:
            job = 'meaning:' + seed
            if job not in jobs:
                self.last_job = f'Discovering online root/base words related to {seed}'
                raw, url = self._get({'ml': seed})
                self._save(job, raw, url)
                return True
        # Explore the provider vocabulary beyond topic hints. A full 1000-result
        # page is subdivided by spelling prefix, so there is no fixed local list.
        frontier = deque(self.letters)
        while frontier:
            prefix = frontier.popleft()
            job = 'prefix:' + prefix
            if job not in jobs:
                self.last_job = f'Expanding online root/base vocabulary: {prefix}*'
                raw, url = self._get({'sp': prefix + '*'})
                self._save(job, raw, url)
                return True
            if jobs[job] and len(prefix) < min(28, self.cfg.max_len - 2):
                frontier.extend(prefix + letter for letter in self.letters)
        return False

    def pairs(self):
        """Reuse unused evidence-backed pairs; apply current lengths/familiarity at read time."""
        words = self._words()
        with self.db.conn() as c:
            rows = [dict(r) for r in c.execute('SELECT * FROM online_word_pairs WHERE scope=?', (self.scope,))]
        output = []
        for row in rows:
            a, b = row['first'], row['second']
            if a not in words or b not in words or not self._eligible(a) or not self._eligible(b):
                continue
            if not self.cfg.min_len <= len(a + b) <= self.cfg.max_len:
                continue
            if self.explicit and not {a, b}.intersection(self.explicit):
                continue
            first, second = words[a], words[b]
            if not compatible(first, second, row['relation']):
                continue
            pos_a = 'adj' if row['relation'] in ('jja', 'jjb') else next(iter(first['senses']))
            pos_b = 'n' if row['relation'] in ('jja', 'jjb') else next(iter(second['senses']))
            gloss_a = first['senses'][pos_a][0]
            gloss_b = second['senses'][pos_b][0]
            evidence = f"Datamuse {RELATION_LABELS[row['relation']]}: {a} + {b}."
            output.append({**row, 'word': a + b, 'gloss': f'{gloss_a} {gloss_b}',
                           'origin': f'{a.capitalize()}{b.capitalize()} = {a} + {b}. '
                                     f'{a}: {gloss_a} {b}: {gloss_b}', 'evidence': evidence})
        return output
