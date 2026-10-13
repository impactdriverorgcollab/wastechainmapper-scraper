"""
What counts as a story about the waste this platform tracks.

The platform is about two things:
  1. DUMPING: refuse left where it should not be (illegal dumpsites, heaps of refuse, refuse
     blocking a road or drain, uncollected garbage).
  2. COLLECTION: refuse being cleared, evacuated or removed, with or without a tonnage.

It is NOT about oil spills, gas flaring, air pollution or flooding on their own. And the words are
easy to misread, so these are all rejected on purpose:
  - "a waste of time", "waste of public funds"
  - a politician who "dumps" a party, an investor who "dumps" shares
  - waste POLICY and BUSINESS: "court blocks waste disposal contract", "council removes waste agency
    chairman", "Government clears waste management firm", "waste collection contract signed"

So a story has to name a refuse material tied to a dumping or collecting phrase, and the material is
not allowed to be the first word of a policy or business phrase (waste management, refuse levy ...).

The same rules decide which feed items are worth downloading and, when no language model is used,
what each article is classified as.
"""

import re

# Words that turn "waste" or "refuse" into policy or business talk instead of a physical pile of it.
_POLICY_WORDS = (
    r"(?:management|agency|agencies|authority|authorities|board|contracts?|contractors?|firm|firms|company|companies"
    r"|levy|levies|bill|bills|policy|policies|strategy|plan|plans|programme|programmes|program|law|laws|act|committee"
    r"|chairman|commissioner|officials?|workers?|operators?|tender|tenders|project|projects|facility|facilities|plant"
    r"|fees?|tax|taxes|bylaws?|regulations?|summit|conference|workshop|forum|initiative|initiatives|proposal|proposals"
    r"|deal|scheme|fund|funds|budget|ministry|department|service|services|business|industry|sector|treatment|recycling"
    # buildings and equipment: "refuse collection centres" are things to build, not refuse collected
    r"|centres?|centers?|points?|depots?|bins?|trucks?|vehicles?|equipment|schedule|system|stations?|sites?|hubs?|yards?)"
)

# Things that are being dumped or collected. Not followed by a policy word.
MATERIAL = r"(?:refuse|garbage|rubbish|trash|waste|wastes|sewage|filth)(?!\s+" + _POLICY_WORDS + r"\b)"

# Material that can be dumped but is not "waste" in everyday speech. Only used next to dump verbs
# and "heaps of", never on its own, so "debris from a crash" does not count.
DUMPABLE = r"(?:" + MATERIAL + r"|rubble|construction\s+debris|building\s+debris|demolition\s+debris|scrap)"

# Up to N filler words between two key words, so "dumping of untreated medical waste" still links
# "dumping" to "waste".
GAP = r"(?:\W+\w+){0,5}?\W+"

# Things that refuse can physically block.
PLACE_BLOCKED = r"(?:road|roads|drain\w*|gutters?|canals?|streets?|walkway|entrance|path|carriageway|highway|waterway|creek|channel|expressway|junction|market)"

_FLAGS = re.IGNORECASE

# DUMPING ─────────────────────────────────────────────────────────────────────

DUMPING_PATTERNS = [
    # "illegal dumping", "illegally dumped", "illegal dumpsite", "illegal refuse"
    r"\billegal(?:ly)?\s+(?:dump\w*|" + MATERIAL + r")",
    # named things: dumpsite, refuse dump, open dump, refuse heap, heaps of garbage, mountain of refuse
    r"\bdump[\s-]?sites?\b",
    r"\b" + MATERIAL + r"\s+(?:dumps?|heaps?|mounds?|piles?|mountains?)\b",
    r"\bopen\s+dumps?\b",
    r"\b(?:heaps?|mounds?|piles?|mountains?|tonnes|tons|loads?)\s+of\s+" + DUMPABLE + r"\b",
    r"\buncollected\s+" + MATERIAL + r"\b",
    # "refuse piles up", "garbage accumulates", "waste overflows"
    r"\b" + MATERIAL + r"\s+(?:\w+\s+){0,2}?(?:piles?\s+up|piling|accumulat\w*|overflow\w*|pile-?up)\b",
    # "dumping/dumped ... refuse" or "refuse ... dumped" within a few words
    r"\bdump(?:ing|ed|s)?\b" + GAP + DUMPABLE + r"\b",
    r"\b" + DUMPABLE + r"\b" + GAP + r"dump(?:ing|ed)\b",
    # refuse physically blocking a road, drain or gutter
    r"\b" + MATERIAL + r"\b[^.]{0,40}?\b(?:block\w*|clog\w*|chok\w*)\s+(?:the\s+|up\s+)?(?:\w+\s+){0,2}?" + PLACE_BLOCKED + r"\b",
    r"\b(?:block\w*|clog\w*|chok\w*)\s+(?:up\s+)?(?:by|with)\s+(?:\w+\s+){0,2}?" + MATERIAL + r"\b",
    # open burning of refuse is part of the same problem
    r"\b(?:burning|burnt|burned)\s+(?:of\s+)?" + MATERIAL + r"\b",
]

# COLLECTION ──────────────────────────────────────────────────────────────────

