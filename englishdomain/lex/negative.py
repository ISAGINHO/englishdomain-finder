"""Dependency-free negative / unsafe vocabulary shared with the Judge.

NEGATIVE_WORDS holds stems and words that make a brand name sound dead, hostile, sexual, sick, criminal,
or crude. is_negative() is deliberately conservative about false positives ("shell" is not "hell"):
 * stems of <= 3 letters match only as a whole word (+ simple inflection),
 * 4-letter stems match whole words, or at the start/end of a long (>= 9 letters) compound,
 * stems of >= 5 letters match anywhere in the text.
"""
from __future__ import annotations

import re

_RAW = """
death dead deadly die dying dies kill killer killing murder slay slaughter massacre genocide war warfare warlike
battle combat fight attack assault abuse rape rapist molest torture torment suffer suffering pain painful agony
anguish misery grief grieving mourn mourning funeral grave burial corpse cadaver carcass morgue coffin tomb
cemetery loss lose lost losing fail failure failing bankrupt bankruptcy debt default ruin ruined doom doomed
disaster catastrophe crash wreck collapse crisis panic fear afraid terror terrorist horror horrid dread scare
threat danger deadly toxic poison venom virus viral infect infection disease illness sick sickness cancer tumor
tumour fetal fetus abort abortion miscarriage stillborn sexual sex sexy sexist erotic porn porno nude naked
penis vagina breast breasts anus rectum genital genitals orgasm lust horny fetish incest slut whore
prostitute escort pimp bitch bastard fuck fucker shit shitty crap piss damn dammit hell hellish devil demon
satan satanic evil wicked sin sinful curse cursed hate hatred hateful enemy enemies racist racism nazi
slave slavery slur retard retarded idiot stupid dumb moron fool foolish ugly fat obese lazy loser trash
garbage junk waste rubbish filth filthy dirty dirt rot rotten decay decayed stink stench smelly vomit puke
feces fecal poop urine pee sewage sewer toilet gun guns rifle pistol bomb bombing explode explosion
grenade weapon missile knife blade stab shoot shooting shot hostage kidnap abduct victim prison jail
inmate convict crime criminal felon thief steal stolen theft robber robbery burglar fraud scam scammer
cheat liar lie lies lying fake forgery counterfeit corrupt corruption bribe drug drugs cocaine heroin
meth opium addict addiction overdose alcohol drunk booze suicide suicidal hang noose gallows execute
execution lynch riot violence violent brutal brute cruel cruelty savage vicious hostile rage angry anger
furious wrath revenge vengeance hurt harm wound wounded injury injured bleed blood bloody gore gory
scar scars cripple crippled disabled handicap blind deaf mute lame insane crazy mad madness lunatic psycho
psychotic mental depress depressed depression anxiety anxious trauma stress stressed worry worried
lonely alone sad sorrow gloom gloomy dismal bleak grim dark darkness shadow shadows void empty emptiness
hollow useless worthless hopeless helpless weak weakness feeble fragile broken break breaking cracked
smash shatter destroy destroyed destruction demolish ruins dying dull boring bored tired weary exhausted
stagnant stale sour bitter harsh rough rude vulgar obscene profane smut slutty cock dick cunt twat tits
boob boobs butt butts ass arse nipple condom herpes aids syphilis gonorrhea plague pandemic epidemic
leprosy leper cholera typhoid malaria ebola covid cough sneeze fever flu rash pus boil wart lice maggot
roach cockroach rat rats vermin pest parasite leech slime sludge mud muck grime sweat sweaty greasy
oily smoke smoky smog pollute pollution toxin radiation nuclear meltdown fallout holocaust apocalypse
armageddon doomsday reaper grim hex jinx voodoo occult hangman guillotine beheading decapitate
mutilate dismember amputate coroner autopsy undertaker mortuary casket urn ashes remains skeleton skull
bones bone zombie ghoul ghost haunted haunt cursed damned damnation hellfire inferno purgatory
terrorism extremist extremism jihad isis cult sect heresy blasphemy infidel pagan heathen savagery
tyrant tyranny dictator oppress oppression regime junta coup invasion invade invader occupy occupation
conquer conquest surrender defeat defeated retreat withdraw refugee exile banish banished outcast
reject rejected rejection denied denial refuse refusal forbid forbidden ban banned prohibit illegal
unlawful lawsuit sue sued litigation verdict guilty convicted sentence penalty fine fines tax taxes
audit layoff fired fire fires unemployed poverty poor broke homeless hunger hungry starve famine
drought flood flooding tsunami earthquake quake tornado hurricane cyclone avalanche wildfire eruption
"""
_STEMS = frozenset(w for w in re.split(r"\s+", _RAW.strip()) if w.isalpha())
# "fire" is a fine brand word (spark, fire); keep it out of the negative set on purpose.
NEGATIVE_WORDS: frozenset = _STEMS - {"fire", "fires", "dark", "darkness", "shadow", "shadows", "void", "bone",
                                      "bones", "blade", "alone", "empty", "grim", "hex", "fine", "fines", "tax",
                                      "taxes", "mud", "break", "breaking", "sentence", "shot", "knife"}
_SUFFIXES = ("s", "es", "ed", "d", "er", "ers", "ing", "ly", "y")


def _inflect_hit(token: str) -> bool:
    if token in NEGATIVE_WORDS:
        return True
    for suf in _SUFFIXES:
        if token.endswith(suf) and len(token) - len(suf) >= 3 and token[: -len(suf)] in NEGATIVE_WORDS:
            return True
    return False


def is_negative(text: str) -> bool:
    """True if `text` (a word, a domain label or a short phrase) contains negative/unsafe vocabulary."""
    try:
        low = (text or "").lower()
    except Exception:
        return False
    for token in re.findall(r"[a-z]+", low):
        if _inflect_hit(token):
            return True
        for stem in NEGATIVE_WORDS:
            n = len(stem)
            if n <= 3 or stem == token:
                continue
            if n == 4:
                if len(token) >= 9 and (token.startswith(stem) or token.endswith(stem)):
                    return True
            elif stem in token and len(token) > n:
                if n >= 6 or token.startswith(stem) or token.endswith(stem):
                    return True
    return False
