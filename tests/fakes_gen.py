"""Tiny fakes for the generator tests: a themed FakeLexicon (~140 morphemes + a plain-word vocabulary)."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from englishdomain.contracts import Brief, GenContext, Morpheme  # noqa: E402

T = {"ai": "ai_tech", "sci": "science_math", "mind": "mind_knowledge", "biz": "business_finance",
     "cre": "creative_media", "nat": "nature_energy"}

# text|kind|meaning|origin|themes|freq
TABLE = """
neuro|combining|nerve|greek|ai,mind|0
cogni|combining|thought|latin|mind,ai|0
sophi|combining|wisdom|greek|mind|0
logo|combining|word|greek|mind,cre|0
techno|combining|craft|greek|ai|0
algo|combining|rule|greek|ai,sci|0
cyber|combining|steering|greek|ai|0
astro|combining|star|greek|sci,nat|0
geo|combining|earth|greek|nat,sci|0
bio|combining|life|greek|sci,nat|0
eco|combining|home|greek|nat,biz|0
hydro|combining|water|greek|nat|0
photo|combining|light|greek|cre,nat|0
phono|combining|sound|greek|cre|0
chrono|combining|time|greek|sci|0
psycho|combining|mind|greek|mind|0
anthro|combining|human|greek|mind|0
mega|combining|great|greek|ai|0
nano|combining|dwarf|greek|sci,ai|0
micro|combining|small|greek|sci|0
macro|combining|large|greek|biz|0
auto|combining|self|greek|ai|0
omni|combining|all|latin|ai,biz|0
terra|combining|earth|latin|nat|0
aqua|combining|water|latin|nat|0
luna|combining|moon|latin|nat|0
sola|combining|sun|latin|nat|0
lumen|root|light|latin|cre,nat|0
vita|root|life|latin|nat,sci|0
sci|root|know|latin|sci,mind|0
nova|root|new|latin|sci,cre|0
vox|root|voice|latin|cre|0
opus|root|work|latin|cre,biz|0
nexus|root|link|latin|ai,biz|0
mens|root|mind|latin|mind|0
mnem|root|memory|greek|mind|0
gnos|root|know|greek|mind|0
phil|combining|love|greek|mind|0
morph|root|form|greek|cre,sci|0
kine|root|motion|greek|sci|0
dyna|combining|power|greek|nat,sci|0
ergo|combining|work|greek|biz,sci|0
metro|combining|measure|greek|sci|0
thermo|combining|heat|greek|nat|0
electro|combining|electric|greek|nat,ai|0
magna|root|great|latin|biz|0
vector|root|carrier|latin|sci,ai|0
quant|root|amount|latin|sci,biz|0
fina|root|end|latin|biz|0
capi|root|head|latin|biz|0
merca|root|trade|latin|biz|0
forti|root|strong|latin|biz|0
axi|root|axis|latin|sci|0
verto|root|turn|latin|sci|0
specto|root|look|latin|mind|0
orb|root|circle|latin|sci,nat|0
lex|root|word|latin|mind,cre|0
tempo|root|time|latin|cre,sci|0
neo|prefix|new|greek|ai|0
pan|prefix|all|greek|ai|0
meta|prefix|beyond|greek|ai,mind|0
hyper|prefix|over|greek|ai|0
ultra|prefix|beyond|latin|ai|0
proto|prefix|first|greek|sci|0
syn|prefix|together|greek|sci,mind|0
para|prefix|beside|greek|mind|0
trans|prefix|across|latin|sci|0
uni|prefix|one|latin|sci|0
tron|suffix|device|greek|ai|0
ix|suffix|agent|latin||0
ion|suffix|state|latin||0
ium|suffix|element|latin||0
ora|suffix|realm|latin||0
ia|suffix|domain|latin||0
ly|suffix|in manner|english||0
io|suffix|brand|other||0
ify|suffix|make|romance||0
ova|suffix|new|latin||0
mind|word|the thinking self|english|mind|5.3
think|word|to reason|english|mind|5.2
logic|word|valid reasoning|greek|mind,ai|4.6
signal|word|a transmitted cue|latin|ai,sci|4.6
pulse|word|a regular beat|latin|sci,nat|4.4
spark|word|a flash of fire|english|nat,ai|4.4
echo|word|a returning sound|greek|cre,sci|4.4
orbit|word|a curved path|latin|sci|4.3
prism|word|light splitter|greek|sci,cre|3.7
matrix|word|grid of values|latin|ai,sci|4.2
cipher|word|a code|other|ai,mind|3.6
quartz|word|a hard crystal|other|nat|3.5
ember|word|glowing coal|germanic|nat|3.6
river|word|flowing water|romance|nat|5.0
forge|word|metal workshop|romance|biz,nat|4.0
atlas|word|book of maps|greek|mind|4.0
beacon|word|guiding light|germanic|nat,ai|3.9
harbor|word|safe port|germanic|nat,biz|4.2
lantern|word|portable light|romance|cre,nat|3.7
compass|word|direction finder|romance|mind,nat|4.1
summit|word|highest point|romance|biz,nat|4.2
anchor|word|ship holder|latin|biz|4.2
canvas|word|painting cloth|latin|cre|4.0
story|word|a narrative|romance|cre|5.3
melody|word|a tune|greek|cre|4.2
rhythm|word|a beat pattern|greek|cre,sci|4.4
palette|word|colour range|romance|cre|3.8
sketch|word|a rough drawing|germanic|cre|4.2
vision|word|sight, foresight|latin|mind,cre|5.0
ledger|word|account book|germanic|biz|3.8
market|word|place of trade|latin|biz|5.1
vault|word|secure room|romance|biz|4.0
yield|word|return produced|germanic|biz,nat|4.3
bloom|word|a flower|germanic|nat|4.0
grove|word|small wood|germanic|nat|3.7
cedar|word|a tree|greek|nat|3.6
brook|word|small stream|germanic|nat|3.6
solar|word|of the sun|latin|nat,sci|4.4
tidal|word|of tides|germanic|nat|3.4
wave|word|moving ridge|germanic|nat,sci|4.8
algorithm|word|step-by-step procedure|other|ai,sci|4.4
quantum|word|smallest amount|latin|sci|4.3
intelligence|word|ability to learn|latin|ai,mind|5.0
algebra|word|symbolic maths|other|sci|4.0
crystal|word|ordered solid|greek|nat,sci|4.4
equation|word|statement of equality|latin|sci|4.3
network|word|connected system|germanic|ai|5.0
architecture|word|design of structures|greek|cre,ai|4.7
electron|word|charged particle|greek|sci|4.2
philosophy|word|love of wisdom|greek|mind|4.5
universe|word|all that exists|latin|sci,nat|4.8
thermal|word|of heat|greek|nat|4.0
resonance|word|reinforced sound|latin|cre,sci|3.9
catalyst|word|change agent|greek|sci,biz|4.0
cognition|word|mental process|latin|mind|3.9
analytics|word|data analysis|greek|ai,biz|4.1
symphony|word|orchestral work|greek|cre|4.1
horizon|word|skyline|greek|nat,mind|4.4
momentum|word|drive|latin|sci,biz|4.3
synthesis|word|combination|greek|sci,mind|4.0
equilibrium|word|balance|latin|sci|3.9
frequency|word|rate of recurrence|latin|sci|4.6
probability|word|likelihood|latin|sci|4.5
innovation|word|new method|latin|biz,ai|4.5
curiosity|word|desire to know|latin|mind|4.3
knowledge|word|what is known|germanic|mind|5.1
"""

VOCAB = """
able acid acorn actor adapt agent alloy amber angle ankle apple arc arch arrow aspen audio aura autumn badge
baker basin beach beam bear bell berry bird blade blaze blend bliss bloom board bolt bond bone book boost
bound brain branch brave bread brick bridge bright brisk broad bronze brush bubble buddy build cabin cable
calm camp candle canyon cape card cargo carve castle cause cave chain chalk charm chart chase chess chime
chip choir circle civic clay clear cliff climb clock cloud clover coast coral core craft crane crest crisp
crown crumb dance dawn deep delta desert dial dream drift drive drum dune dust eagle earth easel edge elm
energy engine epic fable fabric falcon feather fern field flame flare flash fleet flint float flock flow
focus foam fog forest fossil frame fresh frost fruit gale garden gate gear gem giant glade glass gleam glide
glow gold grace grain grand grape grass gravel green grid guide gust habit hail hammer happy hatch haven
hawk hazel heart hedge helm herb hero hill hive honey hope horn hub ice idea image ink iron island ivory
jade jewel journey joy jump jungle keen kernel key kite knot lake lamp lance land lark laser latch leaf
leap legend lemon level light lily limit linen link lion logic loom lotus lunar lyric magic maple marble
marsh mason meadow mellow mesa metal mild mill mint mirror mist moon moss motion mount muse myth navy nest
noble north novel oak oasis ocean olive onyx opal orchid otter oval paint panel paper path peak pearl pebble
pedal pepper petal piano pilot pine pixel plain planet plant plaza plume pocket poem polar pond pool port
power prairie pride prime proof pure quest quick quiet quill radar rain rally range rapid raven ray realm
reef relay ridge ring ripple rise road robin rock roof root rose route royal ruby rush sable sage sail sand
scale scout sea seed shade shape sharp shell shine shore silk silver skill sky slate sleek slope smart smile
smoke snow soar solid sonic soul sound south space spade spear speed sphere spice spire spirit spoke spring
spruce square stable stack staff stage star steam steel stem step stone storm stream stride strong studio
sugar sun surf swan swift sword table talon tangle teal tempo tender thread thrive thunder tide tiger timber
token torch tower trace track trail tree trend tribe trout true trust tulip tune turbo twig unity urban
valley velvet verse vessel vigor villa vine violet vivid voice voyage wander warm water weave wheel whisper
wild willow wind wing winter wise wolf wonder wood wool world yarn young zeal zebra zenith zephyr zinc zone
"""

_SUFFIXES = ("s", "er", "ers", "ing", "ed", "y", "ly", "ness", "ful", "less", "able", "al")


def _syl(w):
    """Naive syllables: split after each vowel group that is followed by a consonant+vowel."""
    out, cur, i = [], "", 0
    vow = "aeiouy"
    while i < len(w):
        cur += w[i]
        if w[i] in vow and (i + 2 < len(w)) and w[i + 1] not in vow and w[i + 2] in vow:
            out.append(cur)
            cur = ""
        i += 1
    if cur:
        out.append(cur)
    return out


class FakeLexicon:
    """Implements the Lexicon protocol over a hand-written table; fully offline and deterministic."""

    def __init__(self, empty=False):
        self.empty = empty
        self.items = []
        if not empty:
            for line in TABLE.strip().splitlines():
                t, k, m, o, th, f = line.split("|")
                self.items.append(Morpheme(t, k, m, o, tuple(T[x] for x in th.split(",") if x), float(f)))
        self.vocab = sorted(set(VOCAB.split())) if not empty else []
        self.words = {m.text for m in self.items if m.kind == "word"} | set(self.vocab)
        self._forms = {w + s for w in self.words for s in _SUFFIXES} | {w[:-1] + "ing" for w in self.words if w.endswith("e")}
        self.learned = []

    def morphemes(self, themes=(), kinds=(), origin=(), limit=0):
        out = [m for m in self.items
               if (not themes or set(m.themes) & set(themes)) and (not kinds or m.kind in kinds)
               and (not origin or m.origin in origin)]
        return out[:limit] if limit else out

    def neighbors(self, word, themes=(), limit=50):
        def sim(w):
            return -(2 * len(os.path.commonprefix([w, word])) + len(os.path.commonprefix([w[::-1], word[::-1]])))
        return sorted((w for w in self.vocab if w != word), key=lambda w: (sim(w), w))[:limit]

    def expand_theme(self, text, limit=60):
        toks = [t for t in text.lower().split() if len(t) > 2]
        return [m for m in self.items if any(t in m.meaning or t in m.text for t in toks)][:limit]

    def is_word(self, text):
        return text in self.words or text in self._forms

    def freq(self, text):
        if text in self.words:
            return next((m.freq for m in self.items if m.text == text and m.freq), 4.0)
        return 3.2 if text in self._forms else 0.0

    def gloss(self, text):
        return next((m.meaning for m in self.items if m.text == text), "")

    def syllables(self, text):
        return _syl(text)

    def segment(self, name):
        return []

    def learn(self, morphemes):
        self.learned.extend(morphemes)


class RaisingLexicon:
    """Every method raises: generators must degrade to 'nothing', never crash."""

    def __getattr__(self, item):
        def boom(*a, **k):
            raise RuntimeError("lexicon down")
        return boom


def make_ctx(seed=1, lexicon=None, seen=None, **brief_kw):
    brief_kw.setdefault("min_len", 4)
    brief_kw.setdefault("max_len", 11)
    return GenContext(Brief(**brief_kw), lexicon if lexicon is not None else FakeLexicon(),
                      random.Random(seed), seen or (lambda n: False))


# ---- tiny fake generators for mux tests ------------------------------------------------------
from englishdomain.contracts import Candidate  # noqa: E402


class SeqGen:
    """Endless generator of names '<prefix><letters>' (letters from a counter), deterministic."""

    def __init__(self, gid, family="fake", prefix="", names=None):
        self.id, self.family, self.prefix, self.names, self.started = gid, family, prefix, names, 0

    def stream(self, ctx):
        self.started += 1
        i = 0
        while True:
            if self.names is not None:
                if i >= len(self.names):
                    return
                name = self.names[i]
            else:
                n, s = i, ""
                while True:
                    s = "bcdfgklmnprstvz"[n % 15] + "aeiou"[(n // 15) % 5] + s
                    n //= 75
                    if not n:
                        break
                name = self.prefix + s + "xo"
            i += 1
            yield Candidate(name, self.id, self.family, (name,), f"{name}: test name.")


class BoomGen(SeqGen):
    """Raises after `after` candidates."""

    def __init__(self, gid, after=3):
        super().__init__(gid)
        self.after = after

    def stream(self, ctx):
        for i, c in enumerate(super().stream(ctx)):
            if i >= self.after:
                raise RuntimeError("kaboom")
            yield c