# "collection contract" and "clearance levy" are business talk, so a verb followed by a policy word does not count.
# Action verbs only. The nouns "evacuation", "collection", "clearance" and "removal" are deliberately
# left out: "stakeholders demand improved waste evacuation" describes a wish, not something that happened.
COLLECTION_VERBS = (
    r"(?:evacuat(?:e|es|ed|ing)|clear(?:s|ed|ing)?|remov(?:e|es|ed|ing)|collect(?:s|ed|ing)?|lift(?:s|ed|ing)?"
    r"|haul(?:s|ed|ing)?|swe(?:ep|eps|pt|eping)|clean(?:s|ed|ing)?[\s-]up)(?!\s+" + _POLICY_WORDS + r"\b)"
)

COLLECTION_PATTERNS = [
    r"\b" + COLLECTION_VERBS + r"\b" + GAP + r"(?:" + MATERIAL + r"|dumps?|dump[\s-]?sites?|heaps?\s+of\s+\w+)\b",
    r"\b(?:" + MATERIAL + r"|dumps?|dump[\s-]?sites?|heaps?)\b" + GAP + COLLECTION_VERBS + r"\b",
    r"\bclean[\s-]?up\s+(?:exercise|campaign|operation|drive)\b" + GAP + MATERIAL + r"\b",
    # "waste evacuation begins", "refuse collection resumed": the noun with a verb saying it is happening
    r"\b(?:waste|refuse|garbage)\s+(?:evacuation|collection|clean-?up)\s+(?:exercise\s+)?(?:begins|began|has\s+begun|commences|commenced"
    r"|started|starts|resumes|resumed|is\s+(?:on)?going|underway|ongoing)\b",
    r"\b(?:\d[\d,.]*)\s*(?:metric\s+)?(?:tonnes?|tons?)\s+of\s+(?:\w+\s+){0,2}?" + MATERIAL + r"\b",
]

# Topic only: about refuse management but not showing anything being dumped or collected. These
# decide what is worth downloading, never what is recorded (a policy article is not a clean-up).
TOPIC_PATTERNS = [
    r"\b(?:waste|refuse|garbage)\s+(?:management|disposal|recycling)\b",
    r"\bsolid\s+waste\b",
    r"\bsanitation\b",
    r"\bwaste\s+(?:agency|authority|board|contractors?)\b",
    r"\briwama\b",
]

# Phrases that look like waste but are not.
NOT_WASTE = re.compile(
    r"\bwaste(?:d|s|ful|ing)?\s+(?:of\s+)?(?:time|money|resources|effort|energy|taxpayers?|public|funds?|lives?|talent)\b"
    r"|\bwasting\s+(?:time|money|resources)\b"
    r"|\bwaste\s+of\b",
    _FLAGS,
)

_dumping = [re.compile(p, _FLAGS) for p in DUMPING_PATTERNS]
_collection = [re.compile(p, _FLAGS) for p in COLLECTION_PATTERNS]
_topic = [re.compile(p, _FLAGS) for p in TOPIC_PATTERNS]


def _clean(text: str) -> str:
    return NOT_WASTE.sub(" ", text)


def dumping_evidence(text: str) -> list[str]:
    """The phrases in the text that show refuse being dumped or piling up. Empty if none."""
    cleaned = _clean(text)
    return [m.group(0).strip() for rx in _dumping for m in [rx.search(cleaned)] if m]


# A sentence about something that has not happened yet is not a collection: "plans to clear",
# "will evacuate", "to build more refuse collection centres", "vows to remove".
_PLANNED = re.compile(
    r"\b(?:plans?|planning|planned|intends?|intending|proposes?|proposed|promises?|promised|pledges?|pledged|vows?|vowed"
    r"|aims?|set\s+to|about\s+to|going\s+to|will|would|shall|should|could|may|might"
    # wishes and demands: someone wants it done, which means it has not been
    r"|demand\w*|urg(?:e|es|ed|ing)|seek\w*|call(?:s|ed|ing)?\s+(?:on|for)|appeal\w*|want\w*|need\w*|must|ought|request\w*|advis\w*"
    r"|recommend\w*|expect\w*|hope\w*|insist\w*|push(?:es|ed|ing)?\s+for|lament\w*\s+(?:the\s+)?(?:lack|absence)"
    # building things is a plan. "begins to clear" or "moved in to remove" are real actions, so those verbs are not listed.
    r"|to\s+(?:build|construct|provide|establish|procure|acquire|buy|deploy|install))\b",
    _FLAGS,
)
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


def collection_evidence(text: str) -> list[str]:
    """The phrases in the text that show refuse being collected, cleared or evacuated."""
    found: list[str] = []
    # Judged one sentence at a time, so a plan in one sentence does not hide a real clean-up in another.
    for sentence in _SENTENCES.split(_clean(text)):
        if not sentence.strip() or _PLANNED.search(sentence):
            continue
        for rx in _collection:
            m = rx.search(sentence)
            if m:
                found.append(m.group(0).strip())
    # One entry per distinct phrase, in the order found.
    return list(dict.fromkeys(found))


