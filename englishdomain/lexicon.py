"""English concept terms.

These are semantic *seeds*: used (a) as search queries against English Wiktionary to discover English
lemmas, and (b) to give a relevance bonus to entries whose definition touches AI / technology / logic /
math / science / knowledge / innovation. Relevance is a bonus, not a filter: every word is still taken
from a real Wiktionary entry.
"""

CATEGORIES: dict[str, list[str]] = {
    "mind": ["mind", "intellect", "reason", "thought", "understanding", "intelligence", "cunning",
             "wisdom", "memory", "perceive", "discern", "judgment", "cleverness"],
    "computing": ["machine", "device", "engine", "calculate", "compute", "reckon", "code", "signal",
                  "network", "record", "register", "index", "process", "sequence", "thread", "knot",
                  "store", "table", "key"],
    "logic": ["logic", "argument", "proof", "demonstrate", "inference", "premise", "syllogism",
              "conclusion", "dialectic", "rule", "principle"],
    "mathematics": ["number", "measure", "sum", "proportion", "geometry", "figure", "circle", "angle",
                    "axis", "limit", "infinite", "series", "equal", "degree", "point", "line"],
    "science": ["science", "nature", "physics", "element", "matter", "force", "energy", "motion",
                "light", "star", "experiment", "observe", "investigate", "inquiry", "cause", "atom"],
    "knowledge": ["knowledge", "learning", "teach", "doctrine", "study", "learned", "skill", "expert",
                  "discipline", "lesson", "scholar", "know"],
    "innovation": ["invent", "discover", "create", "devise", "renew", "origin", "source", "spark",
                   "novelty", "beginning", "contrive", "ingenuity"],
}

# Extra discovery-only seeds for AI and technology broadly. Deliberately NOT part of CATEGORIES, so the
# relevance bonus used by the word-quality score is unchanged; they only widen which lemmas get found.
DISCOVERY_CATEGORIES: dict[str, list[str]] = {
    "tech_software": ["software", "program", "algorithm", "data", "digital", "automate", "interface",
                      "platform", "compile", "browser", "server", "cloud", "protocol", "bandwidth"],
    "tech_hardware": ["sensor", "robot", "circuit", "semiconductor", "processor", "laser", "optic",
                      "electron", "battery", "wireless", "antenna", "transistor"],
    "tech_ai_data": ["predict", "analyze", "simulate", "model", "pattern", "classify", "cipher",
                     "encrypt", "quantum", "vector", "neural", "optimize"],
}

# Wiktionary topical categories for English (some may not exist; empty results are tolerated and logged).
TOPIC_CATEGORIES = [
    "Category:en:Mathematics", "Category:en:Logic", "Category:en:Philosophy", "Category:en:Computing",
    "Category:en:Physics", "Category:en:Astronomy", "Category:en:Geometry", "Category:en:Cognition",
    "Category:en:Science", "Category:en:Chemistry", "Category:en:Technology", "Category:en:Knowledge",
    # broader technology coverage (unverified against live Wiktionary; empty/missing categories are tolerated)
    "Category:en:Software", "Category:en:Internet", "Category:en:Electronics", "Category:en:Engineering",
    "Category:en:Robotics", "Category:en:Telecommunications", "Category:en:Cryptography",
    "Category:en:Artificial intelligence",
]

# Word stems used for relevance matching against English definitions (prefix match on word boundary).
RELEVANCE_STEMS: dict[str, list[str]] = {
    cat: sorted({t for t in terms}) for cat, terms in CATEGORIES.items()
}
RELEVANCE_STEMS["innovation"] += ["new", "novel", "find out", "originat"]
RELEVANCE_STEMS["mind"] += ["think", "clever", "ingenious", "intellig", "wise", "sagac", "shrewd", "sharp"]
RELEVANCE_STEMS["knowledge"] += ["know", "learn", "teach", "scien", "skill"]
RELEVANCE_STEMS["mathematics"] += ["calculat", "count", "numer", "measur", "geometr"]
RELEVANCE_STEMS["computing"] += ["comput", "reckon", "count", "devic", "machin", "contriv"]


