"""Small artificial provider responses; not a production vocabulary."""
WORDS = {
    'smart': ['adj\tIntelligent and capable.'], 'deep': ['adj\tExtending far below the surface.', 'adv\tIn depth.'],
    'data': ['n\tInformation for analysis.'], 'cloud': ['n\tOnline computing resources.'],
    'clean': ['adj\tFree of unwanted material.'], 'code': ['n\tComputer instructions.', 'v\tWrite software.'],
    'clear': ['adj\tEasy to understand.'], 'signal': ['n\tInformation transmitted.'],
    'search': ['n\tAn attempt to find something.', 'v\tLook for something.'],
    'learn': ['v\tAcquire knowledge.'], 'light': ['n\tVisible radiation.', 'adj\tLow in weight.'],
    'bright': ['adj\tGiving much light.'], 'flow': ['n\tMovement through a system.'],
    'bridge': ['n\tA structure connecting places.'], 'rapid': ['adj\tFast.'],
}
ADJECTIVES = ['smart', 'deep', 'clean', 'clear', 'bright', 'rapid']
NOUNS = ['data', 'cloud', 'code', 'signal', 'search', 'light', 'flow', 'bridge']

def item(word):
    return {'word': word, 'score': 1000, 'defs': WORDS[word], 'tags': [d.split('\t')[0] for d in WORDS[word]]}

def answer(query):
    if 'sp' in query and '*' not in query['sp']:
        return [item(query['sp'])] if query['sp'] in WORDS else []
    if 'rel_jja' in query:
        return [item(w) for w in NOUNS]
    if 'rel_jjb' in query:
        return [item(w) for w in ADJECTIVES]
    if 'rel_bga' in query:
        return [item(w) for w in ['data', 'code', 'flow', 'bridge']]
    if 'rel_bgb' in query:
        return [item(w) for w in ['smart', 'clear', 'cloud']]
    return [item(w) for w in WORDS]