_material_word = re.compile(r"\b" + MATERIAL + r"\b", _FLAGS)


def mentions_material(text: str) -> bool:
    """A refuse material is named at all (refuse, garbage, rubbish, trash, waste, sewage ...), ignoring 'a waste of time'."""
    return bool(_material_word.search(_clean(text)))


def is_waste_story(text: str) -> bool:
    """True if the text is about refuse being dumped, piling up, cleared or managed."""
    cleaned = _clean(text)
    return bool(dumping_evidence(text) or collection_evidence(text) or any(rx.search(cleaned) for rx in _topic))


# What kind of waste ─────────────────────────────────────────────────────────

WASTE_TYPE_HINTS = [
    ("medical", r"\b(?:medical|clinical|hospital|biomedical|health[\s-]?care|syringes?|infectious)\s+(?:\w+\s+){0,2}?(?:waste|refuse|debris)|\bmedical\s+waste"),
    ("electronic", r"\be[\s-]?waste\b|\belectronic\s+(?:waste|scrap|refuse)|\bdiscarded\s+(?:electronics|appliances)"),
    ("plastic", r"\bplastics?\b|\bpet\s+bottles?\b|\bsachets?\b|\bnylon\b|\bpolythene\b"),
    ("construction", r"\brubble\b|\bconstruction\s+(?:waste|debris|materials?)|\bdemolition\b|\bbuilding\s+(?:waste|debris)"),
    ("industrial", r"\bindustrial\s+(?:waste|effluent|refuse)|\beffluents?\b|\bchemical\s+waste|\btoxic\s+waste|\bhazardous\s+waste|\bsludge\b"),
    ("organic", r"\borganic\s+(?:waste|matter)|\bfood\s+(?:waste|scraps?)|\bmarket\s+waste|\bcompost\w*|\bkitchen\s+waste|\bvegetable\s+waste"),
    ("municipal", r"\brefuse\b|\bgarbage\b|\brubbish\b|\btrash\b|\bhousehold\b|\bdomestic\s+waste|\bmunicipal\b|\bsolid\s+waste\b"),
]
_type_rx = [(name, re.compile(rx, _FLAGS)) for name, rx in WASTE_TYPE_HINTS]


def waste_type(text: str) -> str:
    """The most specific kind of waste the text names, or 'mixed' / 'unknown'."""
    cleaned = _clean(text)
    found = [name for name, rx in _type_rx if rx.search(cleaned)]
    if not found:
        return "unknown"
    # More specific kinds win over the everyday "municipal" default.
    specific = [f for f in found if f != "municipal"]
    if len(specific) > 1:
        return "mixed"
    return specific[0] if specific else "municipal"


# How serious and how urgent ───────────────────────────────────────────────────

_HIGH_SEVERITY = re.compile(
    r"health\s+hazard|outbreak|cholera|disease|epidemic|stench|odou?r|flood\w*|blocked?\s+(?:the\s+)?(?:road|drain\w*|gutters?|canal)"
    r"|mountain|overflow\w*|fire|burning|toxic|children\s+(?:walk|play)|schools?",
    _FLAGS,
)
# Critical means people are being harmed now. Figures of speech such as "governance collapse" or
# "dead end" must not trigger it, so only specific harm words count.
_CRITICAL_SEVERITY = re.compile(
    r"\boutbreaks?\b|\bcholera\b|\bepidemic\b|\bdeaths?\b|\bdied\b|\bfatal\w*|\bkilled\b|\bburied\s+alive\b"
    r"|\bexplosions?\b|\btoxic\s+(?:fumes|smoke|gas)|\bhazardous\s+waste|\brefuse\s+dump\s+collaps\w*|\bcollaps\w*\s+(?:of\s+)?(?:a\s+|the\s+)?(?:refuse\s+)?dump",
    _FLAGS,
)
_IMMEDIATE = re.compile(r"\bimmediate(?:ly)?\b|\burgent(?:ly)?\b|\bemergency\b|\bwithout\s+delay\b", _FLAGS)
_SOON = re.compile(r"\bcry(?:ing)?\s+out\b|\bappeal\w*|\burge[sd]?\b|\bdemand\w*|\bcall(?:s|ed)?\s+on\b|\bresidents?\s+(?:groan|lament|complain)\w*|\bplead\w*", _FLAGS)


def severity(text: str) -> str:
    if _CRITICAL_SEVERITY.search(text):
        return "critical"
    hits = len(set(m.group(0).lower() for m in _HIGH_SEVERITY.finditer(text)))
    return "high" if hits >= 2 else "moderate" if hits == 1 else "low"


def urgency(text: str) -> str:
    if _IMMEDIATE.search(text):
        return "immediate"
    if _SOON.search(text):
        return "soon"
    return "unknown"


# How much ───────────────────────────────────────────────────────────────────

_TONNAGE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(?:metric\s+)?(tonnes?|tons?)\s+of\s+(?:\w+\s+){0,2}?" + MATERIAL, _FLAGS
)


def tonnage(text: str):
    """Tonnes of refuse stated in the text, or None."""
    m = _TONNAGE.search(text)
    if not m:
        return None
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    return value if 0 < value <= 1_000_000 else None