# --------------------------------------------------------------------------- advanced search (optional)
# Topics are a *choice*, never a restriction on the default search ("any" = no topic). A topic supplies
# (a) extra Wiktionary search seeds, (b) definition stems used for a small ordering bonus, and
# (c) matching topic keys for the compatible whole-word pairs in compounds.py.
TOPICS: dict[str, dict] = {
    "any": {"label": "Any topic (no restriction)", "seeds": [], "stems": []},
    "ai_tech": {
        "label": "AI and technology",
        "seeds": ["software", "algorithm", "data", "digital", "automate", "robot", "network", "sensor",
                  "predict", "neural", "cipher", "quantum", "vector", "machine", "compute", "signal"],
        "stems": ["comput", "software", "algorithm", "data", "digital", "machine", "robot", "network",
                  "signal", "sensor", "electr", "automat", "intellig", "predict", "cipher", "code",
                  "quantum", "program", "internet"],
    },
    "science_math": {
        "label": "Science and mathematics",
        "seeds": ["physics", "atom", "energy", "number", "geometry", "equation", "particle", "orbit",
                  "chemistry", "theorem", "measure", "experiment", "element", "light", "force"],
        "stems": ["physic", "atom", "energy", "number", "geometr", "equation", "particle", "orbit",
                  "chemi", "theorem", "measur", "experiment", "element", "light", "force", "scien", "math"],
    },
    "mind_knowledge": {
        "label": "Mind and knowledge",
        "seeds": ["mind", "wisdom", "learn", "insight", "memory", "thought", "reason", "clarity",
                  "curious", "discern", "scholar", "teach"],
        "stems": ["mind", "wisdom", "learn", "insight", "memory", "thought", "reason", "clear", "curious",
                  "discern", "scholar", "teach", "know", "understand", "intellig"],
    },
    "business_finance": {
        "label": "Business and finance",
        "seeds": ["market", "trade", "capital", "venture", "profit", "value", "asset", "ledger",
                  "commerce", "invest", "growth", "partner"],
        "stems": ["market", "trade", "capital", "venture", "profit", "value", "asset", "ledger",
                  "commerce", "invest", "growth", "partner", "business", "financ", "econom"],
    },
    "creative_media": {
        "label": "Creative and media",
        "seeds": ["story", "design", "canvas", "melody", "pixel", "studio", "frame", "color", "voice",
                  "script", "stage", "craft"],
        "stems": ["story", "design", "canvas", "melod", "pixel", "studio", "frame", "colo", "voice",
                  "script", "stage", "craft", "art", "music", "film"],
    },
    "nature_energy": {
        "label": "Nature and energy",
        "seeds": ["forest", "river", "solar", "wind", "ocean", "bloom", "terrain", "climate", "grain",
                  "ember", "tide", "summit"],
        "stems": ["forest", "river", "solar", "wind", "ocean", "bloom", "terrain", "climat", "grain",
                  "ember", "tide", "summit", "plant", "energy", "nature"],
    },
}

# Sound material for *invented* names (CV-style syllables) and brand-style endings.
ONSETS = ["b", "d", "f", "g", "k", "l", "m", "n", "p", "r", "s", "t", "v", "z", "br", "dr", "fl", "gr", "kr",
          "pl", "pr", "sk", "sl", "st", "tr", "cl", "gl"]
VOWEL_NUCLEI = ["a", "e", "i", "o", "u", "ai", "ea", "io", "ou"]
CODAS = ["", "", "", "n", "r", "l", "x", "s", "m", "t"]
BRAND_ENDINGS = ["ix", "ex", "ora", "ia", "io", "ly", "ify", "on", "um", "ar", "el", "is", "ova", "ity"]
# Substrings never offered in generated names (kept short and conservative).
BLOCKED_FRAGMENTS = ["fuck", "shit", "cunt", "dick", "cock", "piss", "slut", "whor", "rape", "nazi", "fag",
                     "nig", "porn", "sex", "anus", "tit", "cum", "kkk"]
